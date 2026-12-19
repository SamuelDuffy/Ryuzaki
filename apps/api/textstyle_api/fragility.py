"""Evidence fragility runs of a case (examination review ER03).

- `POST /v1/cases/{case_id}/fragility`: freeze a plan (analysis input, tolerance, every
  perturbation), run the baseline and each perturbation through the analysis adapter, store
  the run and return it.
- `GET  /v1/cases/{case_id}/fragility`: every stored run, in creation order, each marked
  `current` when it was computed on the case's current snapshot.

Adapters (`textstyle_core.fragility`): `plane_measurement` (BT04, experimental: each view's
image ref goes through RP01 `resolve_ref` and must be a whole image) and `timeline_counts`
(the timeline route's scope, projection and cache). A perturbation must name an input of the
plan (a view, a control point of that view, an exhibit in the timeline scope), else 422
`invalid_perturbation`. Results are `derived_measurement`s and descriptive; a run never
states a conclusion.

Shared sources: ER09's dependency graph is not on main, so the driver names other exhibits of
the snapshot with byte-identical content (`same_source_as`, `identical_bytes`) only.

Storage: `<case>/fragility.json` (0600, atomic, under the case store's lock; deleted and expired
with the case), at most `RUNS_MAX` runs (409 `fragility_runs_full`). Every save is recorded
(`fragility_run_saved`: run and plan ids, analysis, counts), never a value or a point. If the
trail can't be written the previous file is restored and nothing is saved (500). Errors use the
repository envelope; no request value is echoed.
"""

from __future__ import annotations

import json
import logging
import secrets
from collections import defaultdict
from datetime import datetime
from typing import Any

from fastapi import Response
from pydantic import Field, ValidationError
from textstyle_core.fragility import PlaneAdapter, TimelineAdapter, run_plan
from textstyle_core.ingest import PARSER_VERSION
from textstyle_core.ingest.projection import PROJECTION_REVISION
from textstyle_core.schemas import CaseSnapshot
from textstyle_core.schemas.fragility import (
    AnalysisInput,
    ExcludeControl,
    ExcludeExhibit,
    FragilityPlan,
    FragilityRun,
    Perturbation,
    PlaneFragilityInput,
    SetPlacementSigma,
    TimelineFragilityInput,
    Tolerance,
)

from .case_manifest import resolve_ref
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, _get, _write_atomic, cases_router
from .device_logs import check_pin
from .errors import ApiError, error_responses
from .evidence_events import load_scope, resolve_scope
from .log_redaction import SafeStr
from .routes import Services, Svc
from .timeline import _cached_load
from .transport import _In, _Out

log = logging.getLogger("textstyle_api.fragility")

RUNS_MAX = 50


class FragilityRunRequest(_In):
    snapshot_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    input: AnalysisInput
    tolerance: Tolerance
    perturbations: list[Perturbation] = Field(min_length=1, max_length=40)


class FragilityRunOut(_Out):
    run: FragilityRun
    current: bool
    """Computed on the case's current snapshot (else its inputs may have changed since)."""


class FragilityRunsResponse(_Out):
    snapshot: CaseSnapshot
    runs: list[FragilityRunOut]


# -- storage ----------------------------------------------------------------------------------


def _path(store: CaseStore, case_id: str) -> Any:
    return store._case_dir(case_id) / "fragility.json"


def _read_raw(store: CaseStore, case_id: str) -> bytes | None:
    try:
        return bytes(_path(store, case_id).read_bytes())
    except FileNotFoundError:
        return None


def stored_runs(store: CaseStore, case_id: str) -> list[FragilityRun]:
    raw = _read_raw(store, case_id)
    if raw is None:
        return []
    try:
        return [FragilityRun.model_validate(r) for r in json.loads(raw)["runs"]]
    except (json.JSONDecodeError, KeyError, TypeError, ValidationError):
        log.warning("fragility runs unreadable case=%s", SafeStr(case_id))
        raise ApiError(
            500, "internal_error", "The case's fragility runs could not be read."
        ) from None


def _save(store: CaseStore, case_id: str, run: FragilityRun) -> None:
    with store._lock:
        runs = stored_runs(store, case_id)
        if len(runs) >= RUNS_MAX:
            raise ApiError(
                409, "fragility_runs_full", f"A case keeps at most {RUNS_MAX} fragility runs."
            )
        path = _path(store, case_id)
        previous = _read_raw(store, case_id)
        body = {"runs": [r.model_dump(mode="json") for r in [*runs, run]]}
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        _write_atomic(path, json.dumps(body, ensure_ascii=False).encode())
        try:
            store.record(
                case_id,
                "fragility_run_saved",
                run_id=run.run_id,
                plan_id=run.plan_id,
                snapshot_id=run.snapshot_id,
                analysis=run.plan.input.analysis,
                n_perturbations=len(run.perturbations),
                n_beyond_tolerance=run.n_beyond_tolerance,
                n_status_changed=run.n_status_changed,
            )
        except OSError:
            if previous is None:
                path.unlink(missing_ok=True)
            else:
                _write_atomic(path, previous)
            raise _audit_failed() from None


# -- adapters ---------------------------------------------------------------------------------


def _invalid(message: str) -> ApiError:
    return ApiError(422, "invalid_perturbation", message)


def _plane_adapter(
    svc: Services, store: CaseStore, case: dict[str, Any], plan: FragilityPlan
) -> PlaneAdapter:
    inp = plan.input
    assert isinstance(inp, PlaneFragilityInput)
    dims: dict[str, tuple[int, int]] = {}
    for view in inp.views:
        read = resolve_ref(svc, store, case, view.image)
        d = read.exhibit.dimensions
        if read.exhibit.artifact_kind != "image" or d is None or view.image.derivative:
            raise ApiError(422, "not_an_image", "A view names no image with known dimensions.")
        if view.image.locator.kind != "image" or view.image.locator.region is not None:
            raise ApiError(422, "whole_image_required", "Name each whole image (no region).")
        dims[view.image.file_id] = (d.width, d.height)
    views = {v.image.file_id: v for v in inp.views}
    for p in plan.perturbations:
        target = p.file_id if isinstance(p, ExcludeExhibit | ExcludeControl) else None
        if isinstance(p, SetPlacementSigma):
            target = p.file_id
        if target is not None and target not in views:
            raise _invalid("A perturbation names an exhibit that is not a view of the plan.")
        if isinstance(p, ExcludeControl) and not any(
            c.point_id == p.point_id for c in views[p.file_id].declaration.controls
        ):
            raise _invalid("A perturbation names a control point the view does not declare.")
    return PlaneAdapter(input=inp, dimensions=dims)


def _timeline_adapter(
    svc: Services, store: CaseStore, case: dict[str, Any], plan: FragilityPlan, pin: str | None
) -> TimelineAdapter:
    inp = plan.input
    assert isinstance(inp, TimelineFragilityInput)
    _snapshot, scope = resolve_scope(
        case,
        pin,
        list(inp.file_ids) or None,
        list(inp.account_refs) or None,
        start=inp.start,
        end=inp.end,
        undated="include",
    )
    loaded, available = load_scope(svc, store, case, scope, _cached_load)
    events = {
        x.source.file_id: [
            e
            for e in x.events
            if not scope.account_refs or e.account.account_ref in scope.account_refs
        ]
        for x in available
    }
    unavailable = tuple(x.source.file_id for x in loaded if x.problem is not None)
    in_scope = set(events) | set(unavailable)
    for p in plan.perturbations:
        if isinstance(p, ExcludeExhibit) and p.file_id not in in_scope:
            raise _invalid("A perturbation names an exhibit that is not in the timeline scope.")
    return TimelineAdapter(
        input=inp,
        events=events,
        unavailable=unavailable,
        projection_version=f"projection-{PROJECTION_REVISION}/parser-{PARSER_VERSION}",
    )


def _same_source(snapshot: CaseSnapshot) -> Any:
    by_hash: dict[str, list[str]] = defaultdict(list)
    for s in snapshot.sources:
        by_hash[s.file_sha256].append(s.file_id)
    sha = {s.file_id: s.file_sha256 for s in snapshot.sources}

    def same(file_id: str) -> tuple[str, ...]:
        return tuple(f for f in by_hash.get(sha.get(file_id, ""), []) if f != file_id)

    return same


# -- routes -----------------------------------------------------------------------------------


@cases_router.post(
    "/{case_id}/fragility",
    response_model=FragilityRunOut,
    status_code=201,
    responses=error_responses(400, 404, 409, 422),
    summary="Run and store a fragility report under a frozen perturbation plan (descriptive)",
)
def create_fragility_run(
    case_id: CaseIdPath, body: FragilityRunRequest, response: Response, svc: Svc, store: Store
) -> FragilityRunOut:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot = check_pin(case, body.snapshot_id)
    try:
        plan = FragilityPlan(
            case_id=case_id,
            input=body.input,
            tolerance=body.tolerance,
            perturbations=tuple(body.perturbations),
        )
    except ValidationError as e:
        msg = str(e.errors()[0].get("msg", "invalid")).removeprefix("Value error, ")
        raise ApiError(422, "invalid_plan", f"The fragility plan is not valid: {msg}.") from None
    adapter: PlaneAdapter | TimelineAdapter
    if isinstance(plan.input, PlaneFragilityInput):
        adapter = _plane_adapter(svc, store, case, plan)
    else:
        adapter = _timeline_adapter(svc, store, case, plan, snapshot.snapshot_id)
    baseline, outcomes = run_plan(plan, adapter, _same_source(snapshot))
    created: datetime = store.now()
    plan_id = plan.plan_id()
    run = FragilityRun(
        run_id=secrets.token_hex(16),
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        plan_id=plan_id,
        plan=plan,
        adapter_revision=adapter.revision,
        created_at=created,
        experimental=adapter.experimental,
        baseline=baseline,
        perturbations=outcomes,
        n_beyond_tolerance=sum(o.verdict == "beyond_tolerance" for o in outcomes),
        n_status_changed=sum(o.verdict == "status_changed" for o in outcomes),
    )
    _save(store, case_id, run)
    return FragilityRunOut(run=run, current=True)


@cases_router.get(
    "/{case_id}/fragility",
    response_model=FragilityRunsResponse,
    responses=error_responses(404),
    summary="The case's stored fragility runs (descriptive)",
)
def list_fragility_runs(
    case_id: CaseIdPath, response: Response, store: Store
) -> FragilityRunsResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot = check_pin(case, None)
    runs = stored_runs(store, case_id)
    return FragilityRunsResponse(
        snapshot=snapshot,
        runs=[FragilityRunOut(run=r, current=r.snapshot_id == snapshot.snapshot_id) for r in runs],
    )
