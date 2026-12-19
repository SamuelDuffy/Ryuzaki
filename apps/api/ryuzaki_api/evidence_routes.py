"""POST /v1/evidence-checks (T07): the evidence-quality checks for a pair, before Compare.

Takes the same files, accounts, mappings and pooled accounts as POST /v1/comparisons and
returns the checks of exactly what that comparison would score. Nothing is scored, stored or
logged; the response holds counts, codes and fixed sentences only.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import File, Form, UploadFile

from .audit import sha256_hex
from .errors import error_responses
from .evidence_quality import evidence_checks
from .routes import (
    Svc,
    _check_pool_files,
    _check_pool_sides,
    _check_speaker,
    _parse,
    _pool_form,
    _pool_side,
    _read_pool,
    _read_upload,
    mapping_form,
    router,
)
from .transport import EvidenceQuality


@router.post(
    "/evidence-checks",
    response_model=EvidenceQuality,
    responses=error_responses(400, 413, 415, 422),
    tags=["comparisons"],
    summary="Evidence-quality checks for a pair before Compare (nothing is scored)",
)
async def check_evidence(
    svc: Svc,
    file_a: Annotated[UploadFile, File()],
    file_b: Annotated[UploadFile, File()],
    speaker_a: Annotated[str, Form(min_length=1, max_length=200)],
    speaker_b: Annotated[str, Form(min_length=1, max_length=200)],
    mapping_a: Annotated[str | None, Form(max_length=2000)] = None,
    mapping_b: Annotated[str | None, Form(max_length=2000)] = None,
    pool_files: Annotated[list[UploadFile] | None, File()] = None,
    pool_a: Annotated[str | None, Form(max_length=4000)] = None,
    pool_b: Annotated[str | None, Form(max_length=4000)] = None,
) -> EvidenceQuality:
    fm_a, fm_b = mapping_form(mapping_a, "mapping_a"), mapping_form(mapping_b, "mapping_b")
    items_a, items_b = _pool_form(pool_a, "pool_a"), _pool_form(pool_b, "pool_b")
    uploads_pool = pool_files or []
    _check_pool_files(len(uploads_pool), items_a + items_b)
    data_a, fmt_a = await _read_upload(file_a, "file_a", svc, fm_a)
    data_b, fmt_b = await _read_upload(file_b, "file_b", svc, fm_b)
    parsed_a = _parse(svc, data_a, fmt_a, "file_a", fm_a)
    parsed_b = _parse(svc, data_b, fmt_b, "file_b", fm_b)
    _check_speaker(parsed_a, speaker_a, "speaker_a")
    _check_speaker(parsed_b, speaker_b, "speaker_b")
    pool_read = await _read_pool(uploads_pool, svc)
    pooled_a = _pool_side(items_a, pool_read, "pool_a")
    pooled_b = _pool_side(items_b, pool_read, "pool_b")
    accounts = [
        [(sha256_hex(data), speaker)] + [(sha256_hex(p.data), p.item.speaker) for p in pooled]
        for data, speaker, pooled in ((data_a, speaker_a, pooled_a), (data_b, speaker_b, pooled_b))
    ]
    _check_pool_sides(accounts[0], accounts[1], pooled=bool(pooled_a or pooled_b))
    return evidence_checks(
        [(parsed_a, speaker_a)] + [(p.parsed, p.item.speaker) for p in pooled_a],
        [(parsed_b, speaker_b)] + [(p.parsed, p.item.speaker) for p in pooled_b],
        svc.settings.quality,
        (
            [(sha256_hex(data_a), fm_a)] + [(sha256_hex(p.data), None) for p in pooled_a],
            [(sha256_hex(data_b), fm_b)] + [(sha256_hex(p.data), None) for p in pooled_b],
        ),
    )
