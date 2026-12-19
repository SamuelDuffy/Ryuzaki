"""Two-parser comparison of a mobile export (BT07, experimental).

`POST /v1/cases/{case_id}/exhibits/{file_id}/parser-compare` reads one kept exhibit (a
non-message exhibit, an SMS-backup XML) with two independent parsers and returns a
`parser_comparison` AnalysisResult (`derived_measurement`, payload status `experimental`) bound
to the case snapshot. The exhibit's bytes are only read: nothing is written, repaired or
re-saved. The result holds metadata only: free text and identifiers appear as a short digest and
a length, and every finding links to its row and, where known, byte offset and line.

Parser agreement does not show the export is complete; the notice says so in every result.
Errors use the repository envelope with fixed codes; nothing from the file is echoed.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Response
from pydantic import BaseModel, ConfigDict, Field
from textstyle_core.export_parsers.compare import PARSERS_REVISION, compare, is_sms_backup
from textstyle_core.schemas import CoverageCount, EvidenceScope
from textstyle_core.schemas.parser_compare import (
    EXPORT_FORMAT,
    PARSER_COMPARE_FEATURE,
    CaseParserCompareResponse,
    ParserCompareResult,
)

from .audit import canonical, sha256_hex
from .cases import CaseIdPath, FileIdPath, Store, _get, artifact_entries, cases_router
from .errors import ApiError, error_responses
from .evidence_events import _snapshot_changed, case_snapshot

_LOSS_KINDS = frozenset(
    {
        "unreadable_row",
        "unparsed_remainder",
        "unterminated_document",
        "count_mismatch",
        "only_in_one_parser",
    }
)


class ParserCompareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snapshot_id: Annotated[str | None, Field(pattern=r"^[0-9a-f]{32}$")] = None


@cases_router.post(
    "/{case_id}/exhibits/{file_id}/parser-compare",
    response_model=CaseParserCompareResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Compare two independent parsers on one SMS-backup XML exhibit (experimental)",
)
def parser_compare(
    case_id: CaseIdPath,
    file_id: FileIdPath,
    body: ParserCompareRequest,
    response: Response,
    store: Store,
) -> CaseParserCompareResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot = case_snapshot(case)
    if body.snapshot_id is not None and body.snapshot_id != snapshot.snapshot_id:
        raise _snapshot_changed()
    entry = next((e for e in artifact_entries(case) if e["file_id"] == file_id), None)
    if entry is None:
        raise ApiError(404, "exhibit_not_found", "This case has no such non-message exhibit.")
    try:
        data = store.file_bytes(case_id, file_id)
    except OSError:
        data = None
    if data is None or sha256_hex(data) != entry["sha256"]:
        raise ApiError(409, "source_unavailable", "The exhibit can't be read as it was added.")
    if not is_sms_backup(data):
        raise ApiError(
            422, "not_this_format", "The exhibit is not an SMS-backup XML (no <smses> root)."
        )
    payload = compare(data)
    kinds = sorted(
        {f.kind for f in payload.findings if f.kind in _LOSS_KINDS}
        | {k.kind for k in payload.counts if k.kind in _LOSS_KINDS}
    )
    read = [p.records_read for p in payload.parsers]
    status = "insufficient" if max(read) == 0 else "partial" if kinds else "ready"
    reasons = tuple(kinds) if status == "partial" else (("no_rows_read",) if not max(read) else ())
    scope = EvidenceScope(case_id=case_id, snapshot_id=snapshot.snapshot_id, file_ids=(file_id,))
    result = ParserCompareResult.seal(
        feature=PARSER_COMPARE_FEATURE,
        feature_revision=PARSERS_REVISION,
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        config_sha256=sha256_hex(
            canonical(
                {
                    "feature": PARSER_COMPARE_FEATURE,
                    "revision": PARSERS_REVISION,
                    "format": EXPORT_FORMAT,
                }
            )
        ),
        status=status,
        reasons=reasons,
        observation_class="derived_measurement",
        coverage=tuple(
            CoverageCount(
                name=f"rows_read_{p.parser}",
                count=p.records_read,
                unit="rows",
                denominator=payload.declared_count,
                denominator_name="declared_count" if payload.declared_count is not None else None,
            )
            for p in payload.parsers
        ),
        payload=payload,
    )
    return CaseParserCompareResponse(snapshot=snapshot, result=result)
