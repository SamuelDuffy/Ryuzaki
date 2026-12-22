"""Normalized carrier call records of a case (competitor gap 5, normalizer `cdr-v1`).

- `GET /v1/cases/{case_id}/cdr/profiles`: the two documented export profiles and their field
  maps (static; no case content).
- `POST /v1/cases/{case_id}/cdr/events {file_ids?, snapshot_id?}`: every row of every CDR exhibit
  in scope (reader `carrier_cdr_csv`), normalized or excluded with its reasons and source row,
  reconciled across the case (`ryuzaki_core.cdr`): duplicates of the same event in one or two
  uploads, overlapping upload periods, and observed connections per served number and other
  party. Numbers and cells are record content, so a response that lists any row is recorded
  first as `content_viewed` (kind `artifact_cdr`, one event per exhibit: hash, revision and row
  count). If the audit fails, the route returns 500 and no rows.

CDR exhibits are added through `POST /v1/cases/{case_id}/exhibits` with `reader=carrier_cdr_csv`
and a `CdrDeclaration`; their rows are on the Timeline through the artifact table
(`artifact_times.cdr_time`). Nothing is logged or echoed beyond ids and fixed codes.
"""

from __future__ import annotations

from typing import Any

from fastapi import Response
from ryuzaki_core.cdr import LIMITS, CdrExhibitRows, reconcile
from ryuzaki_core.ingest.cdr_records import CDR_PROFILES, CdrReadError, read_cdr
from ryuzaki_core.schemas.artifacts import ArtifactRef, RecordLocator
from ryuzaki_core.schemas.cdr import (
    CDR_ROWS_MAX,
    CdrDeclaration,
    CdrEventsRequest,
    CdrEventsResponse,
    CdrExhibitSummary,
    CdrPayload,
    CdrProfilesResponse,
)
from ryuzaki_core.schemas.evidence import exhibit_number

from .audit import sha256_hex
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, _get, artifact_entries, cases_router
from .errors import ApiError, error_responses
from .evidence_events import artifact_source, resolve_scope

CDR_READER = "carrier_cdr_csv"


@cases_router.get(
    "/{case_id}/cdr/profiles",
    response_model=CdrProfilesResponse,
    responses=error_responses(404),
    summary="The documented carrier CDR export profiles and their field maps (gap 5)",
)
def cdr_profiles(case_id: CaseIdPath, store: Store) -> CdrProfilesResponse:
    _get(store, case_id)
    return CdrProfilesResponse(profiles=tuple(CDR_PROFILES.values()))


def _read_exhibit(
    store: CaseStore, case_id: str, entry: dict[str, Any]
) -> tuple[CdrExhibitSummary, CdrExhibitRows | None, bytes | None]:
    src = artifact_source(entry)
    decl = CdrDeclaration.model_validate(entry.get("declaration"))
    summary = CdrExhibitSummary(
        file_id=src.file_id,
        file_sha256=src.file_sha256,
        parse_revision=src.parse_revision,
        profile=decl.profile,
        time_zone=decl.time_zone,
        state="unavailable",
    )
    try:
        data = store.file_bytes(case_id, src.file_id)
    except (OSError, ApiError):
        data = None
    if data is None or sha256_hex(data) != src.file_sha256:
        return summary, None, None
    try:
        got = read_cdr(data, decl)
    except CdrReadError:
        return summary, None, None
    refs = tuple(
        ArtifactRef(
            case_id=case_id,
            file_id=src.file_id,
            file_sha256=src.file_sha256,
            parse_revision=src.parse_revision,
            locator=RecordLocator(
                record_index=r.record_index,
                source_line=r.source_line,
                native_record_id=r.native_record_id,
                native_time=r.native_time,
            ),
        )
        for r in got.records
    )
    return (
        summary.model_copy(update={"state": "readable"}),
        CdrExhibitRows(src.file_id, decl.profile, got.records, refs),
        data,
    )


@cases_router.post(
    "/{case_id}/cdr/events",
    response_model=CdrEventsResponse,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Carrier CDR rows normalized under their profile, with exclusions and overlaps "
    "(recorded as viewed first)",
)
def cdr_events(
    case_id: CaseIdPath, body: CdrEventsRequest, response: Response, store: Store
) -> CdrEventsResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot, scope = resolve_scope(
        case, body.snapshot_id, body.file_ids, None, start=None, end=None, undated="include"
    )
    entries = sorted(
        (a for a in artifact_entries(case) if a["reader"] == CDR_READER),
        key=lambda a: exhibit_number(a["file_id"]),
    )
    summaries: list[CdrExhibitSummary] = []
    inputs: list[CdrExhibitRows] = []
    kept: list[tuple[CdrExhibitRows, bytes]] = []
    for entry in entries:
        if scope.file_ids and entry["file_id"] not in scope.file_ids:
            continue
        summary, rows, data = _read_exhibit(store, case_id, entry)
        summaries.append(summary)
        if rows is not None and data is not None:
            inputs.append(rows)
            kept.append((rows, data))
    done = reconcile(inputs)
    shown = done.rows[:CDR_ROWS_MAX]
    by_file: dict[str, list[Any]] = {}
    for row in done.rows:
        by_file.setdefault(row.file_id, []).append(row)
    for i, s in enumerate(summaries):
        mine = by_file.get(s.file_id, [])
        times = [
            r.record.start_utc for r in mine if r.status == "normalized" and r.record.start_utc
        ]
        summaries[i] = s.model_copy(
            update={
                "n_rows": len(mine),
                "n_normalized": sum(r.status == "normalized" for r in mine),
                "n_excluded": sum(r.status == "excluded" for r in mine),
                "first_utc": min(times) if times else None,
                "last_utc": max(times) if times else None,
            }
        )
    n_norm = sum(r.status == "normalized" for r in done.rows)
    payload = CdrPayload(
        exhibits=tuple(summaries),
        rows=shown,
        connections=done.connections,
        overlaps=done.overlaps,
        n_rows=len(done.rows),
        n_normalized=n_norm,
        n_excluded=len(done.rows) - n_norm,
        excluded_by_reason=done.excluded_by_reason,
        truncated=len(done.rows) > len(shown),
        limits=LIMITS,
    )
    # Recorded before anything is returned: no unrecorded viewing (500 and no rows on failure).
    left = len(shown)
    for rows, data in kept:
        n = min(len(rows.records), left)
        left -= n
        if not n:
            continue
        try:
            store.record(
                case_id,
                "content_viewed",
                kind="artifact_cdr",
                file_id=rows.file_id,
                file_sha256=sha256_hex(data),
                parse_revision=rows.refs[0].parse_revision,
                n_shown=n,
            )
        except OSError:
            raise _audit_failed() from None
    return CdrEventsResponse(case_id=case_id, snapshot_id=snapshot.snapshot_id, payload=payload)
