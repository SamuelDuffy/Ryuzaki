"""Lab operations, first slice: examination requests, the lab queue, processing runs over the
RP02 intake queue, and per-case retention policy enforced on export and sharing.

Routes (case routes pass the ER07 review-session guard like every case route):

- `POST  /v1/cases/{case_id}/lab/requests`: register a request (state `submitted`).
- `GET   /v1/cases/{case_id}/lab/requests` and `.../{request_id}`: with runs, retention, trail.
- `PATCH .../{request_id}`: priority, due date, linked exhibits (`base_revision`, else 409).
- `POST  .../{request_id}/transitions`: submitted -> accepted -> assigned -> in_progress ->
  returned -> closed, by the role labels in `ryuzaki_core.lab.TRANSITIONS`.
- `POST  .../{request_id}/runs {intake_batch_id}`: a processing run over one intake batch;
  `.../runs/{run_id}/retry` retries the failed items; `.../runs/{run_id}/cancel`.
- `GET|PUT /v1/cases/{case_id}/retention`: the case's declared retention policy (revisions).
- `GET   /v1/lab/queue`: every request of every case, in queue order, with counts.

A run does not duplicate the intake queue: its inputs are the batch's declared items, and its
status, item outcomes and throughput counts are read from the batch (and failure history from
the audit trail) every time. Only the run's identity, inputs and retry attempts are stored here.

Retention enforcement: `enforce_retention` is called first by the export routes (case export,
RP10 redacted-copy export) and the sharing route (RP09 exhibit package). A refusal, a warning
that needs acknowledgement (`?retention_ack=true`) and an acknowledged warning are each recorded
(`retention_enforced`) before anything is built.

Storage: `<case>/lab/requests.json` and `<case>/lab/retention.json` (atomic, under the case
store's lock; deleted with the case). Every change is audited with ids, codes, role labels and
SHA-256 of the free text, never the text; if the trail can't be written the previous file is
restored (500).
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Query, Response
from fastapi import Path as PathParam
from pydantic import ValidationError
from ryuzaki_core.lab import (
    RUN_STATES,
    check_transition,
    decide_retention,
    is_overdue,
    queue_key,
    run_status,
)
from ryuzaki_core.schemas.lab import (
    LAB_REQUEST_ID_PATTERN,
    PROCESSING_RUN_ID_PATTERN,
    ExaminationRequest,
    ProcessingRun,
    RetentionAction,
    RetentionPolicy,
    RunAttempt,
    RunInput,
    StateChange,
)

from .audit import sha256_hex
from .cases import (
    CaseIdPath,
    CaseStore,
    Store,
    _audit_failed,
    _get,
    _write_atomic,
    cases_router,
    exhibit_ids,
)
from .errors import ApiError, error_responses, not_found
from .intake import IntakeRunner, Runner
from .log_redaction import SafeStr
from .review_blinding import active_session
from .transport_intake import IntakeRetryRequest
from .transport_lab import (
    LabQueueResponse,
    LabQueueRow,
    LabRequestCreate,
    LabRequestListResponse,
    LabRequestOut,
    LabRequestUpdate,
    LabRunAction,
    LabRunCreate,
    LabThroughput,
    LabTrailEntry,
    LabTransitionRequest,
    ProcessingRunOut,
    RetentionDeclare,
    RetentionOut,
    RunItemOut,
    RunThroughput,
)

log = logging.getLogger("ryuzaki_api.lab")

RequestIdPath = Annotated[str, PathParam(pattern=LAB_REQUEST_ID_PATTERN)]
RunIdPath = Annotated[str, PathParam(pattern=PROCESSING_RUN_ID_PATTERN)]
RetentionAck = Annotated[
    bool,
    Query(
        description="Go ahead although the case's retention policy warns (the acknowledgement "
        "is recorded). Has no effect on a refusal."
    ),
]

lab_router = APIRouter(prefix="/v1/lab", tags=["lab"])

_LAB_EVENTS = frozenset(
    {
        "lab_request_submitted",
        "lab_request_updated",
        "lab_request_transitioned",
        "lab_run_started",
        "lab_run_retried",
        "lab_run_cancelled",
    }
)


# -- storage ----------------------------------------------------------------------------------


def _lab_dir(store: CaseStore, case_id: str) -> Path:
    return store._case_dir(case_id) / "lab"


def _read_json(path: Path, key: str) -> list[dict[str, Any]]:
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return []
    try:
        records: list[dict[str, Any]] = json.loads(raw)[key]
    except (json.JSONDecodeError, KeyError, TypeError):
        log.warning("lab file unreadable file=%s", SafeStr(path.name))
        raise ApiError(500, "internal_error", "The case's lab records could not be read.") from None
    return records


def _requests(store: CaseStore, case_id: str) -> list[ExaminationRequest]:
    rows = _read_json(_lab_dir(store, case_id) / "requests.json", "requests")
    return [ExaminationRequest.model_validate(r) for r in rows]


def _policies(store: CaseStore, case_id: str) -> list[RetentionPolicy]:
    rows = _read_json(_lab_dir(store, case_id) / "retention.json", "revisions")
    return [RetentionPolicy.model_validate(r) for r in rows]


def _save_and_record(
    store: CaseStore, case_id: str, name: str, key: str, rows: list[Any], event: str, **fields: Any
) -> dict[str, Any]:
    """Write the new file, then the trail entry; restore the old file if the trail fails."""
    path = _lab_dir(store, case_id) / name
    try:
        previous: bytes | None = path.read_bytes()
    except FileNotFoundError:
        previous = None
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    data = [r.model_dump(mode="json") for r in rows]
    _write_atomic(path, json.dumps({key: data}, ensure_ascii=False).encode())
    try:
        entry = store.record(case_id, event, **fields)
    except OSError:
        if previous is None:
            path.unlink(missing_ok=True)
        else:
            _write_atomic(path, previous)
        raise _audit_failed() from None
    return entry


def _save_requests(
    store: CaseStore, case_id: str, rows: list[ExaminationRequest], event: str, **fields: Any
) -> None:
    _save_and_record(store, case_id, "requests.json", "requests", rows, event, **fields)


def _today(store: CaseStore) -> date:
    return store.now().date()


def _conflict() -> ApiError:
    return ApiError(
        409,
        "lab_request_conflict",
        "This request was changed after you opened it. Reload to see the current request.",
    )


def _find(rows: list[ExaminationRequest], request_id: str) -> int:
    for i, r in enumerate(rows):
        if r.request_id == request_id:
            return i
    raise not_found()


def _check_exhibits(case: dict[str, Any], ids: list[str]) -> tuple[str, ...]:
    if len(set(ids)) != len(ids):
        raise ApiError(422, "invalid_lab_request", "An exhibit is linked once.")
    unknown = sorted(set(ids) - exhibit_ids(case))
    if unknown:
        raise ApiError(422, "unknown_exhibit", f"The case has no exhibit {unknown[0]}.")
    return tuple(ids)


# -- retention --------------------------------------------------------------------------------


def _current_policy(store: CaseStore, case_id: str) -> RetentionPolicy | None:
    revs = _policies(store, case_id)
    return revs[-1] if revs else None


_ACTION_WORD = {"export": "Export", "share": "Sharing"}


def enforce_retention(
    store: CaseStore, case_id: str, action: RetentionAction, acknowledged: bool
) -> None:
    """Call first in an export or sharing route. Raises 409 when the case's declared policy
    refuses the action, or warns and was not acknowledged; records every decision a policy
    made (refused, ack_required, acknowledged)."""
    with store._lock:
        policy = _current_policy(store, case_id)
    outcome, rule = decide_retention(policy, action, _today(store), acknowledged)
    if policy is None or outcome == "allowed":
        return
    fields = {
        "retention_action": action,
        "retention_outcome": outcome,
        "retention_rule": rule,
        "policy_revision": policy.revision,
    }
    if outcome == "acknowledged":
        try:
            store.record(case_id, "retention_enforced", **fields)
        except OSError:
            raise _audit_failed() from None
        return
    store._audit_safe("retention_enforced", case_id=case_id, **fields)
    word = _ACTION_WORD[action]
    if rule == "retention_period_ended":
        raise ApiError(
            409,
            "retention_refused",
            f"{word} is refused: the case's declared retention period ended on "
            f"{policy.retain_until}. Recorded in the case history.",
        )
    if outcome == "refused":
        raise ApiError(
            409,
            "retention_refused",
            f"{word} is refused by the case's retention policy (revision {policy.revision}). "
            "Recorded in the case history.",
        )
    raise ApiError(
        409,
        "retention_ack_required",
        f"The case's retention policy (revision {policy.revision}) warns before "
        f"{action}. Acknowledge the warning to go ahead; both are recorded.",
    )


def _retention_out(store: CaseStore, case: dict[str, Any]) -> RetentionOut:
    revs = _policies(store, case["case_id"])
    cur = revs[-1] if revs else None
    today = _today(store)
    ex, ex_rule = decide_retention(cur, "export", today, False)
    sh, sh_rule = decide_retention(cur, "share", today, False)
    delete_after = store.delete_after(case)
    early = bool(cur and cur.retain_until and delete_after.date() <= cur.retain_until)
    return RetentionOut(
        case_id=case["case_id"],
        current=cur,
        revisions=revs,
        export_outcome=ex,
        export_rule_code=ex_rule,
        share_outcome=sh,
        share_rule_code=sh_rule,
        case_delete_after=delete_after,
        deletion_before_retention_end=early,
    )


# -- runs -------------------------------------------------------------------------------------


def _failures(entries: list[dict[str, Any]], batch_id: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for e in entries:
        if e.get("event") == "intake_item_failed" and e.get("intake_batch_id") == batch_id:
            out.setdefault(str(e.get("intake_item_id")), []).append(str(e.get("failure_code")))
    return out


def _run_out(
    runner: IntakeRunner, case_id: str, run: ProcessingRun, entries: list[dict[str, Any]]
) -> ProcessingRunOut:
    try:
        batch = runner.batch(case_id, run.intake_batch_id)
    except ApiError:
        raise ApiError(
            500, "internal_error", "A processing run's intake batch could not be read."
        ) from None
    fails = _failures(entries, run.intake_batch_id)
    items = [
        RunItemOut(
            item_id=i["item_id"],
            state=i["state"],
            failure_code=i.get("failure_code"),
            file_id=i.get("file_id") if i["state"] == "committed" else None,
            n_bytes=i.get("n_bytes"),
            failures=fails.get(i["item_id"], []),
        )
        for i in batch["items"]
    ]
    status = run_status(batch["state"])
    count = {s: sum(1 for i in items if i.state == s) for s in ("committed", "failed", "cancelled")}
    n_dup = sum(1 for i in items if i.state == "duplicate")
    last = datetime.fromisoformat(batch["updated_at"])
    finished = status in ("succeeded", "completed_with_errors", "cancelled", "abandoned")
    return ProcessingRunOut(
        run=run,
        status=status,
        batch_state=batch["state"],
        last_change_at=last,
        items=items,
        throughput=RunThroughput(
            n_inputs=len(run.inputs),
            n_committed=count["committed"],
            n_failed=count["failed"],
            n_duplicate=n_dup,
            n_cancelled=count["cancelled"],
            n_in_progress=len(items)
            - count["committed"]
            - count["failed"]
            - n_dup
            - count["cancelled"],
            bytes_declared=sum(x.size for x in run.inputs),
            bytes_committed=sum(i.n_bytes or 0 for i in items if i.state == "committed"),
            n_attempts=len(run.attempts),
            elapsed_seconds=(last - run.created_at).total_seconds() if finished else None,
        ),
    )


# -- output -----------------------------------------------------------------------------------


def _due(req: ExaminationRequest, today: date) -> int | None:
    return None if req.due_date is None else (req.due_date - today).days


def _trail(entries: list[dict[str, Any]], case_id: str, request_id: str) -> list[LabTrailEntry]:
    return [
        LabTrailEntry.model_validate(e)
        for e in entries
        if e.get("case_id") == case_id
        and e.get("lab_request_id") == request_id
        and e.get("event") in _LAB_EVENTS
    ]


def _request_out(
    store: CaseStore,
    runner: IntakeRunner,
    case: dict[str, Any],
    req: ExaminationRequest,
    entries: list[dict[str, Any]] | None = None,
) -> LabRequestOut:
    """Under the store's lock, so each run's batch and its failure history (the audit trail) are
    one snapshot: the intake worker writes a failure's audit entry and the batch under that same
    lock. Read apart, a retry that fails again in between showed the new failure in the item's
    state but not in its history (and the run was no longer running, so nothing re-read it).
    `entries`, when given, must have been read under the lock the caller still holds."""
    today = _today(store)
    held = exhibit_ids(case)
    with store._lock:
        if entries is None:
            entries = store._audit.entries()
        return LabRequestOut(
            request=req,
            case_name=case["name"],
            overdue=is_overdue(req, today),
            days_until_due=_due(req, today),
            missing_exhibits=[x for x in req.exhibit_ids if x not in held],
            runs=[_run_out(runner, case["case_id"], r, entries) for r in req.runs],
            retention=_retention_out(store, case),
            trail=_trail(entries, case["case_id"], req.request_id),
        )


# -- request routes ---------------------------------------------------------------------------

_REQ = "/{case_id}/lab/requests"


@cases_router.post(
    _REQ,
    status_code=201,
    response_model=LabRequestOut,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Register an examination request (modelled apart from the evidence it names)",
)
def create_lab_request(
    case_id: CaseIdPath, body: LabRequestCreate, store: Store, runner: Runner
) -> LabRequestOut:
    case = _get(store, case_id)
    with store._lock:
        case = store._fresh(case)
        rows = _requests(store, case_id)
        n = max((int(r.request_id[1:]) for r in rows), default=0) + 1
        if n > 9999:
            raise ApiError(409, "lab_requests_full", "A case holds at most 9999 requests.")
        now = store.now()
        req = ExaminationRequest(
            request_id=f"R{n}",
            case_id=case_id,
            requester=body.requester.strip() or "-",
            question=body.question,
            exhibit_ids=_check_exhibits(case, body.exhibit_ids),
            priority=body.priority,
            due_date=body.due_date,
            state="submitted",
            revision=1,
            submitted_at=now,
            updated_at=now,
            history=(
                StateChange(
                    at=now, from_state=None, to_state="submitted", actor_role=body.actor_role
                ),
            ),
        )
        _save_requests(
            store,
            case_id,
            [*rows, req],
            "lab_request_submitted",
            lab_request_id=req.request_id,
            actor_role=body.actor_role,
            to_state="submitted",
            priority=req.priority,
            due_date=req.due_date.isoformat() if req.due_date else None,
            n_exhibits=len(req.exhibit_ids),
            requester_sha256=sha256_hex(req.requester),
            question_sha256=sha256_hex(req.question),
        )
    log.info("lab request submitted case=%s request=%s", SafeStr(case_id), SafeStr(req.request_id))
    return _request_out(store, runner, case, req)


@cases_router.get(
    _REQ,
    response_model=LabRequestListResponse,
    responses=error_responses(400, 404),
    summary="The case's examination requests, oldest first",
)
def list_lab_requests(
    case_id: CaseIdPath, response: Response, store: Store, runner: Runner
) -> LabRequestListResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    runner.access(case_id)
    with store._lock:
        rows = _requests(store, case_id)
        entries = store._audit.entries()
        return LabRequestListResponse(
            requests=[_request_out(store, runner, case, r, entries) for r in rows]
        )


@cases_router.get(
    _REQ + "/{request_id}",
    response_model=LabRequestOut,
    responses=error_responses(400, 404),
    summary="One examination request: state, runs, the case's retention policy, its trail",
)
def get_lab_request(
    case_id: CaseIdPath, request_id: RequestIdPath, response: Response, store: Store, runner: Runner
) -> LabRequestOut:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    runner.access(case_id)
    with store._lock:
        rows = _requests(store, case_id)
    req = rows[_find(rows, request_id)]
    return _request_out(store, runner, case, req)


@cases_router.patch(
    _REQ + "/{request_id}",
    response_model=LabRequestOut,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Change a request's priority, due date or linked exhibits",
)
def update_lab_request(
    case_id: CaseIdPath,
    request_id: RequestIdPath,
    body: LabRequestUpdate,
    store: Store,
    runner: Runner,
) -> LabRequestOut:
    case = _get(store, case_id)
    sent = body.model_fields_set - {"base_revision", "actor_role"}
    with store._lock:
        case = store._fresh(case)
        rows = _requests(store, case_id)
        i = _find(rows, request_id)
        req = rows[i]
        if req.revision != body.base_revision:
            raise _conflict()
        if req.state == "closed":
            raise ApiError(409, "lab_request_closed", "A closed request is not changed.")
        changes: dict[str, Any] = {}
        if "priority" in sent and body.priority is not None and body.priority != req.priority:
            changes["priority"] = body.priority
        if "due_date" in sent and body.due_date != req.due_date:
            changes["due_date"] = body.due_date
        if "exhibit_ids" in sent and body.exhibit_ids is not None:
            ids = _check_exhibits(case, body.exhibit_ids)
            if ids != req.exhibit_ids:
                changes["exhibit_ids"] = ids
        if not changes:
            return _request_out(store, runner, case, req)
        new = req.model_copy(
            update={**changes, "revision": req.revision + 1, "updated_at": store.now()}
        )
        new = ExaminationRequest.model_validate(new.model_dump())
        rows[i] = new
        _save_requests(
            store,
            case_id,
            rows,
            "lab_request_updated",
            lab_request_id=request_id,
            actor_role=body.actor_role,
            changed=sorted(changes),
            priority=new.priority,
            due_date=new.due_date.isoformat() if new.due_date else None,
            n_exhibits=len(new.exhibit_ids),
        )
    return _request_out(store, runner, case, new)


@cases_router.post(
    _REQ + "/{request_id}/transitions",
    response_model=LabRequestOut,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Move a request to its next state (accept, assign, start, return, close)",
)
def transition_lab_request(
    case_id: CaseIdPath,
    request_id: RequestIdPath,
    body: LabTransitionRequest,
    store: Store,
    runner: Runner,
) -> LabRequestOut:
    case = _get(store, case_id)
    with store._lock:
        rows = _requests(store, case_id)
        i = _find(rows, request_id)
        req = rows[i]
        if req.revision != body.base_revision:
            raise _conflict()
        problem = check_transition(
            req.state, body.to_state, body.actor_role, body.reason, body.assignee
        )
        if problem is not None:
            raise ApiError(
                409 if problem == "transition_not_allowed" else 422,
                problem,
                f"A request that is {req.state} cannot go to {body.to_state} this way "
                f"({problem.replace('_', ' ')}).",
            )
        now = store.now()
        assignee = req.assignee
        if body.to_state == "assigned":
            assignee = body.assignee
        elif body.to_state == "accepted":
            assignee = None
        step = StateChange(
            at=now,
            from_state=req.state,
            to_state=body.to_state,
            actor_role=body.actor_role,
            reason=body.reason,
        )
        new = ExaminationRequest.model_validate(
            {
                **req.model_dump(),
                "state": body.to_state,
                "assignee": assignee,
                "revision": req.revision + 1,
                "updated_at": now,
                "history": [*req.model_dump()["history"], step.model_dump()],
            }
        )
        rows[i] = new
        _save_requests(
            store,
            case_id,
            rows,
            "lab_request_transitioned",
            lab_request_id=request_id,
            actor_role=body.actor_role,
            from_state=req.state,
            to_state=body.to_state,
            reason_code=body.reason,
            assignee_sha256=sha256_hex(assignee)
            if body.to_state == "assigned" and assignee
            else None,
        )
    log.info(
        "lab request transitioned request=%s to=%s", SafeStr(request_id), SafeStr(body.to_state)
    )
    return _request_out(store, runner, case, new)


# -- run routes -------------------------------------------------------------------------------


def _run_index(req: ExaminationRequest, run_id: str) -> int:
    for k, r in enumerate(req.runs):
        if r.run_id == run_id:
            return k
    raise not_found()


def _require_running(req: ExaminationRequest) -> None:
    if req.state not in RUN_STATES:
        raise ApiError(
            409,
            "request_not_in_progress",
            f"Processing runs belong to a request in progress (this one is {req.state}).",
        )


def _replace_run(
    req: ExaminationRequest, k: int, run: ProcessingRun, now: datetime
) -> ExaminationRequest:
    runs = list(req.runs)
    runs[k] = run
    return req.model_copy(
        update={"runs": tuple(runs), "revision": req.revision + 1, "updated_at": now}
    )


@cases_router.post(
    _REQ + "/{request_id}/runs",
    status_code=201,
    response_model=LabRequestOut,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Start a processing run over one intake batch (its declared items are the inputs)",
)
def create_lab_run(
    case_id: CaseIdPath,
    request_id: RequestIdPath,
    body: LabRunCreate,
    store: Store,
    runner: Runner,
) -> LabRequestOut:
    case = _get(store, case_id)
    runner.access(case_id)
    batch = runner.batch(case_id, body.intake_batch_id)
    with store._lock:
        rows = _requests(store, case_id)
        i = _find(rows, request_id)
        req = rows[i]
        _require_running(req)
        if batch["state"] in ("cancelled", "abandoned"):
            raise ApiError(409, "batch_closed", "That intake batch is closed.")
        used = {r.intake_batch_id for x in rows for r in x.runs}
        if body.intake_batch_id in used:
            raise ApiError(409, "batch_in_use", "That intake batch is already a processing run.")
        undeclared = [it["item_id"] for it in batch["items"] if not it.get("client_sha256")]
        if undeclared:
            raise ApiError(
                422,
                "run_inputs_undeclared",
                f"Every input of a run is declared with its SHA-256 before it is sent "
                f"({len(undeclared)} item(s) of that batch were not).",
            )
        now = store.now()
        n = max((int(r.run_id[1:]) for r in req.runs), default=0) + 1
        run = ProcessingRun(
            run_id=f"P{n}",
            intake_batch_id=body.intake_batch_id,
            inputs=tuple(
                RunInput(item_id=it["item_id"], size=it["size"], sha256=it["client_sha256"])
                for it in batch["items"]
            ),
            created_at=now,
            actor_role=body.actor_role,
            attempts=(
                RunAttempt(
                    attempt=1,
                    at=now,
                    trigger="initial",
                    actor_role=body.actor_role,
                    item_ids=tuple(it["item_id"] for it in batch["items"]),
                ),
            ),
        )
        try:
            new = req.model_copy(
                update={"runs": (*req.runs, run), "revision": req.revision + 1, "updated_at": now}
            )
            new = ExaminationRequest.model_validate(new.model_dump())
        except ValidationError:
            raise ApiError(409, "too_many_runs", "A request holds at most 50 runs.") from None
        rows[i] = new
        _save_requests(
            store,
            case_id,
            rows,
            "lab_run_started",
            lab_request_id=request_id,
            lab_run_id=run.run_id,
            intake_batch_id=body.intake_batch_id,
            actor_role=body.actor_role,
            attempt=1,
            n_items=len(run.inputs),
            file_bytes=sum(x.size for x in run.inputs),
        )
    return _request_out(store, runner, case, new)


@cases_router.post(
    _REQ + "/{request_id}/runs/{run_id}/retry",
    response_model=LabRequestOut,
    responses=error_responses(400, 404, 409, 500),
    summary="Retry a run's failed items (a new attempt in its retry history)",
)
def retry_lab_run(
    case_id: CaseIdPath,
    request_id: RequestIdPath,
    run_id: RunIdPath,
    body: LabRunAction,
    store: Store,
    runner: Runner,
) -> LabRequestOut:
    case = _get(store, case_id)
    runner.access(case_id)
    with store._lock:
        rows = _requests(store, case_id)
        i = _find(rows, request_id)
        req = rows[i]
        k = _run_index(req, run_id)
        _require_running(req)
        run = req.runs[k]
        batch = runner.batch(case_id, run.intake_batch_id)
        if batch["state"] in ("cancelled", "abandoned"):
            raise ApiError(409, "batch_closed", "That run's intake batch is closed.")
        failed = [it["item_id"] for it in batch["items"] if it["state"] == "failed"]
        if not failed:
            raise ApiError(409, "nothing_to_retry", "The run has no failed items.")
        for item_id in failed:
            runner.retry(case_id, run.intake_batch_id, item_id, IntakeRetryRequest())
        now = store.now()
        attempt = RunAttempt(
            attempt=len(run.attempts) + 1,
            at=now,
            trigger="retry",
            actor_role=body.actor_role,
            item_ids=tuple(failed),
        )
        new_run = run.model_copy(update={"attempts": (*run.attempts, attempt)})
        rows[i] = new = _replace_run(req, k, new_run, now)
        _save_requests(
            store,
            case_id,
            rows,
            "lab_run_retried",
            lab_request_id=request_id,
            lab_run_id=run_id,
            intake_batch_id=run.intake_batch_id,
            actor_role=body.actor_role,
            attempt=attempt.attempt,
            n_items=len(failed),
        )
    return _request_out(store, runner, case, new)


@cases_router.post(
    _REQ + "/{request_id}/runs/{run_id}/cancel",
    response_model=LabRequestOut,
    responses=error_responses(400, 404, 409, 500),
    summary="Cancel a run (its intake batch is cancelled; committed exhibits stay)",
)
def cancel_lab_run(
    case_id: CaseIdPath,
    request_id: RequestIdPath,
    run_id: RunIdPath,
    body: LabRunAction,
    store: Store,
    runner: Runner,
) -> LabRequestOut:
    case = _get(store, case_id)
    runner.access(case_id)
    with store._lock:
        rows = _requests(store, case_id)
        i = _find(rows, request_id)
        req = rows[i]
        run = req.runs[_run_index(req, run_id)]
        runner.cancel_batch(case_id, run.intake_batch_id)
        _save_requests(
            store,
            case_id,
            rows,
            "lab_run_cancelled",
            lab_request_id=request_id,
            lab_run_id=run_id,
            intake_batch_id=run.intake_batch_id,
            actor_role=body.actor_role,
        )
    return _request_out(store, runner, case, req)


# -- retention routes -------------------------------------------------------------------------


@cases_router.get(
    "/{case_id}/retention",
    response_model=RetentionOut,
    responses=error_responses(400, 404),
    summary="The case's declared retention policy and what it does to export and sharing now",
)
def get_retention(case_id: CaseIdPath, response: Response, store: Store) -> RetentionOut:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    with store._lock:
        return _retention_out(store, case)


@cases_router.put(
    "/{case_id}/retention",
    response_model=RetentionOut,
    responses=error_responses(400, 404, 409, 500),
    summary="Declare the case's retention policy (a new revision; earlier ones are kept)",
)
def declare_retention(case_id: CaseIdPath, body: RetentionDeclare, store: Store) -> RetentionOut:
    case = _get(store, case_id)
    with store._lock:
        revs = _policies(store, case_id)
        current = revs[-1].revision if revs else None
        if body.base_revision != current:
            raise ApiError(
                409,
                "retention_conflict",
                "The retention policy was changed after you opened it. Reload to see it.",
            )
        policy = RetentionPolicy(
            case_id=case_id,
            revision=(current or 0) + 1,
            basis=body.basis,
            reference=body.reference,
            retain_until=body.retain_until,
            export_rule=body.export_rule,
            share_rule=body.share_rule,
            declared_by_role=body.declared_by_role,
            declared_at=store.now(),
        )
        _save_and_record(
            store,
            case_id,
            "retention.json",
            "revisions",
            [*revs, policy],
            "retention_declared",
            policy_revision=policy.revision,
            retention_basis=policy.basis,
            retain_until=policy.retain_until.isoformat() if policy.retain_until else None,
            export_rule=policy.export_rule,
            share_rule=policy.share_rule,
            actor_role=policy.declared_by_role,
            reference_sha256=sha256_hex(policy.reference),
        )
        return _retention_out(store, case)


# -- the lab queue ----------------------------------------------------------------------------


@lab_router.get(
    "/queue",
    response_model=LabQueueResponse,
    summary="Every examination request on this computer, in queue order, with counts",
)
def lab_queue(
    response: Response,
    store: Store,
    runner: Runner,
    include_closed: Annotated[bool, Query(description="Also list closed requests.")] = False,
) -> LabQueueResponse:
    response.headers["Cache-Control"] = "no-store"
    today = _today(store)
    found: list[tuple[dict[str, Any], ExaminationRequest]] = []
    blinded: dict[str, bool] = {}
    for view in store.list():  # the session view: a blinded case's name is withheld too
        case_id = view["case_id"]
        blinded[case_id] = active_session(store.raw(case_id)) is not None
        runner.access(case_id)
        with store._lock:
            found.extend((view, r) for r in _requests(store, case_id))
    found.sort(key=lambda cr: queue_key(cr[1], today))
    with store._lock:  # one snapshot of the batches and the audit trail (see _request_out)
        entries = store._audit.entries()
        run_outs = [
            [_run_out(runner, c["case_id"], r, entries) for r in req.runs] for c, req in found
        ]
    rows: list[LabQueueRow] = []
    by_status: dict[str, int] = {}
    totals = {"committed": 0, "failed": 0, "bytes": 0, "retries": 0, "runs": 0}
    n_by_state: dict[str, int] = {}
    for (case, req), runs in zip(found, run_outs, strict=True):
        n_by_state[req.state] = n_by_state.get(req.state, 0) + 1
        for ro in runs:
            by_status[ro.status] = by_status.get(ro.status, 0) + 1
            totals["runs"] += 1
            totals["committed"] += ro.throughput.n_committed
            totals["failed"] += ro.throughput.n_failed
            totals["bytes"] += ro.throughput.bytes_committed
            totals["retries"] += ro.throughput.n_attempts - 1
        if req.state == "closed" and not include_closed:
            continue
        hide = blinded[case["case_id"]]
        rows.append(
            LabQueueRow(
                position=len(rows) + 1,
                case_id=case["case_id"],
                case_name=case["name"],
                request_id=req.request_id,
                state=req.state,
                priority=req.priority,
                due_date=req.due_date,
                overdue=is_overdue(req, today),
                days_until_due=_due(req, today),
                requester=None if hide else req.requester,
                question=None if hide else req.question,
                assignee=None if hide else req.assignee,
                n_exhibits=len(req.exhibit_ids),
                n_runs=len(req.runs),
                last_run_status=runs[-1].status if runs else None,
                submitted_at=req.submitted_at,
                updated_at=req.updated_at,
                blinded=hide,
            )
        )
    return LabQueueResponse(
        as_of=today,
        rows=rows,
        n_by_state=n_by_state,
        n_overdue=sum(1 for _, r in found if is_overdue(r, today)),
        n_unassigned=sum(1 for _, r in found if r.state in ("submitted", "accepted")),
        throughput=LabThroughput(
            n_runs=totals["runs"],
            runs_by_status=by_status,
            n_items_committed=totals["committed"],
            n_items_failed=totals["failed"],
            bytes_committed=totals["bytes"],
            n_retries=totals["retries"],
        ),
    )
