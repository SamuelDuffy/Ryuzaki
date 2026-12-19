"""Rules of the lab slice (schemas/lab.py): request transitions, queue order, run status and
retention decisions. Pure functions; the API stores and audits."""

from __future__ import annotations

from datetime import date

from .schemas.lab import (
    PRIORITIES,
    CloseReason,
    ExaminationRequest,
    PolicyRule,
    RequestState,
    RetentionAction,
    RetentionOutcome,
    RetentionPolicy,
    RetentionRuleCode,
    RoleLabel,
    RunStatus,
)

# (from, to) -> the role labels that may take that step.
TRANSITIONS: dict[tuple[RequestState, RequestState], frozenset[RoleLabel]] = {
    ("submitted", "accepted"): frozenset({"lab_manager"}),
    ("submitted", "closed"): frozenset({"lab_manager", "requester"}),
    ("accepted", "assigned"): frozenset({"lab_manager"}),
    ("accepted", "closed"): frozenset({"lab_manager", "requester"}),
    ("assigned", "assigned"): frozenset({"lab_manager"}),  # reassign
    ("assigned", "accepted"): frozenset({"lab_manager"}),  # unassign
    ("assigned", "in_progress"): frozenset({"examiner"}),
    ("in_progress", "returned"): frozenset({"examiner"}),
    ("returned", "in_progress"): frozenset({"lab_manager", "requester"}),  # sent back
    ("returned", "closed"): frozenset({"lab_manager", "requester"}),
}

# States in which a processing run can be started or retried.
RUN_STATES: frozenset[RequestState] = frozenset({"in_progress"})
# States still in the lab's hands (shown in the queue by default, can be overdue).
OPEN_STATES: frozenset[RequestState] = frozenset(
    {"submitted", "accepted", "assigned", "in_progress"}
)


def check_transition(
    current: RequestState,
    to: RequestState,
    role: RoleLabel,
    reason: CloseReason | None,
    assignee: str | None,
) -> str | None:
    """None when the step is allowed, else a fixed error code."""
    roles = TRANSITIONS.get((current, to))
    if roles is None:
        return "transition_not_allowed"
    if role not in roles:
        return "role_not_allowed"
    if to == "closed":
        if reason is None:
            return "reason_required"
        if (reason == "completed") != (current == "returned"):
            return "reason_not_allowed"
    elif reason is not None:
        return "reason_not_allowed"
    if (to == "assigned") != (assignee is not None):
        return "assignee_required" if to == "assigned" else "assignee_not_allowed"
    return None


def is_overdue(req: ExaminationRequest, today: date) -> bool:
    return req.state in OPEN_STATES and req.due_date is not None and req.due_date < today


def queue_key(req: ExaminationRequest, today: date) -> tuple[int, int, int, date, str, str]:
    """Queue order: open before returned before closed; overdue first; then priority, due date
    (none last) and submission time."""
    group = 0 if req.state in OPEN_STATES else (1 if req.state == "returned" else 2)
    return (
        group,
        0 if is_overdue(req, today) else 1,
        PRIORITIES.index(req.priority),
        req.due_date or date.max,
        req.submitted_at.isoformat(),
        f"{req.case_id}/{req.request_id}",
    )


_RUN_STATUS: dict[str, RunStatus] = {
    "open": "awaiting_input",
    "processing": "running",
    "complete": "succeeded",
    "complete_with_errors": "completed_with_errors",
    "cancelled": "cancelled",
    "abandoned": "abandoned",
}


def run_status(batch_state: str) -> RunStatus:
    """A run's status from its intake batch's state (RP02)."""
    return _RUN_STATUS[batch_state]


def decide_retention(
    policy: RetentionPolicy | None, action: RetentionAction, today: date, acknowledged: bool
) -> tuple[RetentionOutcome, RetentionRuleCode]:
    """Whether an export or a share may go ahead under the case's declared policy.

    No policy: allowed (nothing was declared). A retention period that has ended refuses both:
    material past its period is due for disposal, not release. Otherwise the declared rule for
    the action: allow, warn (goes ahead only once acknowledged) or refuse."""
    if policy is None:
        return "allowed", "no_policy"
    if policy.retain_until is not None and today > policy.retain_until:
        return "refused", "retention_period_ended"
    rule: PolicyRule = policy.export_rule if action == "export" else policy.share_rule
    if rule == "refuse":
        return "refused", "policy_refuses"
    if rule == "warn":
        return ("acknowledged" if acknowledged else "ack_required"), "policy_warns"
    return "allowed", "policy_allows"
