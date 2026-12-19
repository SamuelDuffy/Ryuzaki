"""ER07 sequential disclosure: start a review session, record a decision and release the next
stage, end a session.

- `POST /v1/cases/{id}/review-sessions` declares the stages up front and starts the session.
  Stage 0 is released at once.
- `GET /v1/cases/{id}/review-sessions` lists the sessions. While one is active, it lists that
  session only, and its later stages show their labels only.
- `GET /v1/cases/{id}/review-sessions/{session_id}` returns one session.
- `POST .../{session_id}/decisions` records the examiner's decision on the current stage with
  an access record (the session view's snapshot and released context at that moment), then
  releases the next stage. On the last stage it completes the session instead.
- `POST .../{session_id}/end` ends the session early. That is recorded, and decisions already
  made keep their access records.

Every change is written to the case, then audited (`review_session_started`,
`review_stage_released`, `review_decision_recorded`, `review_session_ended`). If the audit
cannot be written, the case is put back and nothing is returned. The audit trail gets ids,
hashes, counts and context item names only: the decision statement goes as SHA-256 and
length.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import Path as PathParam
from fastapi import Response
from pydantic import BaseModel, ConfigDict, Field
from textstyle_core.schemas.disclosure import (
    CONTEXT_ITEMS,
    STAGES_MAX,
    STAGES_MIN,
    STATEMENT_MAX,
    AccessRecord,
    ContextItem,
    ReleaseStage,
    ReviewDecision,
    ReviewSession,
)
from textstyle_core.schemas.evidence import DIGEST_ID_PATTERN

from .audit import canonical, sha256_hex
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, cases_router, exhibit_ids
from .errors import ApiError, error_responses, not_found
from .evidence_events import case_snapshot
from .review_blinding import SESSIONS_KEY, active_session, session_view

SessionIdPath = Annotated[str, PathParam(pattern=DIGEST_ID_PATTERN)]


class _Out(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReviewSessionCreate(_In):
    stages: list[ReleaseStage] = Field(min_length=STAGES_MIN, max_length=STAGES_MAX)
    """In release order. Exhibits and context items named by no stage stay withheld for the
    whole session."""


class ReviewDecisionCreate(_In):
    stage_index: int = Field(ge=0)
    """The stage the decision is about: must be the session's current stage (409 otherwise),
    so a repeated click cannot release two stages."""
    statement: str = Field(min_length=1, max_length=STATEMENT_MAX)


class ReviewStageView(_Out):
    stage_index: int
    label: str
    released: bool
    file_ids: list[str] | None
    """None while the session is active and the stage is not released yet."""
    context: list[ContextItem] | None


class ReviewSessionView(_Out):
    session_id: str
    case_id: str
    status: Literal["active", "completed", "ended_early"]
    created_at: datetime
    ended_at: datetime | None
    declaration_sha256: str
    n_stages: int
    current_stage: int
    stages: list[ReviewStageView]
    released_file_ids: list[str]
    released_context: list[ContextItem]
    withheld_context: list[ContextItem]
    """Context items not readable now (names only)."""
    n_withheld_exhibits: int
    decisions: list[ReviewDecision]


class ReviewSessionsResponse(_Out):
    active: ReviewSessionView | None
    sessions: list[ReviewSessionView]
    """Oldest first. While a session is active, that session only."""


def _sessions(case: dict[str, Any]) -> list[ReviewSession]:
    return [ReviewSession.model_validate(s) for s in case.get(SESSIONS_KEY, [])]


def _n_withheld(case: dict[str, Any], session: ReviewSession) -> int:
    return len(exhibit_ids(case) - session.released_file_ids())


def _view(case: dict[str, Any], session: ReviewSession) -> ReviewSessionView:
    active = session.status == "active"
    released = session.released_context()
    return ReviewSessionView(
        session_id=session.session_id,
        case_id=session.case_id,
        status=session.status,
        created_at=session.created_at,
        ended_at=session.ended_at,
        declaration_sha256=session.declaration_sha256,
        n_stages=len(session.stages),
        current_stage=session.current_stage,
        stages=[
            ReviewStageView(
                stage_index=i,
                label=s.label,
                released=i <= session.current_stage,
                file_ids=list(s.file_ids) if i <= session.current_stage or not active else None,
                context=list(s.context) if i <= session.current_stage or not active else None,
            )
            for i, s in enumerate(session.stages)
        ],
        released_file_ids=sorted(session.released_file_ids(), key=lambda f: int(f[1:])),
        released_context=list(released),
        withheld_context=[c for c in CONTEXT_ITEMS if c not in released],
        n_withheld_exhibits=_n_withheld(case, session),
        decisions=list(session.decisions),
    )


def _raw(store: CaseStore, case_id: str) -> dict[str, Any]:
    case = store.raw(case_id)
    if case is None:
        raise not_found()
    return case


def _find(case: dict[str, Any], session_id: str) -> ReviewSession:
    session = next((s for s in _sessions(case) if s.session_id == session_id), None)
    if session is None:
        raise not_found()
    return session


def _replace(case: dict[str, Any], session: ReviewSession) -> list[dict[str, Any]]:
    return [
        session.model_dump(mode="json") if s.get("session_id") == session.session_id else s
        for s in case.get(SESSIONS_KEY, [])
    ]


def _current(case: dict[str, Any], session_id: str) -> ReviewSession:
    session = _find(case, session_id)
    if session.status != "active":
        raise ApiError(409, "review_session_ended", "This review session has ended.")
    return session


def _release_fields(session: ReviewSession, i: int) -> dict[str, Any]:
    stage = session.stages[i]
    return {
        "review_session_id": session.session_id,
        "stage_index": i,
        "released_file_ids": list(stage.file_ids),
        "released_context": list(stage.context),
    }


@cases_router.post(
    "/{case_id}/review-sessions",
    status_code=201,
    response_model=ReviewSessionView,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Start a review session: declare its release stages; the first is released now",
)
def start_review_session(
    case_id: CaseIdPath, body: ReviewSessionCreate, response: Response, store: Store
) -> ReviewSessionView:
    response.headers["Cache-Control"] = "no-store"
    plan = [s.model_dump(mode="json") for s in body.stages]
    made: dict[str, ReviewSession] = {}

    def change(case: dict[str, Any]) -> list[dict[str, Any]]:
        if active_session(case) is not None:
            raise ApiError(
                409, "review_session_active", "A review session is already active on this case."
            )
        known = exhibit_ids(case)
        if any(f not in known for s in body.stages for f in s.file_ids):
            raise ApiError(422, "unknown_exhibit", "A stage names an exhibit this case lacks.")
        try:
            session = ReviewSession(
                session_id=secrets.token_hex(16),
                case_id=case_id,
                created_at=store.now(),
                status="active",
                stages=tuple(body.stages),
                declaration_sha256=sha256_hex(canonical(plan)),
                current_stage=0,
            )
        except ValueError:
            raise ApiError(
                422,
                "invalid_review_plan",
                "Each exhibit may be released by one stage only, and the first stage must "
                "release at least one exhibit.",
            ) from None
        made["s"] = session
        return [*case.get(SESSIONS_KEY, []), session.model_dump(mode="json")]

    def audit() -> None:
        s = made["s"]
        store.record(
            case_id,
            "review_session_started",
            review_session_id=s.session_id,
            n_stages=len(s.stages),
            declaration_sha256=s.declaration_sha256,
        )
        store.record(case_id, "review_stage_released", **_release_fields(s, 0))

    case = _save(store, case_id, change, audit)
    return _view(case, made["s"])


def _save(
    store: CaseStore,
    case_id: str,
    change: Callable[[dict[str, Any]], list[dict[str, Any]]],
    audit: Callable[[], None],
) -> dict[str, Any]:
    _raw(store, case_id)
    try:
        return store.save_review_sessions(case_id, change, audit)
    except FileNotFoundError:
        raise not_found() from None
    except OSError:
        raise _audit_failed() from None


@cases_router.get(
    "/{case_id}/review-sessions",
    response_model=ReviewSessionsResponse,
    responses=error_responses(400, 404),
    summary="The case's review sessions (while one is active: that session only)",
)
def list_review_sessions(
    case_id: CaseIdPath, response: Response, store: Store
) -> ReviewSessionsResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _raw(store, case_id)
    active = active_session(case)
    sessions = [active] if active is not None else _sessions(case)
    return ReviewSessionsResponse(
        active=None if active is None else _view(case, active),
        sessions=[_view(case, s) for s in sessions],
    )


@cases_router.get(
    "/{case_id}/review-sessions/{session_id}",
    response_model=ReviewSessionView,
    responses=error_responses(400, 404),
    summary="One review session, its released stages and its recorded decisions",
)
def get_review_session(
    case_id: CaseIdPath, session_id: SessionIdPath, response: Response, store: Store
) -> ReviewSessionView:
    response.headers["Cache-Control"] = "no-store"
    case = _raw(store, case_id)
    active = active_session(case)
    if active is not None and active.session_id != session_id:
        raise not_found()
    return _view(case, _find(case, session_id))


@cases_router.post(
    "/{case_id}/review-sessions/{session_id}/decisions",
    response_model=ReviewSessionView,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Record the decision on the current stage, then release the next stage",
)
def record_review_decision(
    case_id: CaseIdPath,
    session_id: SessionIdPath,
    body: ReviewDecisionCreate,
    response: Response,
    store: Store,
) -> ReviewSessionView:
    response.headers["Cache-Control"] = "no-store"
    statement = body.statement.strip()
    if not statement:
        raise ApiError(422, "statement_empty", "Write the decision before releasing more.")
    made: dict[str, Any] = {}

    def change(case: dict[str, Any]) -> list[dict[str, Any]]:
        session = _current(case, session_id)
        i = session.current_stage
        if body.stage_index != i:
            raise ApiError(
                409,
                "stage_conflict",
                "That stage is no longer the current one: the session moved on since this "
                "page was opened. Reopen the session.",
            )
        access = AccessRecord(
            stage_index=i,
            snapshot=case_snapshot(session_view(case)),
            context=session.released_context(),
            n_withheld_exhibits=_n_withheld(case, session),
        )
        decision = ReviewDecision(
            stage_index=i,
            recorded_at=store.now(),
            statement=statement,
            statement_sha256=sha256_hex(statement),
            access=access,
            access_sha256=sha256_hex(canonical(access.model_dump(mode="json"))),
        )
        last = i + 1 == len(session.stages)
        nxt = ReviewSession.model_validate(
            {
                **session.model_dump(),
                "decisions": (*session.decisions, decision),
                "current_stage": i if last else i + 1,
                "status": "completed" if last else "active",
                "ended_at": store.now() if last else None,
            }
        )
        made.update(session=nxt, decision=decision, last=last)
        return _replace(case, nxt)

    def audit() -> None:
        s: ReviewSession = made["session"]
        d: ReviewDecision = made["decision"]
        store.record(
            case_id,
            "review_decision_recorded",
            review_session_id=s.session_id,
            stage_index=d.stage_index,
            statement_sha256=d.statement_sha256,
            statement_length=len(d.statement),
            access_sha256=d.access_sha256,
            snapshot_id=d.access.snapshot.snapshot_id,
        )
        if made["last"]:
            store.record(
                case_id,
                "review_session_ended",
                review_session_id=s.session_id,
                stage_index=s.current_stage,
                end_reason="completed",
            )
        else:
            store.record(case_id, "review_stage_released", **_release_fields(s, s.current_stage))

    case = _save(store, case_id, change, audit)
    return _view(case, made["session"])


@cases_router.post(
    "/{case_id}/review-sessions/{session_id}/end",
    response_model=ReviewSessionView,
    responses=error_responses(400, 404, 409, 500),
    summary="End the review session early (recorded; earlier decisions are kept)",
)
def end_review_session(
    case_id: CaseIdPath, session_id: SessionIdPath, response: Response, store: Store
) -> ReviewSessionView:
    response.headers["Cache-Control"] = "no-store"
    made: dict[str, ReviewSession] = {}

    def change(case: dict[str, Any]) -> list[dict[str, Any]]:
        session = _current(case, session_id)
        nxt = ReviewSession.model_validate(
            {**session.model_dump(), "status": "ended_early", "ended_at": store.now()}
        )
        made["s"] = nxt
        return _replace(case, nxt)

    def audit() -> None:
        s = made["s"]
        store.record(
            case_id,
            "review_session_ended",
            review_session_id=s.session_id,
            stage_index=s.current_stage,
            end_reason="ended_early",
        )

    case = _save(store, case_id, change, audit)
    return _view(case, made["s"])
