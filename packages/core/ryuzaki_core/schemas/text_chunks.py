"""Typed text chunks and their coverage (semantic retrieval SR02).

A chunk is one window of tokens inside one searched unit (a message's text, one record field,
the words of one approved OCR derivative). It is a position, never text: the unit's
`ArtifactRef` (with the derivative named for OCR), a half-open UTF-16 range of the unit bound to
the unit's SHA-256 (the same `view_sha256` exact search reports), and, for OCR, the polygons of
the words the window covers on the original pixel grid. Windows of one unit may overlap
(`window_index` of `n_windows`, same `artifact_id` and `field`): they are one piece of evidence,
never several. `language` and `extraction_confidence` are `None` when unknown, never guessed.

The record carries its own version (`CHUNK_RECORD_VERSION`) and the chunker revision it was cut
with; a change to either makes every stored chunk stale and the case's chunks are rebuilt.

A coverage row counts sources and units per source type and language: what the case offers
(`available`), what is chunked now (`indexed`), what was read but held no text (`skipped`),
could not be read (`failed`), changed or new since the last build (`pending`), and what this
text slice cannot chunk at all (`unsupported`: an image with no approved OCR, a video, audio, a
file no reader supports). `n_chunks` counts windows, `units_indexed` the independent units.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .artifacts import ArtifactRef, Polygon
from .evidence import DIGEST_ID_PATTERN, SHA256_PATTERN, _Frozen

CHUNK_RECORD_VERSION: Literal["text-chunk-v1"] = "text-chunk-v1"

ChunkSourceType = Literal[
    "message", "record", "ocr", "image", "document", "video", "audio", "other"
]
"""What a source is for this text slice: `message`, `record` and `ocr` are chunked; the rest are
counted as unsupported."""
ChunkExtraction = Literal["original", "ocr"]


class ChunkingConfig(_Frozen):
    """How units are cut: windows of `window_tokens` tokens, each `stride_tokens` after the last
    (so consecutive windows share `window_tokens - stride_tokens` tokens). A unit no longer
    than one window is one chunk."""

    chunker_revision: str = Field(min_length=1, max_length=64)
    window_tokens: int = Field(ge=1, le=4096)
    stride_tokens: int = Field(ge=1, le=4096)

    @model_validator(mode="after")
    def _stride(self) -> ChunkingConfig:
        if self.stride_tokens > self.window_tokens:
            raise ValueError("stride_tokens must not exceed window_tokens (no gaps)")
        return self


class EmbedderPin(_Frozen):
    """The text embedding a vector was made with. `synthetic` marks a deterministic stand-in
    (character n-gram hashing) that is not a learned semantic model."""

    model_id: str = Field(min_length=1, max_length=200)
    revision: str = Field(min_length=1, max_length=80)
    dims: int = Field(ge=1, le=8192)
    precision: Literal["float32"] = "float32"
    synthetic: bool


class TextChunk(_Frozen):
    """One window of one searched unit. Positions only."""

    record_version: Literal["text-chunk-v1"] = CHUNK_RECORD_VERSION
    chunk_id: str = Field(pattern=DIGEST_ID_PATTERN)
    chunker_revision: str
    ref: ArtifactRef
    """The unit's artifact, as its Evidence row has it (the original exhibit revision)."""
    artifact_id: str = Field(pattern=DIGEST_ID_PATTERN)
    source_type: Literal["message", "record", "ocr"]
    field: str
    match_source: str
    """`original:text`, `original:field:<name>` or `derivative:text_ocr` (as exact search)."""
    derivative_id: str | None = Field(default=None, pattern=DIGEST_ID_PATTERN)
    derivative_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    view_sha256: str = Field(pattern=SHA256_PATTERN)
    """SHA-256 of the unit's text: the offsets are valid only against it."""
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    """Half-open UTF-16 range of the window in the unit."""
    unit_length: int = Field(ge=1)
    """The unit's UTF-16 length."""
    window_index: int = Field(ge=0)
    n_windows: int = Field(ge=1)
    previous_artifact_id: str | None = None
    next_artifact_id: str | None = None
    """The neighbouring units of the same source and field, in source order (context only)."""
    regions: list[Polygon] | None = None
    """OCR: the covered words' polygons on the original pixel grid."""
    extraction: ChunkExtraction
    language: str | None = None
    extraction_confidence: float | None = Field(default=None, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _check(self) -> TextChunk:
        if self.start >= self.end or self.end > self.unit_length:
            raise ValueError("the window must be a non-empty range inside the unit")
        if self.window_index >= self.n_windows:
            raise ValueError("window_index must be below n_windows")
        if (self.source_type == "ocr") != (self.derivative_id is not None):
            raise ValueError("an OCR chunk names its derivative, and only an OCR chunk does")
        return self


class ChunkCoverageRow(_Frozen):
    source_type: ChunkSourceType
    language: str
    """`unknown` when no language is recorded."""
    sources_available: int = Field(ge=0)
    sources_indexed: int = Field(ge=0)
    sources_failed: int = Field(ge=0)
    sources_pending: int = Field(ge=0)
    sources_unsupported: int = Field(ge=0)
    units_indexed: int = Field(ge=0)
    units_skipped: int = Field(ge=0)
    n_chunks: int = Field(ge=0)
