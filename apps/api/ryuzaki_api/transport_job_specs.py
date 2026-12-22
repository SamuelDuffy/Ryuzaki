"""Wire types for approved job specs and the lab throughput summary (LE04 automation, gap 9).
The stored contract is ryuzaki_core.schemas.job_specs.

Source names are the examiner's file names, returned to the examiner like a case name; they are
never written to the audit trail or the logs. Nothing here carries evidence content.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from ryuzaki_core.schemas.job_specs import (
    IDEMPOTENCY_KEY_PATTERN,
    JOB_SOURCES_MAX,
    ApprovalState,
    JobKind,
    JobSource,
    JobSpec,
)
from ryuzaki_core.schemas.lab import LAB_REQUEST_ID_PATTERN, RoleLabel, RunStatus

from .transport_intake import SHA256_PATTERN, IntakeFailureCode, IntakeItemState


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Out(BaseModel):
    model_config = ConfigDict(extra="forbid")


class JobSpecCreate(_In):
    request_id: str = Field(pattern=LAB_REQUEST_ID_PATTERN)
    kind: JobKind = "intake_files"
    sources: list[JobSource] = Field(min_length=1, max_length=JOB_SOURCES_MAX)
    actor_role: RoleLabel = "examiner"


class JobSpecApprove(_In):
    scope_digest: str = Field(
        pattern=SHA256_PATTERN,
        description="The scope digest the approver reviewed. A different digest is refused "
        "(409 scope_digest_mismatch): an approval binds exactly one scoped request.",
    )
    actor_role: RoleLabel = "lab_manager"


class JobSpecCheck(_In):
    observed: list[JobSource] = Field(
        max_length=JOB_SOURCES_MAX,
        description="The sources as the runner finds them now (a missing file is left out).",
    )


class JobSpecExecute(JobSpecCheck):
    idempotency_key: str = Field(
        pattern=IDEMPOTENCY_KEY_PATTERN,
        description="The same key resumes the spec's execution; a different key is refused.",
    )
    actor_role: RoleLabel = "examiner"


JobStatus = Literal["awaiting_approval", "approved", "invalidated"] | RunStatus


class JobItemOut(_Out):
    item_id: str
    source_index: int = Field(ge=0, description="Index of the declared source it receives.")
    state: IntakeItemState
    failure_code: IntakeFailureCode | None = None
    file_id: str | None = Field(default=None, description="The exhibit it was committed as.")
    duplicate_of: str | None = None


class JobOutput(_Out):
    """The execution's committed output, read from its intake batch every time."""

    exhibit_ids: list[str]
    n_committed: int
    n_duplicate: int
    n_failed: int
    n_cancelled: int
    n_pending: int


class JobSpecOut(_Out):
    spec: JobSpec
    approval_state: ApprovalState
    status: JobStatus
    """Before execution, the approval state; then the lab run's status (invalidated wins)."""
    replayed: bool = False
    """execute: True when the idempotency key matched the existing execution (a resume)."""
    items: list[JobItemOut] = []
    output: JobOutput | None = None


class JobSpecListResponse(_Out):
    specs: list[JobSpecOut]


class JobSpecRow(_Out):
    case_id: str
    case_name: str
    blinded: bool
    spec_id: str
    request_id: str
    kind: JobKind
    n_sources: int
    bytes_declared: int
    scope_digest: str
    submitted_at: datetime
    submitted_by_role: RoleLabel
    approval_state: ApprovalState
    approved_at: datetime | None
    approved_by_role: RoleLabel | None
    invalidated_at: datetime | None
    invalidation_reason: str | None
    status: JobStatus
    run_id: str | None
    n_committed: int | None


class JobSpecsResponse(_Out):
    rows: list[JobSpecRow]
    n_by_approval: dict[str, int]


# -- throughput -------------------------------------------------------------------------------


class Provenance(_Out):
    """Where a number comes from, so it can be recomputed from the case files and the trail."""

    source: Literal["audit_trail", "intake_batches", "job_specs", "lead_reviews"]
    events: list[str] = []
    """audit_trail: the event names read (start and end events for a latency)."""
    n_records: int
    """Trail entries, batches, specs or reviews read for this number."""
    n_cases: int
    audit_seq_first: int | None = None
    audit_seq_last: int | None = None


class StageLatency(_Out):
    stage: Literal["upload", "check_and_commit", "end_to_end", "approval_wait"]
    n: int
    """Samples (items, or specs for approval_wait)."""
    status: Literal["ok", "insufficient_samples", "unavailable"]
    """unavailable: no sample; insufficient_samples: fewer than 20, so p95 is null."""
    p50_seconds: float | None
    p95_seconds: float | None
    max_seconds: float | None
    provenance: Provenance


class FailureCount(_Out):
    code: str
    kind: Literal["intake_failure", "spec_invalidation"]
    n_events: int
    n_items: int
    """Distinct items (or specs) that failed with this code at least once."""
    n_cases: int
    provenance: Provenance


class CountRow(_Out):
    group: Literal["job_status", "item_state", "approval_state", "executions"]
    key: str
    n: int
    provenance: Provenance


class ReviewQueueMetric(_Out):
    metric: Literal[
        "open",
        "verified",
        "rejected",
        "unresolved",
        "promoted",
        "invalidations",
        "oldest_open_age",
        "queued_to_first_decision",
    ]
    value: float | None
    unit: Literal["reviews", "events", "seconds"]
    n: int
    """Reviews the value is computed from."""
    status: Literal["ok", "insufficient_samples", "unavailable"]
    p95_seconds: float | None = None
    """queued_to_first_decision only (null below 20 samples)."""
    provenance: Provenance


class ThroughputResponse(_Out):
    as_of: datetime
    n_cases: int
    audit_entries: int
    audit_head_sha256: str | None
    """The last trail entry read: every audit-derived number is as of this entry."""
    stages: list[StageLatency]
    failures: list[FailureCount]
    counts: list[CountRow]
    review_queue: list[ReviewQueueMetric]
