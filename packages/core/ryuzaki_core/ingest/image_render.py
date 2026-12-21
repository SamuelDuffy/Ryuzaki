"""Bounded local previews of JPEG, WebP and TIFF exhibits (FF02), with the pinned Pillow decoder.

`render_preview(header, data, page, max_side, orientation)` decodes one page of an original whose
header `image_formats.read_header` has read, and encodes a new PNG of at most `max_side` pixels
on its longer side. The original bytes are only read. The decoder is local and pinned (Pillow
and its bundled libjpeg-turbo, libwebp and libtiff, `uv.lock`); its versions are part of the
recipe (`decoder_recipe`), so the same original with the same decoder always gives the same
preview bytes, and a new decoder gives a new derivative id rather than other bytes under an old
one.

Bounds are checked before any pixel is decoded: each side at most `RASTER_MAX_SIDE`, the area at
most `RASTER_MAX_PIXELS` (from the header, and again from the decoder's own reading of the
header, which must agree). A JPEG is decoded at the smallest DCT scale still at least the
preview size (`draft`), so a large photograph never needs its full grid in memory.

Orientation: the preview is turned the way the file's declared orientation says (`orientation`,
an EXIF value 1-8: the EXIF tag, or HEIF's transforms) and says so (`orientation_applied`), so a
thumbnail is upright. The original's own pixel grid (regions, measurements, the original view) is
never turned.

Colour: palettes, grey, CMYK and 16-bit grey are converted to 8-bit RGB or grey; alpha is
composited on white (as the PNG previewer does); an embedded ICC profile is not applied.

Unsupported (fixed `PreviewError` codes, never a guess): HEIC (`codec_unavailable`: no
acceptable HEVC decoder is pinned), an animated WebP (`animated_unsupported`), a TIFF codec
the bundled libtiff does not decode or a 32-bit/float sample format (`codec_unsupported`,
`mode_unsupported`), damaged or truncated data (`corrupt`).
"""

from __future__ import annotations

import io
import warnings
from dataclasses import dataclass
from functools import cache

import numpy as np
import PIL
from PIL import Image, features

from .image_formats import ImageFormat, ImageHeader, PageHeader
from .image_preview import Preview, PreviewError, preview_size

RENDER_REVISION = "1"
RASTER_MAX_SIDE = 20_000
RASTER_MAX_PIXELS = 50_000_000
_PIL_FORMAT: dict[ImageFormat, str] = {"jpeg": "JPEG", "webp": "WEBP", "tiff": "TIFF"}
_FEATURE: dict[ImageFormat, str] = {"jpeg": "jpg", "webp": "webp", "tiff": "libtiff"}
_TIFF_KNOWN = frozenset({"none", "lzw", "deflate", "packbits", "jpeg", "ccitt_g3", "ccitt_g4"})
_TRANSPOSE: dict[int, tuple[Image.Transpose, ...]] = {
    1: (),
    2: (Image.Transpose.FLIP_LEFT_RIGHT,),
    3: (Image.Transpose.ROTATE_180,),
    4: (Image.Transpose.FLIP_TOP_BOTTOM,),
    5: (Image.Transpose.TRANSPOSE,),
    6: (Image.Transpose.ROTATE_270,),
    7: (Image.Transpose.TRANSVERSE,),
    8: (Image.Transpose.ROTATE_90,),
}


@dataclass(frozen=True)
class DecoderSupport:
    """Whether this host decodes a format, with what, or why not."""

    format: ImageFormat
    available: bool
    decoder: str | None
    reason: str | None


@cache
def decoder_support(fmt: ImageFormat) -> DecoderSupport:
    if fmt == "heic":
        return DecoderSupport(fmt, False, None, "codec_unavailable")
    name = _FEATURE[fmt]
    if not features.check(name):
        return DecoderSupport(fmt, False, None, "codec_unavailable")
    return DecoderSupport(
        fmt, True, f"pillow {PIL.__version__}; {name} {features.version(name)}", None
    )


def decoder_recipe(fmt: ImageFormat) -> str:
    """The decoder part of a preview recipe (part of the derivative id)."""
    s = decoder_support(fmt)
    return f"{RENDER_REVISION}|{s.decoder}"


@dataclass(frozen=True)
class Rendered:
    preview: Preview
    orientation_applied: int


def _to_8bit(im: Image.Image) -> Image.Image:
    mode = im.mode
    if mode in ("RGB", "L"):
        return im
    if mode in ("I;16", "I;16L", "I;16B", "I;16N"):
        arr = np.asarray(im, dtype=np.uint16) >> 8
        return Image.fromarray(arr.astype(np.uint8))
    if mode in ("1", "CMYK", "YCbCr", "LAB", "HSV"):
        return im.convert("RGB")
    if mode in ("P", "PA", "LA", "RGBA", "RGBa", "La"):
        rgba = im.convert("RGBA")
        white = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        return Image.alpha_composite(white, rgba).convert("RGB")
    raise PreviewError("mode_unsupported")


def _bounded(header: ImageHeader, page: int) -> PageHeader:
    """The page to decode, after the checks that come before any pixel is decoded."""
    if not decoder_support(header.format).available:
        raise PreviewError("codec_unavailable")
    if header.animated:
        raise PreviewError("animated_unsupported")
    if not 0 <= page < len(header.pages):
        raise PreviewError("corrupt")
    ph = header.pages[page]
    if ph.width > RASTER_MAX_SIDE or ph.height > RASTER_MAX_SIDE:
        raise PreviewError("dimensions_exceeded")
    if ph.width * ph.height > RASTER_MAX_PIXELS:
        raise PreviewError("pixels_exceeded")
    return ph


def _oriented(w: int, h: int, turn: int) -> tuple[int, int]:
    return (h, w) if turn in (5, 6, 7, 8) else (w, h)


def _decode(
    header: ImageHeader, data: bytes, page: int, max_side: int, orientation: int | None
) -> tuple[Image.Image, int, tuple[int, int]]:
    """The decoded, upright page, the orientation applied and the preview size."""
    fmt, ph = header.format, header.pages[page]
    im = Image.open(io.BytesIO(data), formats=[_PIL_FORMAT[fmt]])
    if page:
        im.seek(page)
    if fmt == "tiff":
        # Pillow's TIFF plugin turns each page by that page's own Orientation tag on load.
        tag = getattr(im, "tag_v2", {}).get(274)
        turn = tag if tag in _TRANSPOSE else 1
        if im.size != _oriented(ph.width, ph.height, turn):
            raise PreviewError("corrupt")
        im.load()
        return _to_8bit(im), turn, preview_size(*im.size, max_side)
    turn = orientation if orientation in _TRANSPOSE else 1
    if im.size != (ph.width, ph.height):
        raise PreviewError("corrupt")
    ow, oh = preview_size(*_oriented(ph.width, ph.height, turn), max_side)
    if fmt == "jpeg":
        im.draft("RGB", _oriented(ow, oh, turn))
    im.load()
    out = _to_8bit(im)
    for t in _TRANSPOSE[turn]:
        out = out.transpose(t)
    return out, turn, (ow, oh)


def render_preview(
    header: ImageHeader, data: bytes, page: int, max_side: int, orientation: int | None
) -> Rendered:
    """A preview of one page (see the module docstring); raises `PreviewError`. For a TIFF the
    applied orientation is the page's own tag (`orientation` is used for JPEG, WebP)."""
    ph = _bounded(header, page)
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        try:
            out, turn, (ow, oh) = _decode(header, data, page, max_side, orientation)
            if out.size != (ow, oh):
                out = out.resize((ow, oh), Image.Resampling.BOX)
            buf = io.BytesIO()
            out.save(buf, format="PNG", compress_level=9)
        except PreviewError:
            raise
        except (OSError, SyntaxError, ValueError, EOFError, Image.DecompressionBombWarning):
            # Pillow raises OSError for a codec its libtiff lacks and for damaged data alike;
            # a known compression the header named but the decoder refused is the codec's.
            known = header.format != "tiff" or ph.codec in _TIFF_KNOWN
            raise PreviewError("corrupt" if known else "codec_unsupported") from None
    preview = Preview(buf.getvalue(), ow, oh, ph.width, ph.height)
    return Rendered(preview, turn)
