"""Wire types for the lab slice: examination requests, processing runs, the lab queue and the
case retention policy. The stored contracts are in ryuzaki_core.schemas.lab.

`requester`, `question` and `assignee` are the examiner's entries about the request, returned to
the examiner like a case name; they are never written to the audit trail or the logs (only their
SHA-256). Nothing here carries evidence content.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field
from ryuzaki_core.schemas.lab import (
    ASSIGNEE_MAX_CHARS,
    QUESTION_MAX_CHARS,
    REFERENCE_MAX_CHARS,
    REQUEST_EXHIBITS_MAX,
    REQUESTER_MAX_CHARS,
    CloseReason,
    ExaminationRequest,
    PolicyRule,
    ProcessingRun,
    RequestPriority,
    RequestState,
    RetentionBasis,
    RetentionOutcome,
    RetentionPolicy,
    RetentionRuleCode,
    RoleLabel,
    RunStatus,
)

from .transport import CASE_FILE_ID_PATTERN
from .transport_intake import IntakeFailureCode, IntakeItemState

ExhibitLabel = Annotated[str, Field(pattern=CASE_FILE_ID_PATTERN)]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LabRequestCreate(_In):
    requester: str = Field(min_length=1, max_length=REQUESTER_MAX_CHARS)
    question: str = Field(min_length=1, max_length=QUESTION_MAX_CHARS)
    exhibit_ids: list[ExhibitLabel] = Field(default_factory=list, max_length=REQUEST_EXHIBITS_MAX)
    priority: RequestPriority = "normal"
    due_date: date | None = None
    actor_role: Literal["requester", "lab_manager"] = Field(
        default="requester", description="Who registers it (a declared label, audited)."
    )


class LabRequestUpdate(_In):
    """Change the priority, due date or linked exhibits. Omitted fields stay as they are."""

    base_revision: int = Field(ge=1, description="The revision edited (else 409).")
    actor_role: RoleLabel
    priority: RequestPriority | None = None
    due_date: date | None = None
    exhibit_ids: list[ExhibitLabel] | None = Field(default=None, max_length=REQUEST_EXHIBITS_MAX)


class LabTransitionRequest(_In):
    base_revision: int = Field(ge=1, description="The revision acted on (else 409).")
    to_state: RequestState
    actor_role: RoleLabel
    reason: CloseReason | None = Field(default=None, description="Required to close.")
    assignee: str | None = Field(
        default=None,
        min_length=1,
        max_length=ASSIGNEE_MAX_CHARS,
        description="Required to assign (or reassign); not sent otherwise.",
    )


class LabRunCreate(_In):
    intake_batch_id: str = Field(
        pattern=r"^[0-9a-f]{16}$",
        description="An RP02 intake batch of this case, every item declared with its SHA-256.",
    )
    actor_role: RoleLabel = "examiner"


class LabRunAction(_In):
    actor_role: RoleLabel = "examiner"


class RetentionDeclare(_In):
    base_revision: int | None = Field(
        default=None, description="None for the first declaration, else the current revision."
    )
    basis: RetentionBasis
    reference: str = Field(min_length=1, max_length=REFERENCE_MAX_CHARS)
    retain_until: date | None = None
    export_rule: PolicyRule
    share_rule: PolicyRule
    declared_by_role: Literal["lab_manager", "custodian"]


# -- output -------------------------------------------------------------------------------


class RunItemOut(BaseModel):
    item_id: str
    state: IntakeItemState
    failure_code: IntakeFailureCode | None = None
    file_id: str | None = Field(default=None, description="The exhibit label, once committed.")
    n_bytes: int | None = None
    failures: list[str] = Field(
        default_factory=list,
        description="Every failure code this item has had, oldest first (from the audit trail).",
    )


class RunThroughput(BaseModel):
    """Counts read from the intake batch now. `elapsed_seconds` is set only once the run has
    finished (from its start to the batch's last change); None while it runs."""

    n_inputs: int
    n_committed: int
    n_failed: int
    n_duplicate: int
    n_cancelled: int
    n_in_progress: int
    bytes_declared: int
    bytes_committed: int
    n_attempts: int
    elapsed_seconds: float | None = None


class ProcessingRunOut(BaseModel):
    run: ProcessingRun
    status: RunStatus
    batch_state: str
    last_change_at: datetime
    items: list[RunItemOut]
    throughput: RunThroughput


class RetentionOut(BaseModel):
    case_id: str
    current: RetentionPolicy | None = None
    revisions: list[RetentionPolicy] = Field(
        default_factory=list, description="Every declaration, oldest first."
    )
    export_outcome: RetentionOutcome
    export_rule_code: RetentionRuleCode
    share_outcome: RetentionOutcome
    share_rule_code: RetentionRuleCode
    case_delete_after: datetime
    deletion_before_retention_end: bool = Field(
        description="The case is set to be deleted before the declared retention period ends."
    )


class LabTrailEntry(BaseModel):
    """A request's audit trail entry: codes, roles and ids only."""

    seq: int
    time: datetime
    event: str
    entry_sha256: str
    actor_role: str | None = None
    from_state: str | None = None
    to_state: str | None = None
    reason_code: str | None = None
    lab_run_id: str | None = None
    attempt: int | None = None
    changed: list[str] | None = None


class LabRequestOut(BaseModel):
    request: ExaminationRequest
    case_name: str
    overdue: bool
    days_until_due: int | None = Field(
        default=None, description="Calendar days from today to the due date (negative = past)."
    )
    missing_exhibits: list[str] = Field(
        default_factory=list, description="Linked exhibit labels the case no longer holds."
    )
    runs: list[ProcessingRunOut]
    retention: RetentionOut
    trail: list[LabTrailEntry]


class LabRequestListResponse(BaseModel):
    requests: list[LabRequestOut]


class LabQueueRow(BaseModel):
    position: int = Field(description="1 = first in the queue.")
    case_id: str
    case_name: str
    request_id: str
    state: RequestState
    priority: RequestPriority
    due_date: date | None = None
    overdue: bool
    days_until_due: int | None = None
    requester: str | None = Field(default=None, description="None while the case is blinded.")
    question: str | None = Field(default=None, description="None while the case is blinded.")
    assignee: str | None = None
    n_exhibits: int
    n_runs: int
    last_run_status: RunStatus | None = None
    submitted_at: datetime
    updated_at: datetime
    blinded: bool = Field(
        default=False,
        description="The case is in an ER07 review session: request text is withheld here.",
    )


class LabThroughput(BaseModel):
    """Counts over every run listed, read from their intake batches now."""

    n_runs: int
    runs_by_status: dict[str, int]
    n_items_committed: int
    n_items_failed: int
    bytes_committed: int
    n_retries: int


class LabQueueResponse(BaseModel):
    as_of: date
    rows: list[LabQueueRow]
    n_by_state: dict[str, int]
    n_overdue: int
    n_unassigned: int = Field(description="Submitted or accepted requests with no assignee.")
    throughput: LabThroughput
