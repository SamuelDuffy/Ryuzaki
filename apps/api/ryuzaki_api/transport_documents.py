"""Wire types of the document reader routes (FF04). Metadata types carry no text; the audited
view types carry the text of one unit only."""

from __future__ import annotations

from typing import Literal

from pydantic import Field
from ryuzaki_core.documents import DocumentFormat, DocumentStatus
from ryuzaki_core.schemas.artifacts import ArtifactRef

from .transport import _In, _Out

UnitKindOut = Literal["page", "slide", "paragraph", "cell", "whole"]
UnitStatusOut = Literal["text", "image_only", "empty", "failed", "encrypted", "unreadable"]
"""A unit's status; a whole-exhibit row (no unit could be read) takes the document's
`encrypted` or `unreadable`."""
OcrState = Literal["none", "pending", "approved", "revoked"]
DOCUMENT_VIEW_LINES_MAX = 2000
DOCUMENT_VIEW_CHARS_MAX = 100_000


class DocumentUnitInfo(_Out):
    """What a document row is (no text): its format, unit, position, processing status and
    issues (fixed codes)."""

    format: DocumentFormat
    unit: UnitKindOut
    number: int | None = None
    """Page or slide number, paragraph number among all paragraphs, sheet number (1-based)."""
    address: str | None = None
    """Cells: the A1 address as written."""
    status: UnitStatusOut
    issues: list[str] = Field(default_factory=list)
    document_status: DocumentStatus


class DocumentImageInfo(_Out):
    obj: int
    width: int
    height: int
    encoding: str
    box: list[float]
    """Placement on the page in points from its top-left corner: x0, y0, x1, y1."""
    extractable: bool


class DocumentUnitMeta(_Out):
    index: int
    ref: ArtifactRef
    artifact_id: str
    unit: UnitKindOut
    number: int | None = None
    address: str | None = None
    status: UnitStatusOut
    issues: list[str] = Field(default_factory=list)
    width: float | None = None
    height: float | None = None
    n_chars: int = 0
    image: DocumentImageInfo | None = None
    """Pages: the primary image (the grid a page OCR derivative is made on)."""
    ocr: OcrState = "none"
    ocr_derivative_id: str | None = None


class DocumentPartFailure(_Out):
    part: str
    code: str


class DocumentIssueText(_Out):
    code: str
    text: str


class DocumentStructure(_Out):
    """A document exhibit's units and processing outcome: metadata only, never text."""

    file_id: str
    file_sha256: str
    parse_revision: str
    format: DocumentFormat
    status: DocumentStatus
    issues: list[str]
    failures: list[DocumentPartFailure]
    units: list[DocumentUnitMeta]
    counts: dict[str, int]
    """Units by status."""
    issue_text: list[DocumentIssueText]
    """The plain sentence of every issue code that appears."""


class DocumentViewRequest(_In):
    ref: ArtifactRef


class DocumentLine(_Out):
    text: str
    x: float
    y: float
    size: float


class DocumentView(_Out):
    """The audited view of one unit's ORIGINAL text layer (never OCR). Recorded as viewed
    before it is returned; never cached or logged."""

    ref: ArtifactRef
    artifact_id: str
    source: Literal["original_text_layer"] = "original_text_layer"
    unit: UnitKindOut
    status: UnitStatusOut
    text: str
    lines: list[DocumentLine]
    truncated: bool
    formula: str | None = None
    fonts_missing: list[str] = Field(default_factory=list)
    width: float | None = None
    height: float | None = None
    view_sha256: str


class OcrWord(_Out):
    text: str
    polygon: list[dict[str, int]]


class DocumentOcrView(_Out):
    """The audited view of a page's approved OCR derivative: a derivative, not the original."""

    ref: ArtifactRef
    artifact_id: str
    source: Literal["derivative_ocr"] = "derivative_ocr"
    derivative_id: str
    derivative_sha256: str
    engine: str
    engine_version: str
    approved_seq: int | None
    status: str
    width: int
    height: int
    words: list[OcrWord] = Field(max_length=5000)
