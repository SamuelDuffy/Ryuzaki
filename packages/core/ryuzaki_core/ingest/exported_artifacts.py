"""One entry point for the exported-artifact parsers: detect the format from the magic bytes
(never the file name), parse, and cut a bounded byte window for the audited byte view."""

from __future__ import annotations

from ..schemas.exported_artifacts import BYTES_WINDOW_MAX, ArtifactFormat
from .exported_common import Parsed
from .mft_parse import is_mft, parse_mft
from .plist_parse import is_binary_plist, is_xml_plist, parse_plist
from .regf_parse import is_regf, parse_regf


def detect(data: bytes) -> ArtifactFormat | None:
    if is_binary_plist(data):
        return "plist_binary"
    if is_regf(data):
        return "registry_hive"
    if is_mft(data) or data.startswith(b"BAAD"):
        return "ntfs_mft"
    if is_xml_plist(data):
        return "plist_xml"
    return None


def parse(data: bytes) -> Parsed | None:
    """The parse of a supported exported artifact, or None when the magic is not recognised."""
    fmt = detect(data)
    if fmt is None:
        return None
    if fmt == "registry_hive":
        return parse_regf(data)
    if fmt == "ntfs_mft":
        return parse_mft(data)
    return parse_plist(data)


def window(n_bytes: int, offset: int, length: int, context: int = 64) -> tuple[int, int]:
    """(start, end) of a byte window around [offset, offset+length): 16-byte aligned start, at
    most BYTES_WINDOW_MAX bytes, starting up to `context` bytes before the highlight."""
    start = max(0, offset - context) // 16 * 16
    end = min(n_bytes, max(offset + max(length, 1) + context, start + 256))
    end = min(end, start + BYTES_WINDOW_MAX)
    return start, max(start, end)
