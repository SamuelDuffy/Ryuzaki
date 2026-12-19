"""Wire types of the review routes (RP05). The shared contracts (`ArtifactRef`, `ReviewAnchor`)
live in textstyle_core.schemas.artifacts; these are only the request and response envelopes.

Review records are the examiner's own: they are never part of the case snapshot, never change an
exhibit's bytes or its manifest entry, and never reach a log or the audit trail as text (tags and
notes go to the trail as SHA-256 and length only)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator
from textstyle_core.schemas import UndatedPolicy
from textstyle_core.schemas.artifacts import ArtifactKind, ArtifactRef, FieldName, ReviewAnchor
from textstyle_core.schemas.evidence import DIGEST_ID_PATTERN

from .transport import _In, _Out
from .transport_search import DiscoveryBreadcrumb

REVIEW_ITEMS_MAX = 500
"""Most items one bulk request may name."""
REVIEW_RANGE_MAX = 5000
"""Most rows one server-resolved range may cover."""
REVIEW_NOTE_MAX_CHARS = 4000
REVIEW_HISTORY_MAX = 200

ReviewState = Literal["reviewed", "needs_follow_up", "not_relevant"]
"""A recorded review state. No row means `unreviewed` (it is never stored)."""
ReviewStateFilter = Literal["unreviewed", "reviewed", "needs_follow_up", "not_relevant"]
ReviewAction = Literal[
    "reviewed",
    "needs_follow_up",
    "not_relevant",
    "unreviewed",
    "tag",
    "untag",
    "bookmark",
    "unbookmark",
]
ReviewItemStatus = Literal["applied", "conflict", "revision_incompatible", "not_found"]


class ReviewItemIn(_In):
    ref: ArtifactRef
    """A row's ref, exactly as the artifact table lists it (no region: notes carry regions)."""
    expected_rev: int = Field(ge=0)
    """The item's revision the caller last saw (0 = no review record yet)."""


class ReviewRangeScope(_In):
    """The artifact table's query (the same filters as GET /artifacts), so the server orders the
    rows exactly as the table does."""

    file_ids: tuple[str, ...] = ()
    account_refs: tuple[str, ...] = ()
    start: datetime | None = None
    end: datetime | None = None
    undated: UndatedPolicy = "include"
    kinds: tuple[ArtifactKind, ...] = ()
    has: tuple[FieldName, ...] = ()
    lacks: tuple[FieldName, ...] = ()
    review_states: tuple[ReviewStateFilter, ...] = ()
    bookmarked: bool = False
    tag_id: str | None = Field(default=None, pattern=DIGEST_ID_PATTERN)
    search_id: str | None = Field(default=None, pattern=DIGEST_ID_PATTERN)
    """RP04: the table lists one search run's hits only."""


class ReviewRangeIn(_In):
    """A Shift-range, resolved on the server by position in the pinned snapshot and the
    ArtifactScope order (rows not yet loaded by the caller are included)."""

    anchor_id: str = Field(pattern=DIGEST_ID_PATTERN)
    focus_id: str = Field(pattern=DIGEST_ID_PATTERN)
    scope: ReviewRangeScope
    snapshot_id: str = Field(pattern=DIGEST_ID_PATTERN)
    expected_revs: dict[str, int] = Field(default_factory=dict, max_length=REVIEW_RANGE_MAX)
    """Revisions the caller saw for the rows it had loaded (artifact_id -> rev). A listed row
    whose revision moved on is a conflict; a row the caller never loaded is not checked."""


class ReviewBulkRequest(_In):
    action: ReviewAction
    tag: str | None = None
    """`tag`: the label to add (cleaned like file tags)."""
    tag_id: str | None = Field(default=None, pattern=DIGEST_ID_PATTERN)
    """`untag`: the tag to remove, by id."""
    search_id: str | None = Field(default=None, pattern=DIGEST_ID_PATTERN)
    """`bookmark` made from search results (RP04): each bookmark keeps that run's
    DiscoveryBreadcrumb, built on the server (with the item's rank when it is a hit)."""
    items: list[ReviewItemIn] | None = Field(default=None, max_length=REVIEW_ITEMS_MAX)
    range: ReviewRangeIn | None = None

    @model_validator(mode="after")
    def _one_selection(self) -> ReviewBulkRequest:
        if (self.items is None) == (self.range is None):
            raise ValueError("give either items or range")
        if self.items is not None and not self.items:
            raise ValueError("items is empty")
        if self.action == "tag" and not self.tag:
            raise ValueError("tag needs a tag")
        if self.action == "untag" and not self.tag_id:
            raise ValueError("untag needs a tag_id")
        if self.search_id is not None and self.action != "bookmark":
            raise ValueError("search_id goes with bookmark only")
        return self


class ReviewTag(_Out):
    tag_id: str
    tag: str


class ReviewItemState(_Out):
    """One artifact's review record (a missing record is `unreviewed`, rev 0)."""

    artifact_id: str
    state: ReviewState | None = None
    rev: int
    tags: tuple[ReviewTag, ...] = ()
    bookmarked: bool = False
    n_notes: int = 0


class ReviewItemResult(_Out):
    artifact_id: str
    status: ReviewItemStatus
    rev: int | None = None
    """`applied`: the new revision; `conflict`: the current one."""
    item: ReviewItemState | None = None
    """`applied` / `conflict`: the record as it now is."""


class ReviewBulkResponse(_Out):
    op_id: str
    action: ReviewAction
    selection_sha256: str
    """SHA-256 of the resolved artifact ids, in table order."""
    n_requested: int
    n_applied: int
    n_conflict: int
    n_revision_incompatible: int
    n_not_found: int
    results: list[ReviewItemResult]


class ReviewTagCount(_Out):
    tag_id: str
    tag: str
    n_rows: int


class ReviewFacets(_Out):
    """Review counts over the artifact table's scope with the review filters removed (so every
    state stays visible while one is ticked), and the review records of the page's rows."""

    n_rows: int
    states: dict[ReviewStateFilter, int]
    n_bookmarked: int
    n_with_notes: int
    tags: list[ReviewTagCount]
    items: list[ReviewItemState]
    """The page's rows that have a review record (others are unreviewed, rev 0)."""


class ReviewNote(_Out):
    note_id: str
    artifact_id: str
    anchor: ReviewAnchor
    body: str
    rev: int
    created: datetime
    updated: datetime
    stale: bool = False
    """The anchor's exhibit revision is not the case's current one (a stale anchor)."""


class ReviewItemDetail(_Out):
    item: ReviewItemState
    breadcrumb: DiscoveryBreadcrumb | None = None
    """How the bookmarked item was found, when it was bookmarked from search results (RP04)."""
    notes: list[ReviewNote]


class ReviewNoteCreate(_In):
    anchor: ReviewAnchor
    body: str = Field(min_length=1, max_length=REVIEW_NOTE_MAX_CHARS)


class ReviewNoteUpdate(_In):
    body: str = Field(min_length=1, max_length=REVIEW_NOTE_MAX_CHARS)
    expected_rev: int = Field(ge=1)


class ReviewOpItem(_Out):
    artifact_id: str
    ref: ArtifactRef | None = None
    status: ReviewItemStatus
    """The outcome at the operation."""
    current: ReviewItemState
    """The record as it is now (for a reopened selection's next edit)."""


class ReviewOp(_Out):
    op_id: str
    action: ReviewAction
    at: datetime
    selection_sha256: str
    n_requested: int
    n_applied: int
    n_conflict: int
    items: list[ReviewOpItem]


class ReviewHistoryEntry(_Out):
    at: datetime
    event: Literal["review_bulk_applied", "review_note_saved", "review_note_deleted"]
    op_id: str | None = None
    action: ReviewAction | None = None
    n_requested: int | None = None
    n_applied: int | None = None
    n_conflict: int | None = None
    note_id: str | None = None
    artifact_id: str | None = None


class ReviewHistory(_Out):
    """Review operations and note events, newest first (ids and counts only)."""

    entries: list[ReviewHistoryEntry]
