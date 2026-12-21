"""Document readers (FF04): PDF and Office Open XML (DOCX, XLSX, PPTX), read-only and bounded.

`read_document` picks the reader from the magic bytes. A damaged document is read with its
per-unit and per-part failures; only bytes that are not a document at all raise
`DocumentError`. Text is content: never log it or put it in an error.
"""

from __future__ import annotations

from .model import (
    ISSUE_TEXT,
    DocumentError,
    DocumentFormat,
    DocumentRead,
    DocumentStatus,
    Line,
    PageImage,
    PartFailure,
    Unit,
    UnitKind,
    UnitStatus,
)
from .ooxml import is_encrypted_office, ooxml_kind, read_ooxml
from .pdf import is_pdf, page_image_bytes, read_pdf

DOCUMENT_READER_VERSION = "1"
"""Bump when what the readers derive from the same bytes changes (units, ordinals, text)."""


def is_document(data: bytes) -> bool:
    return is_pdf(data) or is_encrypted_office(data) or ooxml_kind(data) is not None


def read_document(data: bytes) -> DocumentRead:
    if is_pdf(data):
        return read_pdf(data)
    return read_ooxml(data)


__all__ = [
    "DOCUMENT_READER_VERSION",
    "ISSUE_TEXT",
    "DocumentError",
    "DocumentFormat",
    "DocumentRead",
    "DocumentStatus",
    "Line",
    "PageImage",
    "PartFailure",
    "Unit",
    "UnitKind",
    "UnitStatus",
    "is_document",
    "is_encrypted_office",
    "is_pdf",
    "ooxml_kind",
    "page_image_bytes",
    "read_document",
    "read_ooxml",
    "read_pdf",
]
