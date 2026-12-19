"""Historical cell-sector record consistency (BT05, experimental).

`POST /v1/cases/{case_id}/sectors/check` takes the examiner's declarations (which record
exhibit holds the carrier events and which the dated site/sector inventory, the columns, and
each file's time zone) and returns a `sector_record_consistency` AnalysisResult
(`derived_measurement`, payload status `experimental`) pinned to the one case snapshot. Both
exhibits are RP01 record exhibits (`device_log_csv`, read with their own declarations), so every
row it names has a record locator. The result concerns sector records only: no handset
location, no person attribution. Conflicts, overlapping effective dates, time-zone ambiguity,
unresolved inventory changes and missing history are reported as ambiguous or abstained.

Identifiers in the result (site and sector as written, inventory work-order text) are record
metadata of the same standing as native ids, so the check is not audited as a content view;
nothing is logged and errors use fixed codes.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Literal

from fastapi import Response
from pydantic import BaseModel, ConfigDict, Field
from textstyle_core.ingest.device_records import DEVICE_LOG_REVISION
from textstyle_core.schemas import CaseSnapshot, CoverageCount, EvidenceScope
from textstyle_core.schemas.evidence import DIGEST_ID_PATTERN
from textstyle_core.schemas.sectors import (
    SECTOR_EVENTS_MAX,
    SECTOR_INVENTORY_MAX,
    SECTORS_FEATURE,
    SectorEventDeclaration,
    SectorInventoryDeclaration,
    SectorsResult,
)
from textstyle_core.sectors import SECTORS_REVISION, SectorError, check_sectors, read_columns

from .audit import canonical, sha256_hex
from .cases import CaseIdPath, Store, _get, artifact_entries, cases_router
from .device_logs import LoadedLog, check_pin, load_log, status_of
from .errors import ApiError, error_responses
from .transport import DeviceLogSourceStatus


class SectorCheckRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    snapshot_id: str | None = Field(default=None, pattern=DIGEST_ID_PATTERN)
    events: SectorEventDeclaration
    inventory: SectorInventoryDeclaration


class CaseSectorsResponse(BaseModel):
    """A `sector_record_consistency` result (experimental) over the case snapshot."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    snapshot: CaseSnapshot
    sources: list[DeviceLogSourceStatus]
    result: SectorsResult


def _load(store: Store, case: dict[str, Any], case_id: str, file_id: str) -> LoadedLog:
    entry = next(
        (
            e
            for e in artifact_entries(case)
            if e["file_id"] == file_id and e.get("reader") == "device_log_csv"
        ),
        None,
    )
    if entry is None:
        raise ApiError(422, "unknown_file", "A named exhibit is not a record exhibit of this case.")
    loaded = load_log(store, case_id, entry)
    if loaded.problem is not None:
        raise ApiError(409, "source_unavailable", f"An exhibit can't be read: {loaded.problem}.")
    return loaded


def _bytes(store: Store, case_id: str, x: LoadedLog) -> bytes:
    try:
        data = store.file_bytes(case_id, x.source.file_id)
    except OSError:
        data = None
    if data is None or sha256_hex(data) != x.source.file_sha256:
        raise ApiError(409, "source_unavailable", "An exhibit can't be read now.")
    return data


@cases_router.post(
    "/{case_id}/sectors/check",
    response_model=CaseSectorsResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Check carrier sector records against a dated site inventory (experimental)",
)
def check_sector_records(
    case_id: CaseIdPath, body: SectorCheckRequest, response: Response, store: Store
) -> CaseSectorsResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot = check_pin(case, body.snapshot_id)
    if body.events.file_id == body.inventory.file_id:
        raise ApiError(422, "same_exhibit", "The events and the inventory are different exhibits.")
    ev = _load(store, case, case_id, body.events.file_id)
    iv = _load(store, case, case_id, body.inventory.file_id)
    if len(ev.records) > SECTOR_EVENTS_MAX or len(iv.records) > SECTOR_INVENTORY_MAX:
        raise ApiError(422, "too_many_records", "An exhibit has more records than one check holds.")
    edata, idata = _bytes(store, case_id, ev), _bytes(store, case_id, iv)
    inv_cols = [
        c
        for c in (
            body.inventory.site_column,
            body.inventory.sector_column,
            body.inventory.effective_to_column,
            body.inventory.entity_column,
            body.inventory.status_column,
            body.inventory.source_column,
        )
        if c
    ]
    try:
        payload = check_sectors(
            events=ev.records,
            event_cells=read_columns(edata, [body.events.site_column, body.events.sector_column]),
            event_decl=body.events,
            event_log=ev.declaration,
            inventory=iv.records,
            inventory_cells=read_columns(idata, inv_cols),
            inventory_decl=body.inventory,
            inventory_log=iv.declaration,
        )
    except SectorError as e:
        raise ApiError(409 if e.code == "source_changed" else 422, e.code, e.message) from None
    definite = sum(r.verdict in ("agrees", "disagrees") for r in payload.rows)
    reasons: Counter[str] = Counter(
        x for r in payload.rows if r.verdict in ("ambiguous", "abstained") for x in r.reasons
    )
    status: Literal["ready", "partial", "insufficient"] = (
        "insufficient" if definite == 0 else "partial" if reasons else "ready"
    )
    scope = EvidenceScope(
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        file_ids=(ev.source.file_id, iv.source.file_id),
    )
    request = body.model_dump(mode="json", exclude={"snapshot_id"})
    result = SectorsResult.seal(
        feature=SECTORS_FEATURE,
        feature_revision=SECTORS_REVISION,
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        config_sha256=sha256_hex(
            canonical(
                {
                    "sectors": SECTORS_REVISION,
                    "device_log": DEVICE_LOG_REVISION,
                    "request": request,
                    "exhibits": [
                        [x.source.file_id, x.source.file_sha256, x.source.parse_revision]
                        for x in (ev, iv)
                    ],
                }
            )
        ),
        status=status,
        reasons=tuple(sorted(reasons)),
        observation_class="derived_measurement",
        coverage=(
            CoverageCount(
                name="records_with_a_verdict",
                count=definite,
                unit="records",
                denominator=len(payload.rows),
                denominator_name="carrier records",
            ),
            CoverageCount(name="inventory_rows", count=payload.coverage.n_rows, unit="rows"),
            CoverageCount(
                name="unresolved_inventory_rows",
                count=payload.coverage.n_unresolved,
                unit="rows",
                denominator=payload.coverage.n_rows,
                denominator_name="inventory rows",
            ),
        ),
        payload=payload,
    )
    return CaseSectorsResponse(
        snapshot=snapshot, sources=[status_of(ev), status_of(iv)], result=result
    )
