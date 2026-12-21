"""Wire types for LE01 custody, LE03 holds, purge and restore, and the LE04 jobs view. The stored
contracts are in ryuzaki_core.schemas.custody and ryuzaki_core.schemas.lifecycle.

Descriptions, parties, locations and hold references are the examiner's entries about the lab's
handling of an item: returned to the examiner like a case name, never written to the audit trail
or the logs (only their SHA-256). Nothing here carries evidence content.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field
from ryuzaki_core.schemas.custody import (
    CUSTODY_EVENT_ID_PATTERN,
    DESCRIPTION_MAX_CHARS,
    LOCATION_MAX_CHARS,
    PARTY_MAX_CHARS,
    CorrectionReason,
    CustodyEvent,
    CustodyItemKind,
    CustodyItemState,
    CustodyReason,
    ItemCondition,
)
from ryuzaki_core.schemas.lab import (
    LAB_REQUEST_ID_PATTERN,
    REFERENCE_MAX_CHARS,
    REQUEST_EXHIBITS_MAX,
    RoleLabel,
    RunStatus,
)
from ryuzaki_core.schemas.lifecycle import (
    HoldBasis,
    HoldReleaseReason,
    LegalHold,
    LifecycleEvent,
    PurgeReason,
)

from .transport import CASE_FILE_ID_PATTERN

ExhibitLabel = Annotated[str, Field(pattern=CASE_FILE_ID_PATTERN)]
RequestId = Annotated[str, Field(pattern=LAB_REQUEST_ID_PATTERN)]
Party = Annotated[str, Field(min_length=1, max_length=PARTY_MAX_CHARS)]
Location = Annotated[str, Field(min_length=1, max_length=LOCATION_MAX_CHARS)]
CustodyRole = Literal["custodian", "examiner", "lab_manager"]
LifecycleRole = Literal["lab_manager", "custodian"]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Out(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Append(_In):
    base_seq: int = Field(
        ge=0, description="How many events the log had when you read it (else 409)."
    )
    actor_role: CustodyRole
    at: datetime | None = Field(
        default=None, description="When it happened (UTC); now when omitted. Never in the future."
    )


# -- LE01 custody -------------------------------------------------------------------------------


class CustodyRegister(_Append):
    description: str = Field(min_length=1, max_length=DESCRIPTION_MAX_CHARS)
    item_kind: CustodyItemKind
    exhibit_ids: list[ExhibitLabel] = Field(default_factory=list, max_length=REQUEST_EXHIBITS_MAX)
    request_ids: list[RequestId] = Field(default_factory=list, max_length=REQUEST_EXHIBITS_MAX)
    from_party: Party | None = Field(default=None, description="Who handed it to the lab.")
    to_party: Party
    location: Location
    condition: ItemCondition


class CustodyTransfer(_Append):
    from_party: Party
    to_party: Party
    location: Location
    reason: CustodyReason
    condition: ItemCondition


class CustodyReceipt(_Append):
    acknowledges: str = Field(pattern=CUSTODY_EVENT_ID_PATTERN)
    condition: ItemCondition


class CustodyRelink(_Append):
    exhibit_ids: list[ExhibitLabel] = Field(max_length=REQUEST_EXHIBITS_MAX)
    request_ids: list[RequestId] = Field(max_length=REQUEST_EXHIBITS_MAX)


class CustodyCorrection(_Append):
    """Replace recorded fields of an earlier registration, transfer or receipt. The event it
    supersedes stays in the log."""

    supersedes: str = Field(pattern=CUSTODY_EVENT_ID_PATTERN)
    correction_reason: CorrectionReason
    corrected_at: datetime | None = None
    description: str | None = Field(default=None, min_length=1, max_length=DESCRIPTION_MAX_CHARS)
    item_kind: CustodyItemKind | None = None
    from_party: Party | None = None
    to_party: Party | None = None
    location: Location | None = None
    reason: CustodyReason | None = None
    condition: ItemCondition | None = None


class CustodyItemOut(_Out):
    state: CustodyItemState
    events: list[CustodyEvent]
    """The item's events as recorded, oldest first (corrections included, nothing rewritten)."""
    superseded: list[str]
    """Ids of this item's events that a later correction supersedes."""
    missing_exhibits: list[str]
    missing_requests: list[str]


class CustodyLogOut(_Out):
    case_id: str
    base_seq: int
    """Events in the case's custody log: send it back with the next change."""
    items: list[CustodyItemOut]
    chain_intact: bool
    chain_problems: list[str]
    n_awaiting_receipt: int


class CustodyQueueRow(_Out):
    case_id: str
    case_name: str
    blinded: bool
    """The case is in an ER07 review session: the description, holder and location are
    withheld and its custody routes answer 409 until the session ends."""
    item_id: str
    item_kind: str
    status: str
    description: str | None
    holder: str | None
    location: str | None
    condition: str
    n_exhibits: int
    n_requests: int
    pending_transfer_id: str | None
    last_event_at: datetime
    n_events: int
    n_corrections: int


class CustodyQueueResponse(_Out):
    rows: list[CustodyQueueRow]
    n_items: int
    n_awaiting_receipt: int
    n_returned: int
    n_chain_broken: int
    """Cases whose custody log fails its hash chain."""


# -- LE03 holds, purge and restore -------------------------------------------------------------


class HoldPlace(_In):
    base_seq: int = Field(ge=0, description="Events in the lifecycle log when read (else 409).")
    actor_role: LifecycleRole
    basis: HoldBasis
    reference: str = Field(min_length=1, max_length=REFERENCE_MAX_CHARS)


class HoldRelease(_In):
    base_seq: int = Field(ge=0)
    actor_role: LifecycleRole
    release_reason: HoldReleaseReason


class LifecycleOut(_Out):
    case_id: str
    base_seq: int
    holds: list[LegalHold]
    n_active: int
    events: list[LifecycleEvent]
    chain_intact: bool
    case_delete_after: datetime
    expired: bool
    due_for_purge: bool
    """Expired and kept only because the case has a lifecycle record: waits for a purge."""


class PurgeArea(_Out):
    area: Literal[
        "originals", "derivatives", "indexes", "intake_staging", "lab_records", "case_records"
    ]
    n_files: int
    n_bytes: int


class PurgeScopeOut(_Out):
    case_id: str
    scope_sha256: str
    """Send it back with the purge: a case that changed since is not purged."""
    n_files: int
    n_bytes: int
    areas: list[PurgeArea]
    n_exhibits: int
    blocked_by: list[str]
    """Active hold ids: while any is listed the purge is refused."""
    n_open_intake: int
    """Open intake batches: the purge is refused until they finish or are cancelled."""
    expired: bool


class PurgeRequest(_In):
    scope_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    confirm_name: str = Field(
        min_length=1, max_length=200, description="The case name, typed again."
    )
    purge_reason: PurgeReason
    actor_role: LifecycleRole


class PurgedCaseAction(_In):
    confirm_name: str = Field(min_length=1, max_length=200)
    actor_role: LifecycleRole


class PurgedCaseOut(_Out):
    case_id: str
    case_name: str
    purged_at: datetime
    purge_reason: PurgeReason
    actor_role: RoleLabel
    n_files: int
    n_bytes: int
    scope_sha256: str


class HoldsQueueRow(_Out):
    case_id: str
    case_name: str
    blinded: bool
    n_active_holds: int
    n_holds: int
    active_hold_ids: list[str]
    oldest_active_since: datetime | None
    case_delete_after: datetime
    expired: bool
    due_for_purge: bool


class HoldsQueueResponse(_Out):
    rows: list[HoldsQueueRow]
    purged: list[PurgedCaseOut]
    n_held_cases: int
    n_due_for_purge: int


class RestoreOut(_Out):
    case_id: str
    restored: bool
    n_files: int


# -- LE04 jobs ----------------------------------------------------------------------------------


class JobRow(_Out):
    job_id: str
    """The intake batch id: a lab run is the batch it processes, listed once."""
    kind: Literal["intake_batch", "lab_run"]
    case_id: str
    case_name: str
    blinded: bool
    request_id: str | None
    run_id: str | None
    status: RunStatus
    batch_state: str
    n_items: int
    n_committed: int
    n_failed: int
    n_duplicate: int
    n_cancelled: int
    n_in_progress: int
    n_bytes_declared: int = 0
    """FF05: the declared size of every item, summed."""
    n_bytes_received: int = 0
    """FF05: bytes held durably so far (a partial upload counts what has arrived)."""
    attempts: int
    """1 + retries: a lab run's recorded attempts; an intake batch's item retries (counted from
    this release on)."""
    created_at: datetime
    updated_at: datetime
    finished_at: datetime | None
    elapsed_seconds: float | None
    """Created to finished; None while it runs."""


class JobsResponse(_Out):
    as_of: date
    rows: list[JobRow]
    n_total: int
    n_by_status: dict[str, int]
    offset: int
    limit: int
