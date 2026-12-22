"""Reviewed number-to-alias links (competitor gap 11, `number-link-v1`).

A number-to-alias link says that one phone number, as a carrier CDR export records it (gap 5,
`cdr-v1`), was used by one chat alias: one account of one message exhibit of the same case.

- A link starts as a **proposal**. A proposal is not an assertion. It names its scope (the
  number, the alias, an optional validity window), the source records it rests on (CDR rows by
  their `RecordLocator` refs, and the alias as written in its exhibit), a rationale (basis code,
  the examiner's stated confidence and a note) and its disposition.
- Only a **confirmed** link is an examiner assertion. Confirming never merges anything: the
  number and the alias stay two source identities, account links (`case.links`) and the
  communications graph are unchanged, and two links that share a number or an alias never chain
  into a third.
- A **rejected** proposal is kept with its history. A **revoked** link keeps both source
  identities, the rationale and every operation; it is no longer shown as an assertion, it is
  left out of exports and of cross-case correlation, and every earlier export that held it is
  listed as invalidated.
- Controls are computed on every read and shown beside a link, never resolved silently:
  another link for the same number to another alias whose window overlaps (`shared_number`) or
  does not (`recycled_number`), an account with the same label in another exhibit that the link
  does not cover (`same_label_other_exhibit`), a number with no E.164 form
  (`number_not_e164`, never matched across cases), and a source that no longer resolves.

Confidence is the examiner's stated level, never a computed probability. Numbers compare by
their `CdrNumberKey` (E.164, or status and digits as written), exactly as the CDR normalizer
compares them.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .artifacts import ArtifactRef
from .cdr import CdrNumberKey
from .evidence import DIGEST_ID_PATTERN, EVIDENCE_FILE_ID_PATTERN, _aware_utc, _Frozen

NUMBER_LINK_VERSION: Literal["number-link-v1"] = "number-link-v1"
NUMBER_LINK_SOURCES_MAX = 50
NUMBER_LINK_NOTE_MAX = 500
NUMBER_LINKS_MAX = 500

NumberLinkStatus = Literal["proposed", "confirmed", "rejected", "revoked"]
NumberLinkBasis = Literal[
    "subscriber_record",
    "contact_card",
    "number_stated_in_chat",
    "call_and_message_timing",
    "examiner_knowledge",
    "other",
]
"""What the proposal rests on: a subscriber record in the case papers, a contact card, the
number stated in the alias's own messages, calls that line up with messages, the examiner's own
knowledge, or something else (explained in the note)."""
NumberLinkConfidence = Literal["limited", "moderate", "strong"]
"""The examiner's stated confidence in the proposal: a level, never a probability."""
NumberLinkOpKind = Literal["propose", "confirm", "reject", "revoke"]
RevokeReason = Literal[
    "entered_in_error", "new_information", "number_recycled", "number_shared", "other"
]
SourceRole = Literal["served", "other_party"]
ControlKind = Literal[
    "shared_number",
    "recycled_number",
    "same_label_other_exhibit",
    "number_not_e164",
    "source_unresolved",
]
ExportState = Literal["current", "invalidated"]


class NumberLinkAlias(_Frozen):
    """One account of one message exhibit, exactly as its parse preview names it."""

    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    account: str = Field(min_length=1, max_length=200)


class NumberLinkScope(_Frozen):
    """When the link is said to hold (UTC instants; None = not limited on that side)."""

    valid_from: datetime | None = None
    valid_to: datetime | None = None

    _utc = field_validator("valid_from", "valid_to")(_aware_utc)

    @model_validator(mode="after")
    def _order(self) -> NumberLinkScope:
        if self.valid_from and self.valid_to and self.valid_to <= self.valid_from:
            raise ValueError("valid_to is after valid_from")
        return self


class NumberLinkSource(_Frozen):
    """One CDR row the number appears in, and on which side."""

    ref: ArtifactRef
    role: SourceRole
    written: str = Field(max_length=120)
    """The cell as written in the export."""


class NumberLinkRationale(_Frozen):
    basis: NumberLinkBasis
    confidence: NumberLinkConfidence
    note: str | None = Field(default=None, max_length=NUMBER_LINK_NOTE_MAX)
    """Kept with the case only; never written to the audit trail or an export."""


class NumberLinkOp(_Frozen):
    """One append-only operation on a link."""

    op: NumberLinkOpKind
    at: datetime
    reason: RevokeReason | None = None
    note: str | None = Field(default=None, max_length=NUMBER_LINK_NOTE_MAX)


class NumberLinkControl(_Frozen):
    kind: ControlKind
    link_id: str | None = None
    """shared / recycled: the other link."""
    alias: NumberLinkAlias | None = None
    """shared / recycled: the other link's alias; same label: the uncovered account."""


class NumberLink(_Frozen):
    link_id: str = Field(pattern=DIGEST_ID_PATTERN)
    status: NumberLinkStatus
    assertion: bool
    """True only for a confirmed link: an examiner assertion."""
    number: CdrNumberKey
    alias: NumberLinkAlias
    scope: NumberLinkScope
    sources: tuple[NumberLinkSource, ...]
    rationale: NumberLinkRationale
    history: tuple[NumberLinkOp, ...]
    controls: tuple[NumberLinkControl, ...] = ()


class NumberLinkExport(_Frozen):
    """An earlier export: which confirmed links it held, and whether it still stands."""

    export_id: str = Field(pattern=DIGEST_ID_PATTERN)
    at: datetime
    export_sha256: str
    link_ids: tuple[str, ...]
    state: ExportState
    invalidated_by: tuple[str, ...] = ()
    """The revoked links that invalidate it."""


class NumberLinksResponse(_Frozen):
    version: Literal["number-link-v1"] = NUMBER_LINK_VERSION
    case_id: str
    links: tuple[NumberLink, ...]
    exports: tuple[NumberLinkExport, ...]
    limits: tuple[str, ...]


class NumberLinkProposeRequest(_Frozen):
    alias: NumberLinkAlias
    sources: list[ArtifactRef] = Field(min_length=1, max_length=NUMBER_LINK_SOURCES_MAX)
    """CDR rows (record refs) the number appears in; all must hold the same number."""
    number: str = Field(min_length=1, max_length=80)
    """The compared form of the number (`CdrNumberKey.compared`) the link is about."""
    scope: NumberLinkScope = NumberLinkScope()
    rationale: NumberLinkRationale


class NumberLinkDecideRequest(_Frozen):
    op: Literal["confirm", "reject", "revoke"]
    reason: RevokeReason | None = None
    note: str | None = Field(default=None, max_length=NUMBER_LINK_NOTE_MAX)


class NumberLinkExportRequest(_Frozen):
    link_ids: list[str] = Field(default_factory=list, max_length=NUMBER_LINKS_MAX)
    """Empty: every confirmed link."""


class ExportedNumberLink(_Frozen):
    link_id: str
    number: CdrNumberKey
    alias: NumberLinkAlias
    scope: NumberLinkScope
    sources: tuple[NumberLinkSource, ...]
    basis: NumberLinkBasis
    confidence: NumberLinkConfidence
    confirmed_at: datetime


class NumberLinkExportResponse(_Frozen):
    version: Literal["number-link-v1"] = NUMBER_LINK_VERSION
    export_id: str
    case_id: str
    at: datetime
    links: tuple[ExportedNumberLink, ...]
    n_not_exported: int
    """Requested links left out: not confirmed (proposed, rejected, revoked) or a source no
    longer resolves."""
    export_sha256: str
    limits: tuple[str, ...]
