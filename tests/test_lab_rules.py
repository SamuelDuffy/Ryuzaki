"""Lab slice rules (ryuzaki_core.lab): transitions, retention decisions, run status."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError
from ryuzaki_core.lab import TRANSITIONS, check_transition, decide_retention, run_status
from ryuzaki_core.schemas.lab import (
    REQUEST_STATES,
    ExaminationRequest,
    ProcessingRun,
    RetentionPolicy,
    RunAttempt,
    RunInput,
    StateChange,
)

T0 = datetime(2026, 1, 1, tzinfo=UTC)
CASE = "a" * 32


def _policy(**kw: object) -> RetentionPolicy:
    base: dict[str, object] = {
        "case_id": CASE,
        "revision": 1,
        "basis": "agency_policy",
        "reference": "synthetic",
        "export_rule": "allow",
        "share_rule": "allow",
        "declared_by_role": "lab_manager",
        "declared_at": T0,
    }
    return RetentionPolicy.model_validate({**base, **kw})


def test_every_state_is_reachable_and_closed_is_final() -> None:
    targets = {to for (_, to) in TRANSITIONS}
    assert targets | {"submitted"} == set(REQUEST_STATES)
    assert not [k for k in TRANSITIONS if k[0] == "closed"]


@pytest.mark.parametrize(
    ("cur", "to", "role", "reason", "assignee", "want"),
    [
        ("submitted", "accepted", "lab_manager", None, None, None),
        ("submitted", "assigned", "lab_manager", None, "x", "transition_not_allowed"),
        ("submitted", "accepted", "requester", None, None, "role_not_allowed"),
        ("accepted", "assigned", "lab_manager", None, None, "assignee_required"),
        ("assigned", "in_progress", "examiner", None, "x", "assignee_not_allowed"),
        ("returned", "closed", "requester", "completed", None, None),
        ("returned", "closed", "requester", "withdrawn", None, "reason_not_allowed"),
        ("accepted", "closed", "lab_manager", None, None, "reason_required"),
        ("in_progress", "returned", "examiner", "completed", None, "reason_not_allowed"),
    ],
)
def test_check_transition(
    cur: str, to: str, role: str, reason: str | None, assignee: str | None, want: str | None
) -> None:
    assert check_transition(cur, to, role, reason, assignee) == want  # type: ignore[arg-type]


def test_retention_decisions() -> None:
    today = date(2026, 1, 1)
    assert decide_retention(None, "export", today, False) == ("allowed", "no_policy")
    warn = _policy(export_rule="warn", share_rule="refuse")
    assert decide_retention(warn, "export", today, False) == ("ack_required", "policy_warns")
    assert decide_retention(warn, "export", today, True) == ("acknowledged", "policy_warns")
    assert decide_retention(warn, "share", today, True) == ("refused", "policy_refuses")
    ended = _policy(retain_until=date(2025, 12, 31))
    assert decide_retention(ended, "export", today, True) == ("refused", "retention_period_ended")
    # The last day of the period is still inside it.
    last = _policy(retain_until=today)
    assert decide_retention(last, "share", today, False) == ("allowed", "policy_allows")


def test_run_status_covers_every_batch_state() -> None:
    states = ["open", "processing", "complete", "complete_with_errors", "cancelled", "abandoned"]
    assert [run_status(s) for s in states] == [
        "awaiting_input",
        "running",
        "succeeded",
        "completed_with_errors",
        "cancelled",
        "abandoned",
    ]


def test_request_contract_invariants() -> None:
    step = StateChange(at=T0, from_state=None, to_state="submitted", actor_role="requester")
    base: dict[str, object] = {
        "request_id": "R1",
        "case_id": CASE,
        "requester": "synthetic",
        "question": "synthetic",
        "priority": "normal",
        "state": "submitted",
        "revision": 1,
        "submitted_at": T0,
        "updated_at": T0,
        "history": [step],
    }
    ExaminationRequest.model_validate(base)
    with pytest.raises(ValidationError):  # the history ends in the current state
        ExaminationRequest.model_validate({**base, "state": "accepted"})
    assigned = StateChange(
        at=T0, from_state="accepted", to_state="assigned", actor_role="lab_manager"
    )
    with pytest.raises(ValidationError):  # assigned needs an assignee
        ExaminationRequest.model_validate({**base, "state": "assigned", "history": [assigned]})
    with pytest.raises(ValidationError):
        ExaminationRequest.model_validate({**base, "exhibit_ids": ["E1", "E1"]})
    with pytest.raises(ValidationError):
        ExaminationRequest.model_validate({**base, "exhibit_ids": ["X1"]})


def test_run_attempts_are_numbered_from_the_initial_one() -> None:
    inp = RunInput(item_id="I1", size=1, sha256="0" * 64)
    first = RunAttempt(attempt=1, at=T0, trigger="initial", actor_role="examiner", item_ids=())
    retry = RunAttempt(attempt=2, at=T0, trigger="retry", actor_role="examiner", item_ids=())
    kw: dict[str, object] = {
        "run_id": "P1",
        "intake_batch_id": "0" * 16,
        "inputs": [inp],
        "created_at": T0,
        "actor_role": "examiner",
    }
    ProcessingRun.model_validate({**kw, "attempts": [first, retry]})
    with pytest.raises(ValidationError):
        ProcessingRun.model_validate({**kw, "attempts": [retry]})
