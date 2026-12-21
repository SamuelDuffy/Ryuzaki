"""Wire types of the text chunk store and the explicit Hybrid search mode (SR02, first slice).

Exact search (`transport_search.py`) is unchanged. Hybrid is a separate, explicit request
(`mode: "hybrid"`): it returns a few artifacts with original citations (the ref, a UTF-16 span
of the unit bound to its SHA-256, OCR polygons on the original pixel grid) and the channels that
ranked each one. Never text. A semantic similarity is an uncalibrated cosine; the fused score is
reciprocal rank fusion of ranks: neither is a probability, a match strength or a finding.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field
from ryuzaki_core.schemas import CaseSnapshot
from ryuzaki_core.schemas.artifacts import ArtifactKind, ArtifactRef, ImageLocator
from ryuzaki_core.schemas.discovery import SearchScope
from ryuzaki_core.schemas.text_chunks import (
    ChunkCoverageRow,
    ChunkingConfig,
    ChunkSourceType,
    EmbedderPin,
)
from ryuzaki_core.search import MAX_QUERY_CHARS

from .transport import _In, _Out
from .transport_search import DerivativeProvenance

BRANCH_DEPTH = 100
"""SR01 v1.0: each branch retrieves to depth 100 unique eligible artifacts."""
FINAL_CAP = 100
"""SR01 v1.0: the fused list is canonicalized (one entry per artifact) and cut to 100."""
REVIEWER_DEPTH = 25
"""SR01 v1.0: the results returned (and the depth every metric is read at)."""
PROTOCOL_VERSION = "SR01 v1.0"

HYBRID_GATE = (
    "Not validated: the SR01 v1.0 release gate (paired lower 95% bound on delta Recall@25 >= -.02"
    " against the frozen strongest reference, literal ID and filter parity, zero unauthorized"
    " material, zero invalid source jumps) has not been run. Development and synthetic use only."
)
SCORE_SEMANTICS = (
    "semantic_similarity is an uncalibrated cosine between vectors; rrf_score is reciprocal rank"
    " fusion of channel ranks. Neither is a probability or a strength of match."
)

ChunkAction = Literal["built", "rebuilt", "reused", "removed"]
ChunkSourceState = Literal["indexed", "failed", "unsupported"]


class ChunkJobSource(_Out):
    file_id: str
    derivative_id: str | None = None
    source_type: ChunkSourceType
    action: ChunkAction
    state: ChunkSourceState | None = None
    """None for a removed source."""
    n_units: int
    n_skipped: int
    n_chunks: int


class ChunkJob(_Out):
    """One incremental build: changed and new sources chunked, the rest reused, sources no
    longer in the case (or no longer approved) removed."""

    job_id: str
    snapshot_id: str
    started_at: datetime
    finished_at: datetime
    record_version: str
    chunking: ChunkingConfig
    embedder: EmbedderPin | None
    """None: chunks are recorded without vectors (no embedding model configured)."""
    n_built: int
    n_rebuilt: int
    n_reused: int
    n_removed: int
    n_failed: int
    sources: list[ChunkJobSource]


class ChunkJobList(_Out):
    jobs: list[ChunkJob]


class ChunkCoverage(_Out):
    snapshot_id: str
    record_version: str
    chunking: ChunkingConfig
    embedder: EmbedderPin | None
    rows: list[ChunkCoverageRow]
    n_sources_pending: int
    """Sources new or changed since the last build (run a build to chunk them)."""


class HybridSearchRequest(_In):
    mode: Literal["hybrid"]
    """Explicit: Exact mode stays `POST /search`."""
    query: str = Field(min_length=1, max_length=MAX_QUERY_CHARS)
    scope: SearchScope = Field(default_factory=SearchScope)
    snapshot_id: str | None = None


class HybridCitation(_Out):
    """Where in the original a channel found the artifact."""

    channel: Literal["lexical", "semantic"]
    ref: ArtifactRef
    field: str
    match_source: str
    view_sha256: str
    start: int
    end: int
    """Half-open UTF-16 range in the unit."""
    regions: list[ImageLocator] | None = None
    derivative: DerivativeProvenance | None = None
    chunk_id: str | None = None
    window_index: int | None = None
    n_windows: int | None = None
    opens_with: str | None = None
    """The audited view that opens the original (shared citation resolver); None: none yet."""


class HybridResult(_Out):
    rank: int
    artifact_id: str
    ref: ArtifactRef
    kind: ArtifactKind
    rrf_score: float
    lexical_rank: int | None
    semantic_rank: int | None
    semantic_similarity: float | None
    """Uncalibrated cosine of the best window (None when the semantic channel did not rank it)."""
    n_windows_matched: int
    """Overlapping windows of this artifact among the semantic candidates: one piece of
    evidence however many windows matched."""
    citations: list[HybridCitation]


class HybridChannel(_Out):
    channel: Literal["lexical", "semantic"]
    state: Literal["used", "refused", "unavailable", "not_run"]
    """`not_run`: the query was routed to Exact (a literal identifier)."""
    reason: str | None = None
    n_candidates: int
    depth: int
    shortfall: int
    """`depth - n_candidates` when the channel returned fewer than its depth (SR01)."""


class HybridVersions(_Out):
    record_version: str
    store_revision: str
    chunking: ChunkingConfig
    embedder: EmbedderPin | None
    exact_index_revision: str
    protocol: str
    rrf_k: int
    branch_depth: int
    final_cap: int
    reviewer_depth: int
    routing_rule: str
    tie_rule: str
    lexical_order: Literal["evidence_order"] = "evidence_order"
    """Exact search ranks no hit above another: its candidates enter fusion in evidence order."""


class HybridSearchResponse(_Out):
    hybrid_id: str
    """Digest of the query, scope, snapshot, versions and chunked sources: same inputs, same id."""
    mode: Literal["hybrid"]
    route: Literal["hybrid", "exact"]
    """`exact`: a literal identifier query, answered by Exact alone (kept for replay)."""
    validation: Literal["unvalidated"]
    gate: str
    score_semantics: str
    snapshot: CaseSnapshot
    scope: SearchScope
    versions: HybridVersions
    channels: list[HybridChannel]
    n_fused: int
    """Unique artifacts after fusion, before the final cap."""
    final_shortfall: int
    """`final_cap - n_final` when fewer than the cap were eligible."""
    results: list[HybridResult]
    """The first `reviewer_depth` of the capped list."""
    n_units_searched: int
    n_chunks_searched: int
    n_unverified: int
    """Semantic candidates dropped because their unit's text no longer hashes as recorded."""
    n_citations_unavailable: int
    """Citations the shared resolver found unavailable now (dropped from the results)."""
    coverage: list[ChunkCoverageRow]
    n_sources_pending: int
