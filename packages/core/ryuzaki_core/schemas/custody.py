"""Custody of evidence items (roadmap LE01): an append-only, hash-chained custody log per case.

A custody item is a thing the lab holds (a device, storage media, a document, anything else),
registered with a short description and linked to the case's exhibits (labels E1, E2, ...) and
examination requests (R1, R2, ...). Nothing about an item is ever edited in place: every fact is
a `CustodyEvent` appended to the case's log, and an item's current holder, location, condition
and links are read by folding its events (`ryuzaki_core.custody`).

Event kinds:
- `registered`: the item comes into the lab's custody (from whom, to whom, where, condition).
- `transferred`: custody passes from one party to another (from, to, time, reason, condition,
  location). A transfer stays "awaiting receipt" until a `received` event acknowledges it.
- `received`: the receiving party acknowledges a transfer (its condition on receipt).
- `relinked`: the item's linked exhibits and requests change.
- `corrected`: replaces the recorded fields of an earlier registered, transferred or received
  event (`supersedes`). The superseded event stays in the log; history is never rewritten.

Each event carries the SHA-256 of the previous event in the case's log (`prev_sha256`) and its
own (`event_sha256`), so an edited, removed or reordered event breaks the chain.

Parties, locations and the description are the examiner's entries: returned to the examiner,
written to the audit trail as SHA-256 only. Role labels are recorded, not authenticated.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from .evidence import EVIDENCE_CASE_ID_PATTERN, EVIDENCE_FILE_ID_PATTERN, SHA256_PATTERN, _Frozen
from .lab import LAB_REQUEST_ID_PATTERN, REQUEST_EXHIBITS_MAX, RoleLabel

CUSTODY_EVENT_SCHEMA_VERSION: Literal["custody-event-v1"] = "custody-event-v1"

CUSTODY_ITEM_ID_PATTERN = r"^C[1-9][0-9]{0,3}$"
CUSTODY_EVENT_ID_PATTERN = r"^K[1-9][0-9]{0,4}$"
PARTY_MAX_CHARS = 120
LOCATION_MAX_CHARS = 120
DESCRIPTION_MAX_CHARS = 200
CUSTODY_EVENTS_MAX = 20000

CustodyEventKind = Literal["registered", "transferred", "received", "relinked", "corrected"]
CustodyItemKind = Literal["device", "storage_media", "document", "other"]
CustodyReason = Literal["intake", "examination", "storage", "return", "court", "other"]
ItemCondition = Literal["sealed_intact", "seal_broken", "unsealed", "damaged", "not_recorded"]
CorrectionReason = Literal["entry_error", "late_information", "other"]
CustodyStatus = Literal["in_custody", "awaiting_receipt", "returned"]

# The kinds a correction may supersede, and the correction's fields that replace theirs
# (`corrected_at` replaces the superseded event's `at`).
CORRECTABLE: dict[str, frozenset[str]] = {
    "registered": frozenset(
        {"corrected_at", "description", "item_kind", "from_party", "to_party", "location"}
        | {"condition"}
    ),
    "transferred": frozenset(
        {"corrected_at", "from_party", "to_party", "location", "reason", "condition"}
    ),
    "received": frozenset({"corrected_at", "condition"}),
}

_PARTY = Field(default=None, min_length=1, max_length=PARTY_MAX_CHARS)


class CustodyEvent(_Frozen):
    schema_version: Literal["custody-event-v1"] = CUSTODY_EVENT_SCHEMA_VERSION
    seq: int = Field(ge=1, description="Position in the case's custody log (1 = first).")
    event_id: str = Field(pattern=CUSTODY_EVENT_ID_PATTERN)
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    item_id: str = Field(pattern=CUSTODY_ITEM_ID_PATTERN)
    kind: CustodyEventKind
    at: datetime = Field(description="When it happened, as declared (UTC).")
    recorded_at: datetime = Field(description="When it was entered here (UTC).")
    actor_role: RoleLabel
    description: str | None = Field(default=None, min_length=1, max_length=DESCRIPTION_MAX_CHARS)
    item_kind: CustodyItemKind | None = None
    exhibit_ids: tuple[str, ...] | None = Field(default=None, max_length=REQUEST_EXHIBITS_MAX)
    request_ids: tuple[str, ...] | None = Field(default=None, max_length=REQUEST_EXHIBITS_MAX)
    from_party: str | None = _PARTY
    to_party: str | None = _PARTY
    location: str | None = Field(default=None, min_length=1, max_length=LOCATION_MAX_CHARS)
    reason: CustodyReason | None = None
    condition: ItemCondition | None = None
    acknowledges: str | None = Field(default=None, pattern=CUSTODY_EVENT_ID_PATTERN)
    supersedes: str | None = Field(default=None, pattern=CUSTODY_EVENT_ID_PATTERN)
    correction_reason: CorrectionReason | None = None
    corrected_at: datetime | None = Field(
        default=None, description="A correction of when the superseded event happened."
    )
    prev_sha256: str = Field(pattern=SHA256_PATTERN)
    event_sha256: str = Field(pattern=SHA256_PATTERN)

    @model_validator(mode="after")
    def _shape(self) -> CustodyEvent:
        k = self.kind
        need: dict[str, tuple[str, ...]] = {
            "registered": ("description", "item_kind", "to_party", "location", "condition"),
            "transferred": ("from_party", "to_party", "location", "reason", "condition"),
            "received": ("acknowledges", "condition"),
            "relinked": ("exhibit_ids", "request_ids"),
            "corrected": ("supersedes", "correction_reason"),
        }
        missing = [f for f in need[k] if getattr(self, f) is None]
        if missing:
            raise ValueError(f"a {k} event needs {', '.join(missing)}")
        if k != "received" and self.acknowledges is not None:
            raise ValueError("only a receipt acknowledges a transfer")
        if k != "corrected" and (self.supersedes or self.correction_reason or self.corrected_at):
            raise ValueError("only a correction supersedes an event")
        for x in self.exhibit_ids or ():
            if not re.fullmatch(EVIDENCE_FILE_ID_PATTERN, x):
                raise ValueError("exhibit_ids are exhibit labels (E1, E2, ...)")
        for x in self.request_ids or ():
            if not re.fullmatch(LAB_REQUEST_ID_PATTERN, x):
                raise ValueError("request_ids are request ids (R1, R2, ...)")
        return self


class CustodyItemState(_Frozen):
    """An item as its events say it is now (corrections applied)."""

    item_id: str = Field(pattern=CUSTODY_ITEM_ID_PATTERN)
    description: str
    item_kind: CustodyItemKind
    exhibit_ids: tuple[str, ...]
    request_ids: tuple[str, ...]
    holder: str = Field(description="The party that last took custody.")
    location: str
    condition: ItemCondition
    status: CustodyStatus
    pending_transfer_id: str | None = Field(
        default=None, description="The transfer awaiting a receipt, if any."
    )
    registered_at: datetime
    last_event_at: datetime
    n_events: int = Field(ge=1)
    n_corrections: int = Field(ge=0)
