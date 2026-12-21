"""Wire types of the boundary review routes (Phase 06, EXPERIMENTAL). The shared contracts
(`BoundaryMark`, `StyleGroup`, `BoundarySequence`) live in
ryuzaki_core.schemas.boundary_review; these are the request and response envelopes."""

from __future__ import annotations

from datetime import datetime

from pydantic import Field
from ryuzaki_core.schemas.boundary_review import (
    GROUP_MEMBERS_MAX,
    GROUPS_MAX,
    MARKS_MAX,
    NOTE_MAX,
    BoundaryBasis,
    BoundarySequence,
)
from ryuzaki_core.schemas.evidence import DIGEST_ID_PATTERN, CaseSnapshot, MessageRef

from .transport import EvidenceSourceStatus, _In, _Out


class BoundaryMarkIn(_In):
    """One mark as the examiner saves it. Omit `mark_id` for a new mark (the server adds one)."""

    mark_id: str | None = Field(default=None, pattern=DIGEST_ID_PATTERN)
    before: MessageRef
    after: MessageRef
    basis: BoundaryBasis
    reason: str = Field(min_length=1, max_length=NOTE_MAX)


class StyleGroupIn(_In):
    """One group as the examiner saves it. Omit `group_id` for a new group."""

    group_id: str | None = Field(default=None, pattern=DIGEST_ID_PATTERN)
    label: str = Field(pattern=r"^Style [A-Z]$")
    members: list[MessageRef] = Field(min_length=2, max_length=GROUP_MEMBERS_MAX)
    reason: str = Field(min_length=1, max_length=NOTE_MAX)


class _SaveBase(_In):
    account_ref: str = Field(pattern=DIGEST_ID_PATTERN)
    base_revision: int = Field(ge=0, description="The revision the examiner edited (0: none).")
    include_assumed: bool = False
    snapshot_id: str | None = Field(default=None, pattern=DIGEST_ID_PATTERN)


class BoundaryMarksSave(_SaveBase):
    """Replace the account's boundary marks (segmentation only; groups are not touched)."""

    marks: list[BoundaryMarkIn] = Field(default_factory=list, max_length=MARKS_MAX)


class StyleGroupsSave(_SaveBase):
    """Replace the account's style groups (grouping only; marks are not touched)."""

    groups: list[StyleGroupIn] = Field(default_factory=list, max_length=GROUPS_MAX)


class BoundaryReviewResponse(_Out):
    """One account's sequence on the current snapshot, with the examiner's marks and groups.
    The marks and the groups are saved and revised separately."""

    snapshot: CaseSnapshot
    sources: list[EvidenceSourceStatus]
    sequence: BoundarySequence
    marks_revision: int = Field(ge=0)
    marks_saved_at: datetime | None = None
    groups_revision: int = Field(ge=0)
    groups_saved_at: datetime | None = None
