"""Cross-comparison inside a saved case: one questioned account (or every account of a file)
against every account of another file. Each pair goes through exactly the single-comparison
pipeline (`scoring.compare`: quality, register and AI-text gates, calibrated LR, decision
policy); nothing here adds a score or a threshold.

It is a lead list. Testing one account against many multiplies the chance that some stranger
passes, so the client must present it as candidates for a full comparison, never as a finding.

Accounts below the quality gate are listed with a reason and never paired (saves the work and
the pair would be INCONCLUSIVE anyway). The run is capped at CROSS_MAX_PAIRS pairs and
`plan_only` returns the counts without running anything, so the client can say up front how
big the job is.

Audit: one `cross_compare_run` case event with file ids, account hash, counts and decision
tallies. Never message text or account names in clear (CLAUDE.md rule 4).
"""

from __future__ import annotations

import json
import logging
import time
from collections import Counter
from typing import Any

from fastapi import Request
from starlette.concurrency import run_in_threadpool
from textstyle_core.ingest import ParseResult
from textstyle_core.schemas import Corpus, QualityReport

from .audit import sha256_hex
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, _get, cases_router
from .embed_cache import CachingEncoder
from .errors import ApiError, error_responses
from .log_redaction import SafeStr
from .parsing import prepare_side, refine_format
from .routes import _SUFFIXES, Svc, _parse
from .scoring import ModelProfile, compare
from .transport import (
    CROSS_MAX_PAIRS,
    ChatFormat,
    CrossAccount,
    CrossCompareRequest,
    CrossCompareResponse,
    CrossPair,
    FieldMapping,
)

log = logging.getLogger("textstyle_api.cross")


def _read_case_file(svc: Svc, store: CaseStore, case: dict[str, Any], file_id: str) -> ParseResult:
    f = next((x for x in case["files"] if x["file_id"] == file_id), None)
    data = None if f is None else store.file_bytes(case["case_id"], file_id)
    if f is None or data is None:
        raise ApiError(404, "not_found", f"{file_id} is not a file of this case.")
    name = str(f["filename"]).lower()
    mapping = None if f.get("mapping") is None else FieldMapping.model_validate(f["mapping"])
    fmt: ChatFormat
    if mapping is not None:
        fmt = "mapped"
    else:
        base = next((v for s, v in _SUFFIXES.items() if name.endswith(s)), None)
        if base is None:
            raise ApiError(415, "unsupported_media_type", f"{file_id}: unsupported file type.")
        fmt = refine_format(base, name, data)
    return _parse(svc, data, fmt, file_id, mapping)


def _speakers(parsed: ParseResult) -> list[str]:
    return list(dict.fromkeys(m.speaker for m in parsed.messages))


Side = tuple[str, Corpus, QualityReport]


def _sides(svc: Svc, parsed: ParseResult, names: list[str], slot: str) -> list[Side]:
    out = []
    for i, name in enumerate(names):
        corpus, quality = prepare_side(
            parsed,
            name,
            corpus_id=f"cross-{slot}-{i}",
            author_slot="A" if slot == "k" else "B",
            quality_config=svc.settings.quality,
        )
        out.append((name, corpus, quality))
    return out


def _order(p: CrossPair) -> tuple[int, float, float]:
    llr = p.log10_likelihood_ratio
    return (0 if llr is not None else 1, -(llr or 0.0), -(p.similarity or -2.0))


def _run(
    profile: ModelProfile,
    questioned: list[Side],
    candidates: list[Side],
    same_file: bool,
    register: str | None,
) -> list[CrossPair]:
    pairs = []
    for qname, qc, qq in questioned:
        for kname, kc, kq in candidates:
            if same_file and qname == kname:
                continue
            # Candidate = KNOWN writing (file A of the pipeline), questioned = file B.
            rep = compare(profile, kc, kq, qc, qq, declared_register=register)
            sim = next((c.raw_score for c in rep.components), None)
            pairs.append(
                CrossPair(
                    questioned=qname,
                    candidate=kname,
                    decision=rep.decision,
                    abstention_reason=rep.abstention_reason,
                    log10_likelihood_ratio=rep.log10_likelihood_ratio,
                    calibration_population=rep.calibration_population,
                    similarity=sim,
                    n_questioned=len(qc.messages),
                    n_candidate=len(kc.messages),
                )
            )
    return sorted(pairs, key=_order)


@cases_router.post(
    "/{case_id}/cross-compare",
    response_model=CrossCompareResponse,
    responses=error_responses(400, 404, 415, 422, 500),
    summary="Compare one account (or all accounts) of a file with every account of another file",
)
async def cross_compare(
    case_id: CaseIdPath, body: CrossCompareRequest, request: Request, svc: Svc, store: Store
) -> CrossCompareResponse:
    case = _get(store, case_id)
    profile = svc.profiles.get(body.model_profile)
    if profile is None:
        raise ApiError(422, "unknown_model_profile", "model_profile is not available.")
    parsed_q = _read_case_file(svc, store, case, body.questioned_file_id)
    same_file = body.candidates_file_id == body.questioned_file_id
    parsed_k = parsed_q if same_file else _read_case_file(svc, store, case, body.candidates_file_id)
    names_q = _speakers(parsed_q)
    if body.account is not None:
        if body.account not in names_q:
            # Exact name only; the name is not echoed back.
            raise ApiError(422, "speaker_not_found", "account has no messages in its file.")
        names_q = [body.account]
    sides_q = _sides(svc, parsed_q, names_q, "q")
    sides_k = _sides(svc, parsed_k, _speakers(parsed_k), "k")

    accounts = [
        CrossAccount(
            side=side,
            account=name,
            n_messages=len(corpus.messages),
            usable=quality.sufficient,
            reason=None if quality.sufficient else "insufficient_input",
        )
        for side, group in (("questioned", sides_q), ("candidate", sides_k))
        for name, corpus, quality in group
    ]
    use_q = [s for s in sides_q if s[2].sufficient]
    use_k = [s for s in sides_k if s[2].sufficient]
    n_pairs = sum(1 for q in use_q for k in use_k if not (same_file and q[0] == k[0]))
    # Each distinct account is read once (embeddings are cached); in one file, the questioned
    # accounts are among the candidates.
    n_read = sum(len(c.messages) for _, c, _ in use_k) + (
        0 if same_file else sum(len(c.messages) for _, c, _ in use_q)
    )
    mode = "one_vs_all" if body.account is not None else "all_vs_all"
    base: dict[str, Any] = {
        "mode": mode,
        "model_profile": profile.model_profile,
        "model_version": profile.model_version,
        "is_mock": profile.is_mock,
        "accounts": accounts,
        "n_pairs": n_pairs,
        "n_messages_to_read": n_read,
        "max_pairs": CROSS_MAX_PAIRS,
    }
    if body.plan_only:
        return CrossCompareResponse(**base, planned_only=True, pairs=[], elapsed_ms=None)
    if n_pairs > CROSS_MAX_PAIRS:
        raise ApiError(
            422,
            "too_many_pairs",
            f"{n_pairs} pairs is more than {CROSS_MAX_PAIRS}; pick one questioned account or a "
            "smaller file.",
        )

    enc = getattr(profile.scorer, "encoder", None)
    cache = enc if isinstance(enc, CachingEncoder) else None
    before = (cache.hits, cache.misses) if cache else (0, 0)
    t0 = time.perf_counter()
    try:
        pairs = await run_in_threadpool(
            _run, profile, use_q, use_k, same_file, body.writing_register
        )
    except Exception as e:
        log.error(
            "cross-compare failed case=%s type=%s", SafeStr(case_id), SafeStr(type(e).__name__)
        )
        raise ApiError(500, "internal_error", "Scoring failed.") from None
    elapsed = (time.perf_counter() - t0) * 1000
    cache_stats = (
        {"reused": cache.hits - before[0], "computed": cache.misses - before[1]} if cache else None
    )
    tally = Counter(p.decision for p in pairs)
    try:
        store.record(
            case_id,
            "cross_compare_run",
            mode=mode,
            questioned_file_id=body.questioned_file_id,
            candidates_file_id=body.candidates_file_id,
            account_sha256=None if body.account is None else sha256_hex(body.account),
            n_pairs=len(pairs),
            n_accounts_skipped=sum(1 for a in accounts if not a.usable),
            decisions=json.loads(json.dumps(dict(sorted(tally.items())))),
            model_profile=profile.model_profile,
            model_version=profile.model_version,
            declared_register=body.writing_register,
        )
    except OSError:
        raise _audit_failed() from None
    log.info(
        "cross-compare case=%s mode=%s pairs=%d ms=%d",
        SafeStr(case_id),
        SafeStr(mode),
        len(pairs),
        int(elapsed),
    )
    return CrossCompareResponse(
        **base, planned_only=False, pairs=pairs, elapsed_ms=elapsed, encoder_cache=cache_stats
    )
