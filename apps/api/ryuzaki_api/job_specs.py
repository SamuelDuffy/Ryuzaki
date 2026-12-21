"""Approved job specs (LE04 automation, competitor gap 9): a lab manager approves a scoped
request, and a local runner (`python -m ryuzaki_api.jobs_cli`) executes it once.

Routes (case routes pass the ER07 review-session guard like every case route):

- `POST .../lab/job-specs {request_id, sources}`: submit a spec (sources declared by name, size
  and SHA-256). Submitting the same scope again returns the existing live spec (200).
- `GET  .../lab/job-specs` and `.../{spec_id}`: with approval state, status, items and output.
- `POST .../{spec_id}/approve {scope_digest}`: the approval binds that exact scope digest
  (409 `scope_digest_mismatch` otherwise). Role label `lab_manager`.
- `POST .../{spec_id}/check {observed}`: compare the runner's sources with the declared ones.
- `POST .../{spec_id}/execute {idempotency_key, observed}`: the single execution. It opens one
  intake batch declaring every source and registers it as a lab processing run on the request.
  The same key again is a resume (200, `replayed`); a different key is refused
  (409 `spec_already_executed`); a key used by another spec of the case is refused
  (409 `idempotency_key_reused`).
- `GET  /v1/lab/job-specs`: every spec of every case (session-blinded names), for Jobs.

Invalidation. A spec's approval is ended for good (`job_spec_invalidated`) when the runner
observes a changed or missing source (check or execute), or when intake received bytes that differ
from a declared digest (`received_bytes_differ`, found on every read and before every action).
An invalidated spec cannot be approved or executed; if it was executing, its intake batch is
cancelled, so nothing more is committed under a stale approval. Exhibits committed before stay.

One committed output. The intake queue commits each item once (two-phase, idempotent, RP02), the
execution is keyed, and a resume reuses the same batch and run: retrying or resuming never
creates a second batch, run or exhibit for a source. Crash points: a batch opened but not yet
recorded is never uploaded to and is abandoned by intake; an execution recorded before its run
is registered gets the run on resume.

Storage: `<case>/lab/job_specs.json` (atomic, under the case store's lock; deleted with the
case). The trail gets ids, digests, counts, codes, role labels and the SHA-256 of the
idempotency key, never a source name.
"""

from __future__ import annotations

import logging
from typing import Annotated, Any

from fastapi import Path as PathParam
from fastapi import Response
from pydantic import ValidationError
from ryuzaki_core.job_specs import APPROVE_ROLES, EXECUTE_ROLES, SUBMIT_ROLES, compare_sources
from ryuzaki_core.lab import RUN_STATES, run_status
from ryuzaki_core.schemas.job_specs import (
    JOB_SPEC_ID_PATTERN,
    JOB_SPECS_PER_CASE_MAX,
    InvalidationReason,
    JobApproval,
    JobExecution,
    JobInvalidation,
    JobScope,
    JobSource,
    JobSpec,
)
from ryuzaki_core.schemas.lab import RoleLabel

from .audit import sha256_hex
from .cases import CaseIdPath, CaseStore, Store, _get, cases_router
from .errors import ApiError, error_responses, not_found
from .intake import IntakeRunner, Runner
from .lab import (
    _find,
    _lab_dir,
    _read_json,
    _requests,
    _save_and_record,
    create_lab_run,
    lab_router,
)
from .log_redaction import SafeStr
from .review_blinding import active_session
from .transport_intake import IntakeBatchCreate, IntakeItemIn
from .transport_job_specs import (
    JobItemOut,
    JobOutput,
    JobSpecApprove,
    JobSpecCheck,
    JobSpecCreate,
    JobSpecExecute,
    JobSpecListResponse,
    JobSpecOut,
    JobSpecRow,
    JobSpecsResponse,
    JobStatus,
)
from .transport_lab import LabRunCreate

log = logging.getLogger("ryuzaki_api.job_specs")

SpecIdPath = Annotated[str, PathParam(pattern=JOB_SPEC_ID_PATTERN)]
_SPECS = "/{case_id}/lab/job-specs"
_FILE = "job_specs.json"
_CLOSED_BATCH = frozenset({"cancelled", "abandoned"})
_PENDING = frozenset({"pending_upload", "receiving", "stored", "probing", "ready", "committing"})


# -- storage ----------------------------------------------------------------------------------


def _specs(store: CaseStore, case_id: str) -> list[JobSpec]:
    rows = _read_json(_lab_dir(store, case_id) / _FILE, "specs")
    return [JobSpec.model_validate(r) for r in rows]


def _save(store: CaseStore, case_id: str, rows: list[JobSpec], event: str, **fields: Any) -> None:
    _save_and_record(store, case_id, _FILE, "specs", rows, event, **fields)


def _index(rows: list[JobSpec], spec_id: str) -> int:
    for i, s in enumerate(rows):
        if s.spec_id == spec_id:
            return i
    raise not_found()


def _role(role: RoleLabel, allowed: frozenset[RoleLabel], step: str) -> None:
    if role not in allowed:
        names = " or ".join(sorted(r.replace("_", " ") for r in allowed))
        raise ApiError(422, "role_not_allowed", f"A job spec is {step} by the {names}.")


def _ids(spec: JobSpec) -> dict[str, Any]:
    return {
        "job_spec_id": spec.spec_id,
        "lab_request_id": spec.scope.request_id,
        "scope_digest": spec.scope_digest,
    }


# -- reading ----------------------------------------------------------------------------------


def _batch(runner: IntakeRunner, spec: JobSpec) -> dict[str, Any] | None:
    if spec.execution is None:
        return None
    with runner._lock:
        return runner._load(spec.scope.case_id, spec.execution.intake_batch_id)


def _invalidate(
    store: CaseStore,
    runner: IntakeRunner,
    rows: list[JobSpec],
    i: int,
    reason: InvalidationReason,
    n: int,
) -> JobSpec:
    """End the spec's approval for good; cancel its batch so nothing more is committed."""
    spec = rows[i]
    case_id = spec.scope.case_id
    inv = JobInvalidation(
        at=store.now(), reason=reason, scope_digest=spec.scope_digest, n_sources_affected=n
    )
    rows[i] = spec = spec.model_copy(update={"invalidation": inv})
    cancelled = False
    batch = _batch(runner, spec)
    if batch is not None and batch["state"] not in _CLOSED_BATCH:
        runner.cancel_batch(case_id, batch["batch_id"])
        cancelled = True
    _save(
        store,
        case_id,
        rows,
        "job_spec_invalidated",
        **_ids(spec),
        reason_code=reason,
        n_items=n,
        batch_cancelled=cancelled,
    )
    log.info("job spec invalidated spec=%s reason=%s", SafeStr(spec.spec_id), SafeStr(reason))
    return spec


def _sync(store: CaseStore, runner: IntakeRunner, rows: list[JobSpec], i: int) -> JobSpec:
    """Before every read and action: intake received bytes that differ from a declared digest
    invalidates the approval (the runner's own check could have been skipped)."""
    spec = rows[i]
    if spec.invalidation is not None:
        return spec
    batch = _batch(runner, spec)
    if batch is None:
        return spec
    bad = [it for it in batch["items"] if it.get("failure_code") == "digest_mismatch"]
    if not bad:
        return spec
    return _invalidate(store, runner, rows, i, "received_bytes_differ", len(bad))


def _status(spec: JobSpec, batch: dict[str, Any] | None) -> JobStatus:
    if spec.invalidation is not None:
        return "invalidated"
    if batch is None:
        return spec.approval_state
    return run_status(batch["state"])


def _out(spec: JobSpec, batch: dict[str, Any] | None, replayed: bool = False) -> JobSpecOut:
    items: list[JobItemOut] = []
    output = None
    if batch is not None:
        for k, it in enumerate(batch["items"]):
            items.append(
                JobItemOut(
                    item_id=it["item_id"],
                    source_index=k,
                    state=it["state"],
                    failure_code=it.get("failure_code") if it["state"] == "failed" else None,
                    file_id=it.get("file_id") if it["state"] == "committed" else None,
                    duplicate_of=it.get("duplicate_of") if it["state"] == "duplicate" else None,
                )
            )
        n = {s: sum(1 for x in items if x.state == s) for s in ("failed", "cancelled")}
        output = JobOutput(
            exhibit_ids=[x.file_id for x in items if x.file_id],
            n_committed=sum(1 for x in items if x.file_id),
            n_duplicate=sum(1 for x in items if x.state == "duplicate"),
            n_failed=n["failed"],
            n_cancelled=n["cancelled"],
            n_pending=sum(1 for x in items if x.state in _PENDING),
        )
    return JobSpecOut(
        spec=spec,
        approval_state=spec.approval_state,
        status=_status(spec, batch),
        replayed=replayed,
        items=items,
        output=output,
    )


def _read_one(store: CaseStore, runner: IntakeRunner, case_id: str, spec_id: str) -> JobSpecOut:
    with store._lock:
        rows = _specs(store, case_id)
        spec = _sync(store, runner, rows, _index(rows, spec_id))
        return _out(spec, _batch(runner, spec))


# -- routes -----------------------------------------------------------------------------------


@cases_router.post(
    _SPECS,
    status_code=201,
    response_model=JobSpecOut,
    responses=error_responses(400, 404, 409, 413, 422, 500),
    summary="Submit a job spec: a scoped request with declared sources, awaiting approval",
)
def create_job_spec(
    case_id: CaseIdPath, body: JobSpecCreate, response: Response, store: Store, runner: Runner
) -> JobSpecOut:
    _get(store, case_id)
    _role(body.actor_role, SUBMIT_ROLES, "submitted")
    s = runner._settings
    if len(body.sources) > s.intake_max_items:
        raise ApiError(422, "too_many_items", f"A job holds at most {s.intake_max_items} files.")
    if sum(x.size for x in body.sources) > s.intake_max_batch_bytes:
        raise ApiError(
            413, "batch_too_large", f"A job holds at most {s.intake_max_batch_bytes} bytes."
        )
    try:
        scope = JobScope(
            case_id=case_id, request_id=body.request_id, kind=body.kind, sources=tuple(body.sources)
        )
    except ValidationError:
        raise ApiError(422, "duplicate_source_name", "Each source is named once.") from None
    digest = scope.digest()
    with store._lock:
        _find(_requests(store, case_id), body.request_id)
        rows = _specs(store, case_id)
        same = next((x for x in rows if x.scope_digest == digest and x.invalidation is None), None)
        if same is not None:
            response.status_code = 200
            return _out(same, _batch(runner, same))
        if len(rows) >= JOB_SPECS_PER_CASE_MAX:
            raise ApiError(409, "too_many_job_specs", "A case holds at most 500 job specs.")
        n = max((int(x.spec_id[1:]) for x in rows), default=0) + 1
        spec = JobSpec(
            spec_id=f"J{n}",
            scope=scope,
            scope_digest=digest,
            submitted_at=store.now(),
            submitted_by_role=body.actor_role,
        )
        rows.append(spec)
        _save(
            store,
            case_id,
            rows,
            "job_spec_submitted",
            **_ids(spec),
            actor_role=body.actor_role,
            n_items=len(scope.sources),
            file_bytes=sum(x.size for x in scope.sources),
        )
    return _out(spec, None)


@cases_router.get(
    _SPECS,
    response_model=JobSpecListResponse,
    responses=error_responses(400, 404, 500),
    summary="The case's job specs with approval state, status and committed output",
)
def list_job_specs(
    case_id: CaseIdPath, response: Response, store: Store, runner: Runner
) -> JobSpecListResponse:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    runner.access(case_id)
    with store._lock:
        rows = _specs(store, case_id)
        out = []
        for i in range(len(rows)):
            spec = _sync(store, runner, rows, i)
            out.append(_out(spec, _batch(runner, spec)))
    return JobSpecListResponse(specs=out)


@cases_router.get(
    _SPECS + "/{spec_id}",
    response_model=JobSpecOut,
    responses=error_responses(400, 404, 500),
    summary="One job spec: approval, execution, items and committed output",
)
def get_job_spec(
    case_id: CaseIdPath, spec_id: SpecIdPath, response: Response, store: Store, runner: Runner
) -> JobSpecOut:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    runner.access(case_id)
    return _read_one(store, runner, case_id, spec_id)


@cases_router.post(
    _SPECS + "/{spec_id}/approve",
    response_model=JobSpecOut,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Approve a job spec: binds the reviewed scope digest",
)
def approve_job_spec(
    case_id: CaseIdPath, spec_id: SpecIdPath, body: JobSpecApprove, store: Store, runner: Runner
) -> JobSpecOut:
    _get(store, case_id)
    _role(body.actor_role, APPROVE_ROLES, "approved")
    with store._lock:
        rows = _specs(store, case_id)
        i = _index(rows, spec_id)
        spec = _sync(store, runner, rows, i)
        if spec.invalidation is not None:
            raise ApiError(
                409,
                "spec_invalidated",
                "Its sources changed after it was submitted. Submit a new spec.",
            )
        if body.scope_digest != spec.scope_digest:
            raise ApiError(
                409,
                "scope_digest_mismatch",
                "The approval names a different scope than this spec's. Reload and review it.",
            )
        if spec.approval is not None:
            return _out(spec, _batch(runner, spec))
        approval = JobApproval(at=store.now(), role=body.actor_role, scope_digest=spec.scope_digest)
        rows[i] = spec = spec.model_copy(update={"approval": approval})
        _save(store, case_id, rows, "job_spec_approved", **_ids(spec), actor_role=body.actor_role)
    return _out(spec, None)


def _check(
    store: CaseStore, runner: IntakeRunner, rows: list[JobSpec], i: int, observed: list[JobSource]
) -> JobSpec:
    spec = _sync(store, runner, rows, i)
    if spec.invalidation is not None:
        return spec
    found = compare_sources(spec.scope, observed)
    if found is None:
        return spec
    return _invalidate(store, runner, rows, i, *found)


@cases_router.post(
    _SPECS + "/{spec_id}/check",
    response_model=JobSpecOut,
    responses=error_responses(400, 404, 500),
    summary="Compare the runner's sources with the declared ones (a change invalidates)",
)
def check_job_spec(
    case_id: CaseIdPath, spec_id: SpecIdPath, body: JobSpecCheck, store: Store, runner: Runner
) -> JobSpecOut:
    _get(store, case_id)
    runner.access(case_id)
    with store._lock:
        rows = _specs(store, case_id)
        spec = _check(store, runner, rows, _index(rows, spec_id), body.observed)
        return _out(spec, _batch(runner, spec))


def _invalidated() -> ApiError:
    return ApiError(
        409,
        "approval_invalidated",
        "The sources no longer match the approved spec. Submit a new spec for approval.",
    )


def _ensure_run(
    store: CaseStore, runner: IntakeRunner, rows: list[JobSpec], i: int, role: RoleLabel
) -> JobSpec:
    """Register the execution's batch as a lab run on the request, once."""
    spec = rows[i]
    ex = spec.execution
    if ex is None or ex.run_id is not None:
        return spec
    case_id = spec.scope.case_id
    reqs = _requests(store, case_id)
    req = reqs[_find(reqs, spec.scope.request_id)]
    run = next((r for r in req.runs if r.intake_batch_id == ex.intake_batch_id), None)
    if run is None:
        out = create_lab_run(
            case_id,
            spec.scope.request_id,
            LabRunCreate(intake_batch_id=ex.intake_batch_id, actor_role=role),
            store,
            runner,
        )
        run_id = next(r.run.run_id for r in out.runs if r.run.intake_batch_id == ex.intake_batch_id)
    else:
        run_id = run.run_id
    rows[i] = spec = spec.model_copy(update={"execution": ex.model_copy(update={"run_id": run_id})})
    _save(store, case_id, rows, "job_spec_run_linked", **_ids(spec), lab_run_id=run_id)
    return spec


@cases_router.post(
    _SPECS + "/{spec_id}/execute",
    status_code=201,
    response_model=JobSpecOut,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Execute an approved spec once (the same idempotency key resumes it)",
)
def execute_job_spec(
    case_id: CaseIdPath,
    spec_id: SpecIdPath,
    body: JobSpecExecute,
    response: Response,
    store: Store,
    runner: Runner,
) -> JobSpecOut:
    case = _get(store, case_id)
    _role(body.actor_role, EXECUTE_ROLES, "executed")
    runner.access(case_id)
    key_sha = sha256_hex(body.idempotency_key)
    with store._lock:
        rows = _specs(store, case_id)
        i = _index(rows, spec_id)
        spec = _check(store, runner, rows, i, body.observed)
        if spec.invalidation is not None:
            raise _invalidated()
        if spec.approval is None:
            raise ApiError(409, "spec_not_approved", "A lab manager approves the spec first.")
        if spec.execution is not None:
            if spec.execution.idempotency_key != body.idempotency_key:
                raise ApiError(
                    409,
                    "spec_already_executed",
                    "This spec was executed under another idempotency key. Resume with that "
                    "key, or submit a new spec.",
                )
            spec = _ensure_run(store, runner, rows, i, body.actor_role)
            _save(
                store, case_id, rows, "job_spec_resumed", **_ids(spec), idempotency_sha256=key_sha
            )
            response.status_code = 200
            return _out(spec, _batch(runner, spec), replayed=True)
        if any(
            x.execution is not None and x.execution.idempotency_key == body.idempotency_key
            for x in rows
        ):
            raise ApiError(
                409, "idempotency_key_reused", "Another job spec of this case used that key."
            )
        reqs = _requests(store, case_id)
        req = reqs[_find(reqs, spec.scope.request_id)]
        if req.state not in RUN_STATES:
            raise ApiError(
                409,
                "request_not_in_progress",
                f"Jobs run for a request in progress (this one is {req.state}).",
            )
        batch = runner.open_batch(
            case,
            IntakeBatchCreate(
                items=[
                    IntakeItemIn(client_name=s.name, size=s.size, sha256=s.sha256)
                    for s in spec.scope.sources
                ]
            ),
        )
        ex = JobExecution(
            idempotency_key=body.idempotency_key,
            at=store.now(),
            role=body.actor_role,
            intake_batch_id=batch["batch_id"],
        )
        rows[i] = spec = spec.model_copy(update={"execution": ex})
        _save(
            store,
            case_id,
            rows,
            "job_spec_executed",
            **_ids(spec),
            intake_batch_id=ex.intake_batch_id,
            idempotency_sha256=key_sha,
            actor_role=body.actor_role,
            n_items=len(spec.scope.sources),
        )
        spec = _ensure_run(store, runner, rows, i, body.actor_role)
        log.info("job spec executed spec=%s", SafeStr(spec_id))
        return _out(spec, _batch(runner, spec))


@lab_router.get(
    "/job-specs",
    response_model=JobSpecsResponse,
    summary="Every job spec on this computer: approval state, status and committed count",
)
def lab_job_specs(response: Response, store: Store, runner: Runner) -> JobSpecsResponse:
    response.headers["Cache-Control"] = "no-store"
    out: list[JobSpecRow] = []
    for view in store.list():
        case_id = view["case_id"]
        hide = active_session(store.raw(case_id)) is not None
        runner.access(case_id)
        with store._lock:
            rows = _specs(store, case_id)
            for i in range(len(rows)):
                spec = _sync(store, runner, rows, i)
                o = _out(spec, _batch(runner, spec))
                a, inv = spec.approval, spec.invalidation
                out.append(
                    JobSpecRow(
                        case_id=case_id,
                        case_name=view["name"],
                        blinded=hide,
                        spec_id=spec.spec_id,
                        request_id=spec.scope.request_id,
                        kind=spec.scope.kind,
                        n_sources=len(spec.scope.sources),
                        bytes_declared=sum(s.size for s in spec.scope.sources),
                        scope_digest=spec.scope_digest,
                        submitted_at=spec.submitted_at,
                        submitted_by_role=spec.submitted_by_role,
                        approval_state=spec.approval_state,
                        approved_at=a.at if a else None,
                        approved_by_role=a.role if a else None,
                        invalidated_at=inv.at if inv else None,
                        invalidation_reason=inv.reason if inv else None,
                        status=o.status,
                        run_id=spec.execution.run_id if spec.execution else None,
                        n_committed=o.output.n_committed if o.output else None,
                    )
                )
    out.sort(key=lambda r: (r.submitted_at, r.case_id, r.spec_id), reverse=True)
    by: dict[str, int] = {}
    for r in out:
        by[r.approval_state] = by.get(r.approval_state, 0) + 1
    return JobSpecsResponse(rows=out, n_by_approval=by)
