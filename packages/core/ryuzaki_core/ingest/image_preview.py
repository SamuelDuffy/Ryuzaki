"""Bounded local previews of image exhibits (review platform RP07), stdlib only.

`make_preview(data)` decodes a PNG with the standard library (`zlib`, `struct`), downsamples it
to at most `PREVIEW_MAX_SIDE` pixels on its longer side and encodes the result as a new PNG.
The original bytes are only read, never changed. The same bytes always give the same preview
bytes (fixed sampling, fixed zlib level, no time or metadata chunk), so a preview is a
reproducible derivative of its original.

Decompression bombs are refused before any pixel is inflated:
- the IHDR width and height are checked against `DECODE_MAX_SIDE` and `DECODE_MAX_PIXELS`;
- the inflated data may not exceed what the header allows (`zlib` `max_length`), so a file
  whose compressed data inflates past its own header stops at that bound.

Supported: non-interlaced PNG, every colour type, bit depths 1 to 16. Not supported (an explicit
`PreviewError` code, never a guess): JPEG and every other format (no stdlib decoder), interlaced
PNG, and transparency (tRNS is ignored; an alpha channel is composited on white).

The capture time an image's EXIF records is read by the one image-metadata reader
(`ingest.image_metadata`), not here.

Nothing here logs or puts image content in an error: codes are fixed text.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass
from typing import Literal

from .image_metadata import PNG_SIGNATURE as PNG_SIGNATURE

PREVIEW_REVISION = "1"
"""Bump when the same original would give other preview bytes (sampling, size, encoding)."""
PREVIEW_MAX_SIDE = 256
DECODE_MAX_SIDE = 8192
DECODE_MAX_PIXELS = 2048 * 2048
_ZLIB_LEVEL = 9

PreviewErrorCode = Literal[
    "format_unsupported",
    "corrupt",
    "dimensions_exceeded",
    "pixels_exceeded",
    "inflate_exceeded",
    "interlaced_unsupported",
    # FF02 raster formats (ingest.image_render)
    "codec_unavailable",
    "codec_unsupported",
    "mode_unsupported",
    "animated_unsupported",
]

_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
_DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}


class PreviewError(ValueError):
    """No preview can be made from these bytes. `code` is fixed text."""

    def __init__(self, code: PreviewErrorCode) -> None:
        super().__init__(code)
        self.code: PreviewErrorCode = code


@dataclass(frozen=True)
class Preview:
    png: bytes
    width: int
    height: int
    source_width: int
    source_height: int


@dataclass(frozen=True)
class _Png:
    width: int
    height: int
    depth: int
    colour: int
    interlace: int
    idat: bytes
    palette: bytes


def _header(body: bytes) -> tuple[int, int, int, int, int]:
    """IHDR: width, height, bit depth, colour type, interlace. The bomb bounds
    are checked here, before anything is inflated."""
    w, h, depth, colour, comp, filt, inter = struct.unpack(">IIBBBBB", body)
    if w == 0 or h == 0 or comp != 0 or filt != 0 or inter not in (0, 1):
        raise PreviewError("corrupt")
    if colour not in _DEPTHS or depth not in _DEPTHS[colour]:
        raise PreviewError("format_unsupported")
    if w > DECODE_MAX_SIDE or h > DECODE_MAX_SIDE:
        raise PreviewError("dimensions_exceeded")
    if w * h > DECODE_MAX_PIXELS:
        raise PreviewError("pixels_exceeded")
    return w, h, depth, colour, inter


def _chunks(data: bytes) -> _Png:
    if not data.startswith(PNG_SIGNATURE):
        raise PreviewError("format_unsupported")
    pos = len(PNG_SIGNATURE)
    header: tuple[int, int, int, int, int] | None = None
    idat: list[bytes] = []
    palette = b""
    ended = False
    while pos + 12 <= len(data):
        (n,) = struct.unpack(">I", data[pos : pos + 4])
        kind = data[pos + 4 : pos + 8]
        body = data[pos + 8 : pos + 8 + n]
        end = pos + 12 + n
        if end > len(data) or len(body) != n:
            raise PreviewError("corrupt")
        (crc,) = struct.unpack(">I", data[end - 4 : end])
        if zlib.crc32(kind + body) & 0xFFFFFFFF != crc:
            raise PreviewError("corrupt")
        if header is None:
            if kind != b"IHDR" or n != 13:
                raise PreviewError("corrupt")
            header = _header(body)
        elif kind == b"IDAT":
            idat.append(body)
        elif kind == b"PLTE":
            palette = body
        elif kind == b"IEND":
            ended = True
            break
        pos = end
    if header is None or not ended or not idat:
        raise PreviewError("corrupt")
    w, h, depth, colour, inter = header
    return _Png(w, h, depth, colour, inter, b"".join(idat), palette)


def _inflate(idat: bytes, expected: int) -> bytes:
    d = zlib.decompressobj()
    try:
        out = d.decompress(idat, expected + 1)
    except zlib.error:
        raise PreviewError("corrupt") from None
    if len(out) > expected:
        raise PreviewError("inflate_exceeded")
    if len(out) < expected:
        raise PreviewError("corrupt")
    return out


def _unfilter(raw: bytes, height: int, stride: int, bpp: int) -> list[bytearray]:
    rows: list[bytearray] = []
    prev = bytearray(stride)
    for y in range(height):
        start = y * (stride + 1)
        ftype = raw[start]
        cur = bytearray(raw[start + 1 : start + 1 + stride])
        if ftype == 1:
            for i in range(bpp, stride):
                cur[i] = (cur[i] + cur[i - bpp]) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                cur[i] = (cur[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                cur[i] = (cur[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                a = cur[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
                cur[i] = (cur[i] + pr) & 0xFF
        elif ftype != 0:
            raise PreviewError("corrupt")
        rows.append(cur)
        prev = cur
    return rows


def _sample(row: bytearray, x: int, png: _Png, channels: int) -> tuple[int, ...]:
    """The 8-bit samples of pixel `x` in one unfiltered row."""
    d = png.depth
    if d == 16:
        base = x * channels * 2
        return tuple(row[base + 2 * c] for c in range(channels))
    if d == 8:
        base = x * channels
        return tuple(row[base : base + channels])
    per = 8 // d
    byte = row[x // per]
    shift = 8 - d * (x % per + 1)
    v = (byte >> shift) & ((1 << d) - 1)
    return (v,) if png.colour == 3 else (v * 255 // ((1 << d) - 1),)


def _pixel(s: tuple[int, ...], png: _Png) -> tuple[int, ...]:
    """One pixel as gray (colour type 0) or RGB, alpha composited on white."""
    c = png.colour
    if c == 0:
        return s
    if c == 3:
        i = s[0] * 3
        if i + 3 > len(png.palette):
            raise PreviewError("corrupt")
        return tuple(png.palette[i : i + 3])
    if c == 4:
        g, a = s
        v = (g * a + 255 * (255 - a)) // 255
        return (v, v, v)
    if c == 6:
        r, g, b, a = s
        return tuple((v * a + 255 * (255 - a)) // 255 for v in (r, g, b))
    return s


def _encode(width: int, height: int, gray: bool, rows: list[bytes]) -> bytes:
    def chunk(kind: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body))
            + kind
            + body
            + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0 if gray else 2, 0, 0, 0)
    raw = b"".join(b"\x00" + r for r in rows)
    return (
        PNG_SIGNATURE
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw, _ZLIB_LEVEL))
        + chunk(b"IEND", b"")
    )


def preview_size(width: int, height: int, max_side: int = PREVIEW_MAX_SIDE) -> tuple[int, int]:
    """The preview's size: the longer side at most `max_side`, never enlarged."""
    side = max(width, height)
    if side <= max_side:
        return width, height
    return (
        max(1, (width * max_side + side // 2) // side),
        max(1, (height * max_side + side // 2) // side),
    )


def make_preview(data: bytes, max_side: int = PREVIEW_MAX_SIDE) -> Preview:
    """A bounded, deterministic PNG preview of a PNG original (raises `PreviewError`)."""
    png = _chunks(data)
    if png.interlace:
        raise PreviewError("interlaced_unsupported")
    channels = _CHANNELS[png.colour]
    bits = channels * png.depth
    stride = (png.width * bits + 7) // 8
    bpp = max(1, bits // 8)
    raw = _inflate(png.idat, png.height * (stride + 1))
    rows = _unfilter(raw, png.height, stride, bpp)
    ow, oh = preview_size(png.width, png.height, max_side)
    gray = png.colour == 0
    out: list[bytes] = []
    for oy in range(oh):
        # Nearest pixel centre on the original grid (integer arithmetic: reproducible).
        row = rows[(2 * oy + 1) * png.height // (2 * oh)]
        line = bytearray()
        for ox in range(ow):
            x = (2 * ox + 1) * png.width // (2 * ow)
            line.extend(_pixel(_sample(row, x, png, channels), png))
        out.append(bytes(line))
    return Preview(_encode(ow, oh, gray, out), ow, oh, png.width, png.height)
