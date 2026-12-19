"""Lab operations (roadmap lab-and-examination, first slice): examination requests, processing
runs and per-case retention policy.

- `ExaminationRequest` is a request for examination, modelled apart from the evidence it names:
  who asked (`requester`), what was asked (`question`), which exhibits it concerns
  (`exhibit_ids`, labels of the case's exhibits), its `priority`, `due_date`, `state`,
  `assignee` and its state history. The evidence itself stays in the case.
- `ProcessingRun` is one processing run for a request. Its explicit inputs are the items of one
  RP02 intake batch, declared (size and SHA-256) before any byte is received; its status, item
  outcomes and throughput counts are read from that batch, never kept twice. `attempts` is the
  retry history: the first attempt and every examiner retry, with the items it covered.
- `RetentionPolicy` is a case's declared retention policy: the basis and its reference, how long
  the material is retained, and what export and sharing may do (allow, warn or refuse). Each
  declaration is a new revision; earlier revisions are kept.

Role labels (`RoleLabel`) are declared labels recorded in the audit trail, not authorization:
this is a single-examiner tool (multi-tenant access control is out of scope, CLAUDE.md).

The contracts are kind-agnostic: an exhibit label names any exhibit (message, record, image,
document, media, or a physical item registered as an unsupported exhibit).
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Literal

from pydantic import Field, model_validator

from .evidence import EVIDENCE_CASE_ID_PATTERN, EVIDENCE_FILE_ID_PATTERN, SHA256_PATTERN, _Frozen

LAB_REQUEST_SCHEMA_VERSION: Literal["lab-request-v1"] = "lab-request-v1"
RETENTION_POLICY_SCHEMA_VERSION: Literal["retention-policy-v1"] = "retention-policy-v1"

LAB_REQUEST_ID_PATTERN = r"^R[1-9][0-9]{0,3}$"
PROCESSING_RUN_ID_PATTERN = r"^P[1-9][0-9]{0,3}$"
INTAKE_BATCH_ID_PATTERN = r"^[0-9a-f]{16}$"
INTAKE_ITEM_ID_PATTERN = r"^I[1-9][0-9]{0,2}$"

REQUESTER_MAX_CHARS = 120
QUESTION_MAX_CHARS = 2000
ASSIGNEE_MAX_CHARS = 120
REFERENCE_MAX_CHARS = 200
REQUEST_EXHIBITS_MAX = 100
RUNS_PER_REQUEST_MAX = 50

RequestState = Literal["submitted", "accepted", "assigned", "in_progress", "returned", "closed"]
REQUEST_STATES: tuple[RequestState, ...] = (
    "submitted",
    "accepted",
    "assigned",
    "in_progress",
    "returned",
    "closed",
)
RequestPriority = Literal["urgent", "high", "normal", "low"]
PRIORITIES: tuple[RequestPriority, ...] = ("urgent", "high", "normal", "low")
RoleLabel = Literal["requester", "lab_manager", "examiner", "custodian"]
CloseReason = Literal["completed", "declined", "withdrawn", "duplicate_request"]

RunStatus = Literal[
    "awaiting_input", "running", "succeeded", "completed_with_errors", "cancelled", "abandoned"
]
RunTrigger = Literal["initial", "retry"]

PolicyRule = Literal["allow", "warn", "refuse"]
RetentionBasis = Literal["statutory", "court_order", "agency_policy", "consent", "other"]
RetentionAction = Literal["export", "share"]
RetentionOutcome = Literal["allowed", "ack_required", "acknowledged", "refused"]
RetentionRuleCode = Literal[
    "no_policy", "policy_allows", "policy_warns", "policy_refuses", "retention_period_ended"
]

_ASSIGNED_STATES = frozenset({"assigned", "in_progress", "returned"})


class StateChange(_Frozen):
    """One step of a request's state history (also in the audit trail)."""

    at: datetime
    from_state: RequestState | None = Field(description="None for the submission itself.")
    to_state: RequestState
    actor_role: RoleLabel
    reason: CloseReason | None = Field(default=None, description="Closing only.")


class RunInput(_Frozen):
    """One declared input of a run: an intake item, its declared size and SHA-256."""

    item_id: str = Field(pattern=INTAKE_ITEM_ID_PATTERN)
    size: int = Field(ge=0)
    sha256: str = Field(pattern=SHA256_PATTERN)


class RunAttempt(_Frozen):
    attempt: int = Field(ge=1)
    at: datetime
    trigger: RunTrigger
    actor_role: RoleLabel
    item_ids: tuple[str, ...] = Field(description="The intake items this attempt processed.")


class ProcessingRun(_Frozen):
    run_id: str = Field(pattern=PROCESSING_RUN_ID_PATTERN)
    kind: Literal["intake"] = "intake"
    intake_batch_id: str = Field(pattern=INTAKE_BATCH_ID_PATTERN)
    inputs: tuple[RunInput, ...] = Field(min_length=1)
    created_at: datetime
    actor_role: RoleLabel
    attempts: tuple[RunAttempt, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _attempts_numbered(self) -> ProcessingRun:
        if [a.attempt for a in self.attempts] != list(range(1, len(self.attempts) + 1)):
            raise ValueError("attempts are numbered 1, 2, ... in order")
        if self.attempts[0].trigger != "initial":
            raise ValueError("the first attempt is the initial one")
        return self


class ExaminationRequest(_Frozen):
    schema_version: Literal["lab-request-v1"] = LAB_REQUEST_SCHEMA_VERSION
    request_id: str = Field(pattern=LAB_REQUEST_ID_PATTERN)
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    requester: str = Field(min_length=1, max_length=REQUESTER_MAX_CHARS)
    question: str = Field(min_length=1, max_length=QUESTION_MAX_CHARS)
    exhibit_ids: tuple[str, ...] = Field(default=(), max_length=REQUEST_EXHIBITS_MAX)
    priority: RequestPriority
    due_date: date | None = None
    state: RequestState
    assignee: str | None = Field(default=None, min_length=1, max_length=ASSIGNEE_MAX_CHARS)
    revision: int = Field(ge=1)
    submitted_at: datetime
    updated_at: datetime
    history: tuple[StateChange, ...] = Field(min_length=1)
    runs: tuple[ProcessingRun, ...] = Field(default=(), max_length=RUNS_PER_REQUEST_MAX)

    @model_validator(mode="after")
    def _consistent(self) -> ExaminationRequest:
        if any(not re.fullmatch(EVIDENCE_FILE_ID_PATTERN, x) for x in self.exhibit_ids):
            raise ValueError("exhibit_ids are exhibit labels (E1, E2, ...)")
        if len(set(self.exhibit_ids)) != len(self.exhibit_ids):
            raise ValueError("an exhibit is linked once")
        if self.state in _ASSIGNED_STATES and self.assignee is None:
            raise ValueError(f"a request that is {self.state} has an assignee")
        if self.history[-1].to_state != self.state:
            raise ValueError("the last state change is the current state")
        return self


class RetentionPolicy(_Frozen):
    schema_version: Literal["retention-policy-v1"] = RETENTION_POLICY_SCHEMA_VERSION
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    revision: int = Field(ge=1)
    basis: RetentionBasis
    reference: str = Field(
        min_length=1,
        max_length=REFERENCE_MAX_CHARS,
        description="The authority the policy rests on (a policy section, an order number).",
    )
    retain_until: date | None = Field(
        default=None, description="Last day of the retention period; None = not declared."
    )
    export_rule: PolicyRule
    share_rule: PolicyRule
    declared_by_role: RoleLabel
    declared_at: datetime
