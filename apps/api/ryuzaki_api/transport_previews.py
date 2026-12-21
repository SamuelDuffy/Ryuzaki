"""Wire types of the media gallery's preview routes (review platform RP07). The shared
contracts (`ArtifactRef`, `DerivativeRef`) live in ryuzaki_core.schemas.artifacts; these are
only the request and response envelopes."""

from __future__ import annotations

from typing import Literal

from pydantic import Field
from ryuzaki_core.schemas.artifacts import ArtifactRef, DerivativeRef
from ryuzaki_core.schemas.image_formats import ImageFormatFacts, ImageFormatSupport

from .transport import _In, _Out

PREVIEWS_MAX = 100
"""Most refs in one preview-status request."""

PreviewSize = Literal["thumb", "view"]
PREVIEW_SIDES: dict[str, int] = {"thumb": 256, "view": 1600}
"""FF02: the longer side of a thumbnail (gallery) and of a view (inspector), at most."""

PreviewUnavailableReason = Literal[
    # The image itself (bounded decoding, image_preview.PreviewErrorCode).
    "format_unsupported",
    "corrupt",
    "dimensions_exceeded",
    "pixels_exceeded",
    "inflate_exceeded",
    "interlaced_unsupported",
    # FF02 raster formats (image_render): no decoder on this host for the codec (HEIC), a TIFF
    # codec or sample format the pinned decoder does not decode, an animated WebP.
    "codec_unavailable",
    "codec_unsupported",
    "mode_unsupported",
    "animated_unsupported",
    # The ref (resolve_ref's fixed codes, per item, so one bad ref never hides the others).
    "not_an_image",
    "ref_other_case",
    "source_deleted",
    "revision_incompatible",
    "source_unavailable",
    "locator_unsupported",
    "ref_not_found",
]


class ExifCaptureTime(_Out):
    """The capture time an image's EXIF metadata records: device metadata as written, never
    placed on the case clock. `utc` is derived only when the file records the offset
    (`offset_status: recorded`); without one the time is local to an unknown zone."""

    tag: Literal["DateTimeOriginal", "DateTime"]
    local: str
    """Wall time as written, ISO form with no zone ("2026-03-12T21:40:12")."""
    offset: str | None = None
    offset_status: Literal["recorded", "absent"]
    utc: str | None = None
    basis: Literal["exif_device_clock"] = "exif_device_clock"


class PreviewsRequest(_In):
    refs: list[ArtifactRef] = Field(min_length=1, max_length=PREVIEWS_MAX)
    size: PreviewSize = "thumb"


class MediaPreview(_Out):
    """One image's preview status. `ready`: a derivative exists and can be fetched through the
    audited preview content route by `ref` + `derivative`. `unavailable`: `reason` says why
    (nothing is guessed). The pixel mapping is explicit: preview pixel (x, y) covers original
    pixel (x * source_width / width, y * source_height / height)."""

    ref: ArtifactRef
    artifact_id: str
    status: Literal["ready", "unavailable"]
    reason: PreviewUnavailableReason | None = None
    derivative: DerivativeRef | None = None
    width: int | None = None
    height: int | None = None
    source_width: int | None = None
    source_height: int | None = None
    media_type: Literal["image/png"] | None = None
    capture_time: ExifCaptureTime | None = None
    image: ImageFormatFacts | None = None
    """FF02: what the header declares (format, codec, orientation, pages)."""
    page_index: int = 0
    """The page this preview shows (a TIFF page ref; 0 otherwise)."""
    orientation_applied: int | None = None
    """The EXIF orientation value the preview was turned by (1 = as stored); None for a PNG
    preview, which is never turned. With 5-8 the preview's width is the original's height. The
    original grid (regions, the original view) is never turned."""
    decoder: str | None = None
    """The pinned decoder and versions that made it (None: the stdlib PNG decoder)."""
    size: PreviewSize = "thumb"


class PreviewsResponse(_Out):
    previews: list[MediaPreview]
    preview_revision: str
    max_side: int
    """The longer side of a preview, at most (pixels)."""
    support: list[ImageFormatSupport] = Field(default_factory=list)
    """FF02: this host's image coverage (every profile, its decoder or why none)."""


class PreviewContentRequest(_In):
    ref: ArtifactRef
    size: PreviewSize = "thumb"
    """The image ref with its `derivative` (kind `preview`) from the status route."""
