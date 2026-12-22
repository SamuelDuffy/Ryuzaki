"""LE04, first slice: one read-only list of the processing jobs on this computer.

`GET /v1/lab/jobs` lists every RP02 intake batch of every case once. A batch that a lab
processing run wraps is listed as that run (kind `lab_run`, with its request and run ids and its
recorded attempts); any other batch is listed as an intake batch (attempts = 1 + the retries of
its items). Status uses the lab run vocabulary (`ryuzaki_core.lab.run_status`); counts and times
are read from the batch every time. There is no new job engine: retry and cancel stay on the
intake queue and the request page.

A case in an ER07 review session is listed with its session-view name only; its jobs carry ids,
states, counts and times, never a file name.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import Query, Response
from ryuzaki_core.lab import run_status
from ryuzaki_core.schemas.lab import ProcessingRun

from .cases import Store
from .intake import Runner, item_received_bytes
from .lab import _requests, _today, lab_router
from .review_blinding import active_session
from .transport_custody import JobRow, JobsResponse

_FINISHED = frozenset({"succeeded", "completed_with_errors", "cancelled", "abandoned"})
_ACTIVE_FIRST = {"running": 0, "awaiting_input": 1}
_COUNTED = ("committed", "failed", "duplicate", "cancelled")


def _row(
    case_id: str,
    name: str,
    hide: bool,
    batch: dict[str, Any],
    run: tuple[str, ProcessingRun] | None,
) -> JobRow:
    items = batch["items"]
    n = {s: sum(1 for i in items if i["state"] == s) for s in _COUNTED}
    status = run_status(batch["state"])
    created = datetime.fromisoformat(batch["created_at"])
    updated = datetime.fromisoformat(batch["updated_at"])
    finished = updated if status in _FINISHED else None
    if run is not None:
        attempts = len(run[1].attempts)
    else:
        attempts = 1 + sum(int(i.get("retries", 0)) for i in items)
    return JobRow(
        job_id=batch["batch_id"],
        kind="lab_run" if run else "intake_batch",
        case_id=case_id,
        case_name=name,
        blinded=hide,
        request_id=run[0] if run else None,
        run_id=run[1].run_id if run else None,
        status=status,
        batch_state=batch["state"],
        n_items=len(items),
        n_committed=n["committed"],
        n_failed=n["failed"],
        n_duplicate=n["duplicate"],
        n_cancelled=n["cancelled"],
        n_in_progress=len(items) - sum(n.values()),
        n_bytes_declared=sum(int(i["size"]) for i in items),
        n_bytes_received=sum(item_received_bytes(i) for i in items),
        attempts=attempts,
        created_at=created,
        updated_at=updated,
        finished_at=finished,
        elapsed_seconds=(finished - created).total_seconds() if finished else None,
    )


@lab_router.get(
    "/jobs",
    response_model=JobsResponse,
    summary="Every intake batch and lab run on this computer: status, attempts, timings",
)
def list_jobs(
    response: Response,
    store: Store,
    runner: Runner,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> JobsResponse:
    response.headers["Cache-Control"] = "no-store"
    rows: list[JobRow] = []
    for view in store.list():
        case_id = view["case_id"]
        hide = active_session(store.raw(case_id)) is not None
        runner.access(case_id)
        with store._lock:
            runs = {
                r.intake_batch_id: (req.request_id, r)
                for req in _requests(store, case_id)
                for r in req.runs
            }
            batches = runner.batches(case_id)
        rows.extend(_row(case_id, view["name"], hide, b, runs.get(b["batch_id"])) for b in batches)
    rows.sort(key=lambda r: (_ACTIVE_FIRST.get(r.status, 2), -r.updated_at.timestamp(), r.job_id))
    by_status: dict[str, int] = {}
    for r in rows:
        by_status[r.status] = by_status.get(r.status, 0) + 1
    return JobsResponse(
        as_of=_today(store),
        rows=rows[offset : offset + limit],
        n_total=len(rows),
        n_by_status=by_status,
        offset=offset,
        limit=limit,
    )
