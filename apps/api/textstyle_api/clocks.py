"""Cross-device clock reconciliation (BT01, experimental).

`POST /v1/cases/{case_id}/clocks/reconcile` takes the examiner's declarations (reference log,
anchors as matched record refs with an uncertainty, resets, the records to place) and returns
a `clock_reconciliation` AnalysisResult (`derived_measurement`, payload status
`experimental`) over the case's device-log snapshot. Every interval names the anchors it used,
and every anchor names its records. Offset-only; drift is not offered. Nothing is matched or
detected automatically, and no message or label text enters the result.

Errors use the repository envelope with fixed codes; no value from the request is echoed.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from fastapi import Response
from textstyle_core.clocks import CLOCKS_REVISION, ReconcileError, reconcile
from textstyle_core.ingest.device_records import DEVICE_LOG_REVISION
from textstyle_core.schemas import CoverageCount, EvidenceScope
from textstyle_core.schemas.clocks import CLOCKS_FEATURE, ClocksResult, DeviceRecordRef

from .audit import canonical, sha256_hex
from .cases import CaseIdPath, Store, _get, cases_router
from .device_logs import LoadedLog, check_pin, load_log, status_of
from .errors import ApiError, error_responses
from .transport import CaseClocksResponse, ClockReconcileRequest

_PLACED = ("reference", "bounded")


def _refs(body: ClockReconcileRequest) -> list[DeviceRecordRef]:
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


def _resolve(body: ClockReconcileRequest, case_id: str, logs: dict[str, LoadedLog]) -> None:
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
    loaded = {f["file_id"]: load_log(store, case_id, f) for f in case.get("device_logs", [])}
    _resolve(body, case_id, loaded)
    available = [x for x in loaded.values() if x.problem is None]
    records = [r for x in available for r in x.records]
    try:
        payload = reconcile(
            records,
            {x.source.file_id: x.declaration for x in available},
            reference_file_id=body.reference_file_id,
            anchors=body.anchors,
            resets=body.resets,
            targets=body.targets,
        )
    except ReconcileError as e:
        raise ApiError(422, e.code, e.message) from None
    targets = [p for p in payload.placements if p.role == "target"]
    n_placed = sum(p.status in _PLACED for p in targets)
    reasons: Counter[str] = Counter(p.status for p in payload.placements if p.status not in _PLACED)
    if any(c.status == "inconsistent" for c in payload.held_out_checks):
        reasons["held_out_inconsistent"] += 1
    unavailable = len(available) < len(loaded)
    if unavailable:
        reasons["source_unavailable"] += 1
    status: Any = "insufficient" if n_placed == 0 else "partial" if reasons else "ready"
    scope = EvidenceScope(
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        file_ids=tuple(x.source.file_id for x in available),
    )
    request = body.model_dump(mode="json", exclude={"snapshot_id"})
    result = ClocksResult.seal(
        feature=CLOCKS_FEATURE,
        feature_revision=CLOCKS_REVISION,
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        config_sha256=sha256_hex(
            canonical(
                {
                    "clocks": CLOCKS_REVISION,
                    "device_log": DEVICE_LOG_REVISION,
                    "request": request,
                }
            )
        ),
        status=status,
        reasons=tuple(sorted(reasons)),
        observation_class="derived_measurement",
        coverage=(
            CoverageCount(name="device_records", count=len(records), unit="records"),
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
        payload=payload,
    )
    return CaseClocksResponse(
        snapshot=snapshot,
        sources=[status_of(x) for x in sorted(loaded.values(), key=lambda x: x.source.file_id)],
        result=result,
    )
