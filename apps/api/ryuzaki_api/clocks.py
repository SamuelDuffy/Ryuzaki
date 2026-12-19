"""Cross-device clock reconciliation (BT01, experimental).

`POST /v1/cases/{case_id}/clocks/reconcile` takes the examiner's declarations (reference log,
anchors as matched record refs with an uncertainty, resets, the records to place) and returns
a `clock_reconciliation` AnalysisResult (`derived_measurement`, payload status
`experimental`) over the case's device-log snapshot. Every interval names the anchors it used,
and every anchor names its records. Offset-only; drift is not offered. Nothing is matched or
detected automatically, and no message or label text enters the result.

`POST /v1/cases/{case_id}/clocks/fit` (BT01 follow-up) is the same under a declared model
(`offset`, or `drift` within a declared ppm bound) and adds a drift estimate per clock segment,
withheld when the anchors are insufficient (`clocks-v2`, feature revision 2). `run_fit` is
shared with the saved-declaration routes (`clock_declarations`).

Errors use the repository envelope with fixed codes; no value from the request is echoed.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from typing import Any, cast

from fastapi import Response
from ryuzaki_core.clocks import CLOCK_FIT_REVISION, CLOCKS_REVISION, ReconcileError, fit, reconcile
from ryuzaki_core.ingest.device_records import DEVICE_LOG_REVISION
from ryuzaki_core.schemas import CaseSnapshot, CoverageCount, EvidenceScope
from ryuzaki_core.schemas.clock_fit import ClockFitPayload, ClockFitResult, ClockFitSettings
from ryuzaki_core.schemas.clocks import (
    CLOCKS_FEATURE,
    ClockResetDeclaration,
    ClocksPayload,
    ClocksResult,
    DeviceRecordRef,
)

from .audit import canonical, sha256_hex
from .cases import CaseIdPath, CaseStore, Store, _get, cases_router
from .device_logs import LoadedLog, check_pin, load_log, status_of
from .errors import ApiError, error_responses
from .transport import CaseClocksResponse, ClockReconcileRequest, DeviceLogSourceStatus
from .transport_clocks import CaseClockFitResponse, ClockFitRequest

_PLACED = ("reference", "bounded")


Body = ClockReconcileRequest | ClockFitSettings


def _refs(body: Body) -> list[DeviceRecordRef]:
    return [r for a in body.anchors for r in a.records] + list(body.targets)


def _check_ref(ref: DeviceRecordRef, case_id: str, logs: dict[str, LoadedLog]) -> None:
    if ref.case_id != case_id:
        raise ApiError(422, "ref_other_case", "A record ref belongs to another case.")
    x = logs.get(ref.file_id)
    if x is None:
        raise ApiError(422, "unknown_file", "A record ref names no device log of this case.")
    if (ref.file_sha256, ref.parse_revision) != (x.source.file_sha256, x.source.parse_revision):
        raise ApiError(
            409, "revision_incompatible", "A record ref names other bytes or another reading."
        )


def resolve(body: Body, case_id: str, logs: dict[str, LoadedLog]) -> None:
    """Every ref of `body` names a record of a readable device log of this case, as it is
    now (ApiError with a fixed code otherwise)."""
    if body.reference_file_id not in logs:
        raise ApiError(422, "unknown_file", "The reference names no device log of this case.")
    for r in body.resets:
        if r.file_id not in logs:
            raise ApiError(422, "unknown_file", "A reset names no device log of this case.")
    refs = _refs(body)
    for ref in refs:
        _check_ref(ref, case_id, logs)
    needed = {body.reference_file_id, *(r.file_id for r in refs), *(r.file_id for r in body.resets)}
    bad = sorted({str(logs[f].problem) for f in needed if logs[f].problem is not None})
    if bad:
        raise ApiError(409, "source_unavailable", f"A device log can't be read: {', '.join(bad)}.")
    rows = {(r.ref.file_id, r.ref.source_row): r.ref for x in logs.values() for r in x.records}
    for ref in refs:
        known = rows.get((ref.file_id, ref.source_row))
        if known is None:
            raise ApiError(404, "ref_not_found", "A record ref names no record of that log.")
        if known != ref:
            raise ApiError(
                409, "revision_incompatible", "A record ref's native values differ from the log."
            )
    for r in body.resets:
        if (r.file_id, r.first_source_row) not in rows:
            raise ApiError(422, "unknown_reset_row", "A reset names no record of that log.")
    if len(set(body.targets)) != len(body.targets):
        raise ApiError(422, "duplicate_target", "A record is listed twice to place.")


def _seal(
    body: Body,
    case_id: str,
    snapshot: CaseSnapshot,
    loaded: dict[str, LoadedLog],
    payload: ClocksPayload | ClockFitPayload,
    *,
    revision: str,
    reasons: Counter[str],
) -> dict[str, Any]:
    """The `AnalysisResult` fields shared by both result revisions."""
    available = [x for x in loaded.values() if x.problem is None]
    targets = [p for p in payload.placements if p.role == "target"]
    n_placed = sum(p.status in _PLACED for p in targets)
    reasons.update(p.status for p in payload.placements if p.status not in _PLACED)
    if any(c.status == "inconsistent" for c in payload.held_out_checks):
        reasons["held_out_inconsistent"] += 1
    if len(available) < len(loaded):
        reasons["source_unavailable"] += 1
    status: Any = "insufficient" if n_placed == 0 else "partial" if reasons else "ready"
    request = body.model_dump(mode="json", exclude={"snapshot_id"})
    return {
        "feature": CLOCKS_FEATURE,
        "feature_revision": revision,
        "case_id": case_id,
        "snapshot_id": snapshot.snapshot_id,
        "scope": EvidenceScope(
            case_id=case_id,
            snapshot_id=snapshot.snapshot_id,
            file_ids=tuple(x.source.file_id for x in available),
        ),
        "config_sha256": sha256_hex(
            canonical({"clocks": revision, "device_log": DEVICE_LOG_REVISION, "request": request})
        ),
        "status": status,
        "reasons": tuple(sorted(reasons)),
        "observation_class": "derived_measurement",
        "coverage": (
            CoverageCount(
                name="device_records",
                count=sum(len(x.records) for x in available),
                unit="records",
            ),
            CoverageCount(
                name="fit_anchors",
                count=sum(a.role == "fit" for a in body.anchors),
                unit="anchors",
            ),
            CoverageCount(
                name="targets_placed",
                count=n_placed,
                unit="records",
                denominator=len(targets),
                denominator_name="targets",
            ),
        ),
        "payload": payload,
    }


def _inputs(
    loaded: dict[str, LoadedLog],
) -> tuple[list[Any], dict[str, Any]]:
    available = [x for x in loaded.values() if x.problem is None]
    return (
        [r for x in available for r in x.records],
        {x.source.file_id: x.declaration for x in available},
    )


def load_logs(store: CaseStore, case_id: str, case: dict[str, Any]) -> dict[str, LoadedLog]:
    return {f["file_id"]: load_log(store, case_id, f) for f in case.get("device_logs", [])}


def sources_of(loaded: dict[str, LoadedLog]) -> list[DeviceLogSourceStatus]:
    return [status_of(x) for x in sorted(loaded.values(), key=lambda x: x.source.file_id)]


def run_fit(
    body: ClockFitSettings, case_id: str, snapshot: CaseSnapshot, loaded: dict[str, LoadedLog]
) -> ClockFitResult:
    """A `clocks-v2` fit of `body` over the loaded device logs (ApiError when a declaration
    can't be used)."""
    resolve(body, case_id, loaded)
    records, declarations = _inputs(loaded)
    try:
        payload = fit(
            records,
            declarations,
            reference_file_id=body.reference_file_id,
            anchors=body.anchors,
            resets=body.resets,
            targets=body.targets,
            model=body.model,
            drift_ppm_max=body.drift_ppm_max,
            minimum_span_s=body.minimum_span_s,
        )
    except ReconcileError as e:
        raise ApiError(422, e.code, e.message) from None
    reasons: Counter[str] = Counter()
    target_segments = {(t.file_id, _segment(t, body.resets)) for t in body.targets}
    if body.model == "drift" and any(
        d.status == "inconclusive" and (d.file_id, d.segment) in target_segments
        for d in payload.drift
    ):
        reasons["drift_inconclusive"] += 1
    fields = _seal(
        body, case_id, snapshot, loaded, payload, revision=CLOCK_FIT_REVISION, reasons=reasons
    )
    return cast(ClockFitResult, ClockFitResult.seal(**fields))


def _segment(ref: DeviceRecordRef, resets: Sequence[ClockResetDeclaration]) -> int:
    return sum(
        1 for r in resets if r.file_id == ref.file_id and ref.source_row >= r.first_source_row
    )


@cases_router.post(
    "/{case_id}/clocks/reconcile",
    response_model=CaseClocksResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Place device records on one reference clock from declared anchors (experimental)",
)
def reconcile_clocks(
    case_id: CaseIdPath, body: ClockReconcileRequest, response: Response, store: Store
) -> CaseClocksResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot = check_pin(case, body.snapshot_id)
    loaded = load_logs(store, case_id, case)
    resolve(body, case_id, loaded)
    records, declarations = _inputs(loaded)
    try:
        payload = reconcile(
            records,
            declarations,
            reference_file_id=body.reference_file_id,
            anchors=body.anchors,
            resets=body.resets,
            targets=body.targets,
        )
    except ReconcileError as e:
        raise ApiError(422, e.code, e.message) from None
    fields = _seal(
        body, case_id, snapshot, loaded, payload, revision=CLOCKS_REVISION, reasons=Counter()
    )
    return CaseClocksResponse(
        snapshot=snapshot, sources=sources_of(loaded), result=ClocksResult.seal(**fields)
    )


@cases_router.post(
    "/{case_id}/clocks/fit",
    response_model=CaseClockFitResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Fit device clocks to one reference clock, offset or linear drift (experimental)",
)
def fit_clocks(
    case_id: CaseIdPath, body: ClockFitRequest, response: Response, store: Store
) -> CaseClockFitResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot = check_pin(case, body.snapshot_id)
    loaded = load_logs(store, case_id, case)
    return CaseClockFitResponse(
        snapshot=snapshot,
        sources=sources_of(loaded),
        result=run_fit(body, case_id, snapshot, loaded),
    )
