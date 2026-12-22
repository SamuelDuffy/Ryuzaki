"""Image format facts and preview coverage (FF02). Additive: no Phase 01 or RP01 contract changes.

`ImageFormatFacts` is what an image reader read from a container header (never from pixels):
the format and codec as the file names them, the declared orientation and where it came from,
and the pages (multi-page TIFF). The original pixel grid is the stored, unturned grid: regions
and page locators name positions on it.

`ImageFormatSupport` is one row of this host's coverage table: which importer reads the format,
whether a preview can be made here and with which pinned decoder, or the fixed reason none can.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .evidence import _Frozen

IMAGE_PAGES_SHOWN_MAX = 256

ImageFormatName = Literal["png", "jpeg", "webp", "tiff", "heic"]
OrientationStatus = Literal["read", "absent", "unreadable"]
OrientationSource = Literal["exif", "heif_transform"]


class ImagePage(_Frozen):
    page_index: int = Field(ge=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    codec: str = Field(max_length=64)
    reduced_resolution: bool = False
    """TIFF NewSubfileType bit 0: a reduced-resolution copy of another page (often a thumbnail)."""


class ImageFormatFacts(_Frozen):
    format: ImageFormatName
    codec: str = Field(max_length=64)
    """As the container names it (`baseline_dct`, `progressive_dct`, `vp8`, `lzw`, `hevc`)."""
    orientation: int | None = Field(default=None, ge=1, le=8)
    """The declared orientation as an EXIF value (1 = as stored); None when absent/unreadable."""
    orientation_status: OrientationStatus
    orientation_source: OrientationSource | None = None
    animated: bool = False
    n_pages: int = Field(ge=1)
    pages: tuple[ImagePage, ...] = Field(default=(), max_length=IMAGE_PAGES_SHOWN_MAX)
    """Every page (TIFF); empty for single-image formats (the exhibit's dimensions say it)."""


class ImageFormatSupport(_Frozen):
    format: ImageFormatName
    reader: str = Field(max_length=64)
    media_type: str = Field(max_length=64)
    metadata: Literal["read"] = "read"
    """Header, grid, orientation and EXIF are read on every host (stdlib)."""
    preview: Literal["available", "unavailable"]
    decoder: str | None = Field(default=None, max_length=200)
    """The pinned local decoder and its library versions, when a preview can be made here."""
    reason: str | None = Field(default=None, max_length=64)
    """Why no preview can be made on this host (`codec_unavailable`)."""
