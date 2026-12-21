"""Wire types of case search and the derivative store (review platform RP04).

Search results are spans, never snippets: a hit names the artifact (its `ArtifactRef`), the
searched unit (`field`, `match_source`, the unit's SHA-256) and a UTF-16 range in it; an OCR
hit adds the matched words' polygons on the original pixel grid. Text is shown only through
the audited context route. The query text is returned only by the routes whose job is to give
it back to the examiner (`GET /search/runs/{id}`, saved queries): it stays in case storage and
the audit trail holds its hash."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import ConfigDict, Field
from ryuzaki_core.schemas import CaseSnapshot
from ryuzaki_core.schemas.artifacts import ArtifactKind, ArtifactRef, ImageLocator, Point

# RP09: the breadcrumb and the search scope it carries live in the shared schemas now; they are
# re-exported here so RP04/RP05 code importing them from this module keeps working.
from ryuzaki_core.schemas.discovery import DiscoveryBreadcrumb as DiscoveryBreadcrumb
from ryuzaki_core.schemas.discovery import SearchFilters as SearchFilters
from ryuzaki_core.schemas.discovery import SearchScope as SearchScope
from ryuzaki_core.schemas.discovery import SearchSort as SearchSort
from ryuzaki_core.schemas.evidence import DIGEST_ID_PATTERN, SHA256_PATTERN

from .transport import _In, _Out

SEARCH_HITS_MAX = 500
"""Most hits listed in one search answer (`hits_truncated` says when there are more)."""
SEARCH_CONTEXT_MAX_CHARS = 4000
SEARCH_RUNS_KEPT = 200
SAVED_QUERIES_MAX = 100

MatchSourceKind = Literal[
    "original:text",
    "original:field",
    "derivative:text_ocr",
    "derivative:text_transcript",
    "derivative:text_translation",
]
IndexSourceState = Literal["indexed", "reindexed", "unavailable"]
DerivativeStatus = Literal["pending", "approved", "revoked"]


class SearchRequest(_In):
    query: str = Field(min_length=1, max_length=2000)
    """Read by the bounded grammar (at most 500 characters). Never logged or echoed."""
    scope: SearchScope = Field(default_factory=SearchScope)
    filters: SearchFilters = Field(default_factory=SearchFilters)
    snapshot_id: str | None = Field(default=None, pattern=DIGEST_ID_PATTERN)


class SearchRerunRequest(_In):
    """Run a stored search again on the case as it is now, optionally with another scope or
    other facet filters (the query itself is the stored one)."""

    scope: SearchScope | None = None
    filters: SearchFilters | None = None


TextDerivativeKind = Literal["text_ocr", "text_transcript", "text_translation"]


class DerivativeProvenance(_Out):
    """Where a derivative hit's text came from: an approved derivative, never the original.
    LE10: a transcript names the language the model heard; a translation names its source
    transcript and both languages."""

    derivative_id: str
    kind: TextDerivativeKind
    derivative_sha256: str
    method: str
    engine: str
    engine_version: str
    approved_seq: int
    """The audit-trail position of the approval."""
    language: str | None = None
    """Transcript: the language heard; translation: the target language."""
    source_language: str | None = None
    source_derivative_id: str | None = None
    """Translation: the transcript it translates."""


class SearchHit(_Out):
    """One matched span of one searched unit (a message's text, a record field, or the words of
    an approved OCR derivative). Never the text: offsets only."""

    artifact_id: str
    ref: ArtifactRef
    """The artifact's ref, exactly as its Evidence row has it."""
    kind: ArtifactKind
    field: str
    """`text` (message), the record column (normalized), or `text_ocr`."""
    match_source: str
    """`original:text`, `original:field:<name>` or `derivative:text_ocr`."""
    view_sha256: str
    """SHA-256 of the searched unit's text: the offsets are valid only against it."""
    start: int
    end: int
    """Half-open UTF-16 range in the unit."""
    word_indexes: list[int] | None = None
    """OCR: the matched words (0-based, in the derivative's order)."""
    regions: list[ImageLocator] | None = None
    """OCR: each matched word's polygon on the original pixel grid."""
    derivative: DerivativeProvenance | None = None
    segment_index: int | None = None
    """Transcript or translation: the transcript segment the span is in."""
    segment_ref: ArtifactRef | None = None
    """Transcript or translation: the original clip, an `AudioRangeLocator` ref of the
    recording's own samples (resolvable like any other ref)."""


class SearchSourceCount(_Out):
    kind: ArtifactKind
    match_source: str
    n_hits: int
    n_artifacts: int


class SearchExhibitCount(_Out):
    file_id: str
    n_hits: int
    n_artifacts: int


class SearchFieldCount(_Out):
    field: str
    match_source: str
    n_hits: int


class SearchFacets(_Out):
    """Counts over every hit of the run, before the facet filters (so each stays visible)."""

    n_hits: int
    n_artifacts_hit: int
    by_source: list[SearchSourceCount]
    """By artifact kind and match source."""
    by_exhibit: list[SearchExhibitCount]
    by_field: list[SearchFieldCount]


class IndexSourceStatus(_Out):
    """One indexed source as this query found it: up to date (`indexed`), read again because
    its revision changed (`reindexed`), or not readable now (`unavailable`, nothing indexed)."""

    file_id: str
    derivative_id: str | None = None
    status: IndexSourceState
    n_units: int | None = None


class SearchResponse(_Out):
    """One search run. `search_id` is the digest of the query, scope, filters, sort, snapshot,
    index revision and approved derivatives: the same inputs give the same id. The query text
    is not repeated here."""

    search_id: str
    snapshot: CaseSnapshot
    scope: SearchScope
    filters: SearchFilters
    sort: SearchSort
    index_revision: str
    n_hits: int
    """Matched spans after the facet filters."""
    n_artifacts_hit: int
    facets: SearchFacets
    hits: list[SearchHit]
    hits_truncated: bool
    sources: list[IndexSourceStatus]


class SearchRun(_Out):
    """A stored run, for a reload (`s=` in the URL): its breadcrumb and counts, and whether the
    case still matches it (`stale`: the exhibits or approved derivatives changed since)."""

    breadcrumb: DiscoveryBreadcrumb
    status: Literal["current", "stale"]
    n_hits: int
    n_artifacts_hit: int
    facets: SearchFacets
    sources: list[IndexSourceStatus]
    hits: list[SearchHit]
    """The run's hits (spans and regions, never text), at most `SEARCH_HITS_MAX`."""
    hits_truncated: bool


class SearchContextRequest(_In):
    search_id: str = Field(pattern=DIGEST_ID_PATTERN)
    artifact_id: str = Field(pattern=DIGEST_ID_PATTERN)


class ContextSpan(_Out):
    start: int
    end: int


class SearchContextUnit(_Out):
    field: str
    match_source: str
    view_sha256: str
    text: str
    truncated: bool
    spans: list[ContextSpan]
    derivative: DerivativeProvenance | None = None
    segment_index: int | None = None
    segment_ref: ArtifactRef | None = None


class SearchContext(_Out):
    """The searched units of one hit artifact with their spans: content, shown only after the
    viewing was recorded (`content_viewed`, kind `search_context`). Never cached or kept."""

    search_id: str
    artifact_id: str
    ref: ArtifactRef
    units: list[SearchContextUnit]


class SavedQueryRequest(_In):
    search_id: str = Field(pattern=DIGEST_ID_PATTERN)
    """The run whose query and filters are saved."""


class SavedQuery(_Out):
    saved_id: str
    query: str
    filters: SearchFilters
    created_at: datetime


class SavedQueryList(_Out):
    saved: list[SavedQuery]


# -- row hits on the artifact table (ArtifactsPage.search) -------------------------------------


class RowHits(_Out):
    """What matched in one row: its fields and match sources, and how many spans."""

    artifact_id: str
    fields: list[str]
    match_sources: list[str]
    n_spans: int


class ArtifactSearchInfo(_Out):
    """The artifact page filtered to one search run's hits (`search_id=`)."""

    search_id: str
    n_hits: int
    n_artifacts_hit: int
    rows: list[RowHits]
    """The rows of this page that were hit (all of them, in page order)."""


# -- the derivative store ------------------------------------------------------------------


class DerivativeRecord(_Out):
    """One uploaded text derivative (OCR words with polygons) of one image revision. Only an
    approved one is indexed; a revoked one leaves the index at once and stays listed.
    RP10: a `redacted` derivative (method `redaction`) is a sanitized copy of one artifact; it
    is never indexed, `n_words` counts its instructions, and it is approved only when its
    leakage checks pass.
    LE10: a `text_transcript` (method `asr`) is a WAV recording's speech as a pinned local model
    heard it, `n_words` counting its segments; a `text_translation` (method `translation`)
    translates one transcript (`source_derivative_id`) and is indexed only while that
    transcript is approved."""

    derivative_id: str = Field(pattern=DIGEST_ID_PATTERN)
    kind: Literal["text_ocr", "redacted", "text_transcript", "text_translation"]
    derivative_sha256: str = Field(pattern=SHA256_PATTERN)
    file_id: str
    file_sha256: str
    parse_revision: str
    method: str
    engine: str
    engine_version: str
    n_words: int
    status: DerivativeStatus
    added_at: datetime
    added_seq: int
    approved_seq: int | None = None
    revoked_seq: int | None = None
    language: str | None = None
    """Transcript: the language the model heard; translation: the target language."""
    source_derivative_id: str | None = None
    """Translation: the transcript it was made from."""


class DerivativeList(_Out):
    derivatives: list[DerivativeRecord]


class SidecarWord(_In):
    text: str = Field(min_length=1, max_length=200)
    polygon: list[Point] = Field(min_length=3, max_length=64)


class SidecarSource(_In):
    """What the sidecar says it was made from (checked against the ref)."""

    model_config = ConfigDict(extra="ignore")
    file_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    width: int | None = None
    height: int | None = None


class Sidecar(_In):
    """The uploaded OCR sidecar JSON. Unknown keys are ignored; the words are never echoed."""

    model_config = ConfigDict(extra="ignore")
    source: SidecarSource | None = None
    method: Literal["ocr"]
    engine: str = Field(min_length=1, max_length=80)
    engine_version: str = Field(min_length=1, max_length=40)
    words: list[SidecarWord] = Field(min_length=1, max_length=5000)
