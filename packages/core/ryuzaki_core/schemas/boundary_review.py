"""Examiner boundary review of one ordered sequence (roadmap Phase 06, EXPERIMENTAL).

The examiner reads one account's messages of one exhibit in their verified order and marks a
possible author boundary between two adjacent messages, with a reason (`BoundaryMark`). That
is an examiner observation (`observation_class="examiner_assertion"`): nothing here is
predicted, scored or detected, and no mark is a multi-author conclusion.

Grouping is kept separate from segmentation. Segments are only what the saved marks cut the
sequence into; a `StyleGroup` ("segment 3 resembles segment 1") is a second, independently
saved examiner record that names its member segments by their first message. Saving marks never
edits a group and saving a group never adds or moves a mark: a group whose member no longer
starts a segment is reported `segment_missing`, never re-mapped.

Coverage floor: a segment below `SEGMENT_MIN_TOKENS` tokens or `SEGMENT_MIN_UNITS` messages is
"Insufficient text" and cannot be grouped. These are the roadmap's provisional minimum
(docs/roadmap/06-multiple-authors.md, Method 2); no existing constant covers a segment, so they
are declared here and in docs/notes/P06-boundary-review.md.

Reasons and notes are examiner text: kept in case storage, never in logs or the audit trail
(ids, counts and hashes only).
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from .evidence import DIGEST_ID_PATTERN, EVIDENCE_CASE_ID_PATTERN, MessageRef, _Frozen

BOUNDARY_REVIEW_VERSION: Literal["boundary-review-v1"] = "boundary-review-v1"

SEGMENT_MIN_TOKENS = 256
"""Tokens (core `windows.tokenizer`) a segment needs before it is read as sufficient."""
SEGMENT_MIN_UNITS = 3
"""Messages a segment needs before it is read as sufficient."""
SEQUENCE_UNITS_MAX = 5000
"""Preflight cap: a longer sequence is reported `input_cap`, never truncated silently."""
MARKS_MAX = 200
GROUPS_MAX = 26
GROUP_MEMBERS_MAX = 50
NOTE_MAX = 500
LONG_GAP_DAYS = 90
"""A gap between adjacent messages above this is shown as a coverage break (the style-change
scan's gap rule), separate from any boundary the examiner marks."""

BoundaryBasis = Literal[
    "punctuation", "casing", "vocabulary", "spelling", "formatting", "length", "register", "other"
]
"""What the examiner saw change across the boundary (their observation, never computed)."""

SegmentStatus = Literal["sufficient", "insufficient_text"]
MarkStatus = Literal["ok", "stale"]
"""`stale`: the two messages are no longer adjacent units of the current sequence (the source
was revised, a message became ineligible or the order changed). Kept, shown, never moved."""
MemberStatus = Literal["ok", "segment_missing"]
SequenceState = Literal["ready", "insufficient_text", "missing_order", "input_cap", "empty"]
"""`insufficient_text`: the sequence cannot hold two segments that meet the floor.
`missing_order`: the account has messages but none with a usable time to order them by.
`input_cap`: more than `SEQUENCE_UNITS_MAX` units. `empty`: no message of the account."""
SequenceExclusion = Literal[
    "undated", "assumed_time", "system", "bot", "quote", "forward", "empty", "media"
]


def _same_source(a: MessageRef, b: MessageRef) -> bool:
    return (a.case_id, a.file_id, a.file_sha256, a.parse_revision) == (
        b.case_id,
        b.file_id,
        b.file_sha256,
        b.parse_revision,
    )


class BoundaryMark(_Frozen):
    """A possible author boundary the examiner marked between two adjacent messages."""

    mark_id: str = Field(pattern=DIGEST_ID_PATTERN)
    before: MessageRef
    """The last message of the earlier segment."""
    after: MessageRef
    """The first message of the later segment."""
    basis: BoundaryBasis
    reason: str = Field(min_length=1, max_length=NOTE_MAX)

    @model_validator(mode="after")
    def _check(self) -> BoundaryMark:
        if not _same_source(self.before, self.after):
            raise ValueError("both sides of a boundary must be messages of one source revision")
        if self.before.row_index == self.after.row_index:
            raise ValueError("a boundary lies between two different messages")
        return self


class StyleGroup(_Frozen):
    """Segments the examiner reads as resembling each other ("Style A"). Members are the first
    message of each segment; a group never makes or moves a boundary."""

    group_id: str = Field(pattern=DIGEST_ID_PATTERN)
    label: str = Field(pattern=r"^Style [A-Z]$")
    members: tuple[MessageRef, ...] = Field(min_length=2, max_length=GROUP_MEMBERS_MAX)
    reason: str = Field(min_length=1, max_length=NOTE_MAX)

    @model_validator(mode="after")
    def _check(self) -> StyleGroup:
        rows = [m.row_index for m in self.members]
        if len(set(rows)) != len(rows):
            raise ValueError("a segment is listed twice in one group")
        if any(not _same_source(self.members[0], m) for m in self.members):
            raise ValueError("group members must be messages of one source revision")
        return self


class BoundaryMarks(_Frozen):
    """The examiner's boundary marks on one account's sequence (segmentation only)."""

    schema_version: Literal["boundary-review-v1"] = BOUNDARY_REVIEW_VERSION
    observation_class: Literal["examiner_assertion"] = "examiner_assertion"
    claim_enabled: Literal[False] = False
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    account_ref: str = Field(pattern=DIGEST_ID_PATTERN)
    marks: tuple[BoundaryMark, ...] = Field(default=(), max_length=MARKS_MAX)

    @model_validator(mode="after")
    def _check(self) -> BoundaryMarks:
        ids = Counter(m.mark_id for m in self.marks)
        if any(n > 1 for n in ids.values()):
            raise ValueError("mark ids repeat")
        pos = Counter((m.before.file_id, m.before.row_index) for m in self.marks)
        if any(n > 1 for n in pos.values()):
            raise ValueError("two marks lie at the same position")
        if any(m.before.case_id != self.case_id for m in self.marks):
            raise ValueError("a mark names a message of another case")
        return self


class StyleGroups(_Frozen):
    """The examiner's style groups on one account's sequence (grouping only)."""

    schema_version: Literal["boundary-review-v1"] = BOUNDARY_REVIEW_VERSION
    observation_class: Literal["examiner_assertion"] = "examiner_assertion"
    claim_enabled: Literal[False] = False
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    account_ref: str = Field(pattern=DIGEST_ID_PATTERN)
    groups: tuple[StyleGroup, ...] = Field(default=(), max_length=GROUPS_MAX)

    @model_validator(mode="after")
    def _check(self) -> StyleGroups:
        if len({g.group_id for g in self.groups}) != len(self.groups):
            raise ValueError("group ids repeat")
        if len({g.label for g in self.groups}) != len(self.groups):
            raise ValueError("group labels repeat")
        seen: set[tuple[str, int]] = set()
        for g in self.groups:
            for m in g.members:
                if m.case_id != self.case_id:
                    raise ValueError("a group names a message of another case")
                key = (m.file_id, m.row_index)
                if key in seen:
                    raise ValueError("a segment is in two groups")
                seen.add(key)
        return self


# -- the sequence view (derived from the account's messages and the saved records) ------------


class SequenceUnit(_Frozen):
    """One message of the sequence, in verified order (metadata only, never text)."""

    position: int = Field(ge=1)
    ref: MessageRef
    utc: datetime
    assumed_time: bool
    n_tokens: int = Field(ge=0)
    gap_before_s: float | None = Field(default=None, ge=0)
    long_gap_before: bool = False
    tied_time_before: bool = False
    """Same time as the previous unit: their order is the source ordinal, not the clock."""


class SequenceSegment(_Frozen):
    """A run of units between the examiner's current marks, with its coverage."""

    index: int = Field(ge=1)
    first_position: int = Field(ge=1)
    last_position: int = Field(ge=1)
    first_ref: MessageRef
    last_ref: MessageRef
    n_units: int = Field(ge=1)
    n_tokens: int = Field(ge=0)
    start_utc: datetime
    end_utc: datetime
    status: SegmentStatus
    contains_long_gap: bool


class MarkView(_Frozen):
    mark: BoundaryMark
    status: MarkStatus
    position: int | None = None
    """Position of the `after` unit (the boundary lies before it); None when stale."""
    tied_time: bool = False


class GroupMemberView(_Frozen):
    ref: MessageRef
    status: MemberStatus
    segment: int | None = None
    segment_status: SegmentStatus | None = None


class GroupView(_Frozen):
    group: StyleGroup
    members: tuple[GroupMemberView, ...]


class SequenceCounts(_Frozen):
    n_account_messages: int = Field(ge=0)
    n_units: int = Field(ge=0)
    n_tokens: int = Field(ge=0)
    excluded: tuple[tuple[SequenceExclusion, int], ...]


class BoundarySequence(_Frozen):
    """One account's sequence with the examiner's marks and groups, each with its status now.

    `segments` follow from the marks with status `ok` only; `groups` are reported beside them
    and never change them. No model output is part of this payload."""

    schema_version: Literal["boundary-review-v1"] = BOUNDARY_REVIEW_VERSION
    observation_class: Literal["examiner_assertion"] = "examiner_assertion"
    claim_enabled: Literal[False] = False
    mode: Literal["chat"] = "chat"
    state: SequenceState
    account_ref: str = Field(pattern=DIGEST_ID_PATTERN)
    file_id: str
    include_assumed: bool
    tokenizer: str
    min_segment_tokens: int = SEGMENT_MIN_TOKENS
    min_segment_units: int = SEGMENT_MIN_UNITS
    units_max: int = SEQUENCE_UNITS_MAX
    counts: SequenceCounts
    units: tuple[SequenceUnit, ...]
    segments: tuple[SequenceSegment, ...]
    marks: tuple[MarkView, ...]
    groups: tuple[GroupView, ...]
