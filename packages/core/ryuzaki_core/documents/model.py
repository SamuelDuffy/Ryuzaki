"""What a document reader reads (FF04): units (pages, slides, paragraphs, cells), each with its
processing status and issues, and the document's own status.

A unit's `text` and `lines` are content: they are read from the kept bytes when an audited view
or the search index asks, and never logged. `structure()` drops them for metadata reads.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Literal

DocumentFormat = Literal["pdf", "docx", "xlsx", "pptx", "office_encrypted"]
DocumentStatus = Literal["read", "partial", "encrypted", "unreadable"]
"""`read`: every unit read; `partial`: some unit or part failed (the others are read);
`encrypted`: content is encrypted and not decrypted; `unreadable`: no unit could be read."""
UnitKind = Literal["page", "slide", "paragraph", "cell"]
UnitStatus = Literal["text", "image_only", "empty", "failed", "encrypted"]
"""`text`: an original text layer was read; `image_only`: the page draws images and has no
text layer (a scanned page: OCR is a derivative); `empty`: nothing drawn or written;
`failed`: the unit could not be processed (see its issues); `encrypted`: not decrypted."""

IssueCode = Literal[
    "font_not_embedded",
    "text_undecodable",
    "content_unreadable",
    "filter_unsupported",
    "malformed_xml",
    "xml_doctype_refused",
    "part_missing",
    "encrypted",
    "inline_image",
    "units_truncated",
    "limit_exceeded",
]
ISSUE_TEXT: dict[str, str] = {
    "font_not_embedded": "A font is not embedded: any rendering substitutes another font.",
    "text_undecodable": "Some text uses a font with no Unicode mapping and can't be decoded.",
    "content_unreadable": "The content stream can't be decompressed or parsed.",
    "filter_unsupported": "The content uses a compression filter this reader does not support.",
    "malformed_xml": "A part's XML is malformed.",
    "xml_doctype_refused": "A part declares a DOCTYPE or entity: refused, not expanded.",
    "part_missing": "A part the package refers to is missing.",
    "encrypted": "The content is encrypted and was not decrypted.",
    "inline_image": "The page has an inline image (not extracted).",
    "units_truncated": "The document has more units than this reader lists.",
    "limit_exceeded": "A size or count limit was reached while reading.",
}


@dataclass(frozen=True)
class Line:
    """One run of text as positioned on the page or slide, in points (1/72 inch) from the
    top-left corner. Content."""

    text: str
    x: float
    y: float
    size: float


@dataclass(frozen=True)
class PageImage:
    """An image drawn on a page: its object, pixel grid, encoding and where it is placed
    (points from the top-left corner)."""

    obj: int
    width: int
    height: int
    encoding: str
    """`jpeg`, `flate_gray`, `flate_rgb` or `unsupported`."""
    box: tuple[float, float, float, float]


@dataclass(frozen=True)
class Unit:
    index: int
    """The row ordinal inside the exhibit (the locator's page index or record index)."""
    kind: UnitKind
    number: int
    """Page or slide number, paragraph number among all paragraphs, or sheet number (1-based)."""
    status: UnitStatus
    issues: tuple[str, ...] = ()
    address: str | None = None
    """Cells only: the A1 address as written."""
    part: str | None = None
    """OOXML: the package part the unit is in; PDF: None."""
    width: float | None = None
    height: float | None = None
    images: tuple[PageImage, ...] = ()
    text: str = ""
    lines: tuple[Line, ...] = ()
    formula: str | None = None
    """Cells only: the formula as written (content)."""
    n_chars: int = 0
    fonts_missing: tuple[str, ...] = ()
    """PDF: the base names of fonts used but not embedded (content of the audited view only)."""

    def primary_image(self) -> PageImage | None:
        """The largest image drawn on the page: the grid a page OCR derivative is made on."""
        if not self.images:
            return None
        return max(self.images, key=lambda i: (i.width * i.height, -i.obj))


@dataclass(frozen=True)
class PartFailure:
    part: str
    code: str


@dataclass(frozen=True)
class DocumentRead:
    format: DocumentFormat
    status: DocumentStatus
    units: tuple[Unit, ...]
    issues: tuple[str, ...] = ()
    failures: tuple[PartFailure, ...] = ()
    n_pages_declared: int | None = None

    def structure(self) -> DocumentRead:
        """The same read without any content (text, lines, formulas, font names)."""
        return replace(
            self,
            units=tuple(
                replace(u, text="", lines=(), formula=None, fonts_missing=()) for u in self.units
            ),
        )

    def unit(self, index: int) -> Unit | None:
        return self.units[index] if 0 <= index < len(self.units) else None


class DocumentError(ValueError):
    """The bytes are not this format at all (not a damaged document: those are read with
    their failures). `code` is fixed text."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def status_of(units: tuple[Unit, ...], failures: int) -> DocumentStatus:
    if units and all(u.status == "encrypted" for u in units):
        return "encrypted"
    if not units and failures:
        return "unreadable"
    if failures or any(u.status == "failed" for u in units):
        return "partial" if any(u.status != "failed" for u in units) else "unreadable"
    return "read"
