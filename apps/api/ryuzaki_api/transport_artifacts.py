"""Wire types of the case manifest and artifact routes (RP01, RP03). The shared contracts
(`ArtifactRef`, `ManifestExhibit`, `CaseManifest`) live in ryuzaki_core.schemas.artifacts;
these are only the request and response envelopes."""

from __future__ import annotations

from typing import Literal

from pydantic import field_validator
from ryuzaki_core.schemas import AnalysisResult, CaseSnapshot, EvidenceEvent, EvidenceScope
from ryuzaki_core.schemas.artifacts import (
    ArtifactKind,
    ArtifactRef,
    ExhibitState,
    FieldName,
    ImageDimensions,
    ManifestExhibit,
)
from ryuzaki_core.schemas.clocks import NativeTimeStatus
from ryuzaki_core.schemas.evidence import AccountRef, Timestamp, digest_id

from .transport import EvidenceMessageView, _In, _Out
from .transport_documents import DocumentUnitInfo
from .transport_review import ReviewFacets
from .transport_search import ArtifactSearchInfo


class ArtifactResolveRequest(_In):
    ref: ArtifactRef


class ArtifactResolveResponse(_Out):
    """A ref that resolved in this case against the exhibit's current revision. Metadata only:
    no content is returned, so nothing is audited as viewed."""

    status: Literal["ok"]
    exhibit: ManifestExhibit
    artifact_id: str


# -- RP03: the artifact table, its facets and the audited content routes ----------------------

ARTIFACT_PAGE_MAX = 200
"""Most rows on one artifact page."""
RECORD_CELLS_MAX = 50
RECORD_CELL_MAX_CHARS = 300

ArtifactTimeStatus = Literal[
    "explicit", "assumed", "native_only", "absent", "unreadable", "not_read"
]
"""How a row's time is known. `explicit` / `assumed`: a UTC time (messages, Phase 01 rules).
`native_only`: a device-local time as written, never converted to UTC (records: BT01), so the
row sits in the undated group. `absent` / `unreadable`: the source has no usable time.
`not_read`: the reader reads no time for this kind (images: IHDR only; unsupported files)."""
NativeIdStatus = Literal["unique", "duplicate", "absent"]
ArtifactSourceState = Literal["available", "unavailable", "unsupported"]


def _sorted_unique(v: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(sorted(set(v)))


class ArtifactScope(_Out):
    """The artifact table's scope: the Phase 01 `EvidenceScope` (unchanged, so message rows
    keep their meaning) plus kinds and field filters. Normalized (sorted, de-duplicated), so
    equal selections share a digest; empty means no filter."""

    base: EvidenceScope
    kinds: tuple[ArtifactKind, ...] = ()
    has: tuple[FieldName, ...] = ()
    """Only rows that provide every one of these fields."""
    lacks: tuple[FieldName, ...] = ()
    """Only rows that provide none of these fields (missing in the source or unsupported)."""

    @field_validator("kinds", "has", "lacks", mode="after")
    @classmethod
    def _norm(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        return _sorted_unique(v)

    def digest(self) -> str:
        return digest_id(self.model_dump(mode="json"))


class ArtifactSourceStatus(_Out):
    """One scoped exhibit: readable (`available`), read only as a whole file (`unsupported`),
    or not readable now (`unavailable`, with the reason)."""

    file_id: str
    kind: ArtifactKind
    filename: str
    status: ArtifactSourceState
    reason: ExhibitState | None = None
    n_rows: int | None = None
    """Rows this exhibit contributes before scope filters (None when unavailable)."""


class ArtifactRow(_Out):
    """One row of the artifact table: metadata only (no message text, record cell or pixel).
    For a message, `event` is exactly the `/evidence/events` object."""

    ref: ArtifactRef
    artifact_id: str
    kind: ArtifactKind
    timestamp: Timestamp | None = None
    """The UTC time with its basis (messages only; None when no UTC time is known)."""
    time_status: ArtifactTimeStatus
    native_time: str | None = None
    """Records: the native time cell exactly as written ("" when the cell is empty)."""
    source_line: int | None = None
    """Records: the 1-based line in the original bytes where the record starts."""
    account: AccountRef | None = None
    account_label: str | None = None
    native_id: str | None = None
    native_id_status: NativeIdStatus
    """Whether the native id is unique inside its exhibit (`duplicate`: another row of the
    same exhibit has it too: two artifacts, never merged)."""
    missing: tuple[FieldName, ...] = ()
    """Fields the reader reads that this row does not have."""
    unsupported: tuple[FieldName, ...] = ()
    """Fields the exhibit's reader cannot read at all."""
    dimensions: ImageDimensions | None = None
    media_type: str | None = None
    n_bytes: int | None = None
    """Images and unsupported files: the exhibit's size."""
    file_sha256: str
    event: EvidenceEvent | None = None
    document: DocumentUnitInfo | None = None
    """FF04: a document row's unit (page, slide, paragraph, cell or the whole file) with its
    processing status and issues. No text."""


class ArtifactKindCount(_Out):
    kind: ArtifactKind
    n_rows: int


class ArtifactExhibitCount(_Out):
    file_id: str
    kind: ArtifactKind
    n_rows: int


class ArtifactTimeCount(_Out):
    status: ArtifactTimeStatus
    n_rows: int


class ArtifactFacets(_Out):
    """Counts over the whole scope (never just the page). `kinds` is counted with the kind
    filter removed, so every kind's count stays visible while some are ticked. For each field,
    `provided + missing + unsupported = n_rows`."""

    n_exhibits: int
    n_rows: int
    kinds: list[ArtifactKindCount]
    exhibits: list[ArtifactExhibitCount]
    time: list[ArtifactTimeCount]
    provided: dict[FieldName, int]
    missing: dict[FieldName, int]
    unsupported: dict[FieldName, int]


class ArtifactsPage(_Out):
    """One bounded page of the artifact table. Rows sort undated last, then UTC time, then
    exhibit number, then locator ordinal; `next_cursor` is bound to the snapshot, this exact
    ArtifactScope and which exhibits were readable."""

    snapshot: CaseSnapshot
    scope: ArtifactScope
    sources: list[ArtifactSourceStatus]
    rows: list[ArtifactRow]
    n_in_scope: int
    next_cursor: str | None = None
    facets: ArtifactFacets
    coverage: AnalysisResult
    """`artifact_coverage` over the whole scope: observed facts, `partial` when an exhibit is
    unreadable."""
    message_coverage: AnalysisResult
    """`import_coverage` of the base scope's messages: the same result as `/evidence/events`
    gives for that scope (exportable by its id)."""
    search: ArtifactSearchInfo | None = None
    """With `search_id=`: the run's counts and what matched in each row of this page (RP04)."""
    review: ReviewFacets | None = None
    """RP05: review counts over the scope (review filters removed) and the page rows' records."""


class ArtifactContentRequest(_In):
    ref: ArtifactRef


class ArtifactViewRequest(_In):
    ref: ArtifactRef


class RecordCell(_Out):
    column: str
    value: str
    truncated: bool = False


class ArtifactRecordView(_Out):
    """One record's metadata and its cell values (content: shown only after the viewing was
    recorded as `content_viewed`, kind `artifact_record`)."""

    record_index: int
    source_line: int
    native_record_id: str | None = None
    native_time: str
    time_status: NativeTimeStatus
    label: str | None = None
    """The declared label column's value."""
    cells: list[RecordCell]
    n_cells: int
    view_sha256: str
    """SHA-256 of the record's cells as read (canonical JSON)."""


class ArtifactView(_Out):
    """The audited view of one artifact: a message (delegated to the Phase 01 message view) or
    a record. Never cached, logged or kept."""

    ref: ArtifactRef
    artifact_id: str
    kind: ArtifactKind
    message: EvidenceMessageView | None = None
    record: ArtifactRecordView | None = None
