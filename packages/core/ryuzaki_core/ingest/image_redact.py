"""Redacted image derivatives (review platform RP10), stdlib only.

`redact_png(data, regions)` decodes a PNG at full size with RP07's bounded decoder, overwrites
every pixel a region touches with black and writes a new PNG holding IHDR, IDAT and IEND only:
no EXIF, text or other ancillary chunk of the original carries over. The original bytes are only
read. The same bytes and regions always give the same output bytes.

Which pixels a region covers (`coverage`): every pixel whose open unit square meets the
polygon's interior. Vertices are integers, so inside one pixel row no vertex lies strictly
between the row's top and bottom lines and the polygon's part of that row is a set of
trapezoids between consecutive crossing edges; each trapezoid's x extent is exact. This is a
superset of "pixel centre inside", so a region drawn along a word's box covers the whole box.

`check_regions(png, regions)` decodes the derivative again and counts covered pixels that are
not the fill colour (0 means fully overwritten). `chunk_types(png)` lists the chunk types.

Limits are RP07's: non-interlaced PNG, at most `DECODE_MAX_PIXELS`. An alpha channel is
composited on white (the derivative is opaque); errors are `PreviewError` codes, never content.
"""

from __future__ import annotations

import math
import struct
from collections.abc import Iterable, Sequence

from .image_preview import (
    _CHANNELS,
    PNG_SIGNATURE,
    PreviewError,
    _chunks,
    _encode,
    _inflate,
    _pixel,
    _sample,
    _unfilter,
)

REDACT_REVISION = "1"
"""Bump when the same original and regions would give other output bytes."""
FILL = 0
"""The fill value of every channel (black)."""

Point = tuple[int, int]
Rows = dict[int, list[tuple[int, int]]]
"""Pixel row -> sorted, merged half-open column ranges [start, end)."""


def _merge(ranges: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for a, b in sorted(r for r in ranges if r[1] > r[0]):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def _x_at(p: Point, q: Point, y: float) -> float:
    (x1, y1), (x2, y2) = p, q
    return x1 + (x2 - x1) * (y - y1) / (y2 - y1)


def coverage(polygon: Sequence[Point], width: int, height: int) -> Rows:
    """The pixels of a `width` x `height` grid whose open square meets the polygon's interior
    (even-odd rule), as column ranges per row."""
    edges = [(polygon[i], polygon[(i + 1) % len(polygon)]) for i in range(len(polygon))]
    ys = [p[1] for p in polygon]
    out: Rows = {}
    for y in range(max(0, min(ys)), min(height, max(ys))):
        mid = y + 0.5
        crossing = sorted(
            (_x_at(p, q, mid), p, q) for p, q in edges if (p[1] > mid) != (q[1] > mid)
        )
        ranges = []
        for i in range(0, len(crossing) - 1, 2):
            (_, p1, q1), (_, p2, q2) = crossing[i], crossing[i + 1]
            xs = [_x_at(p1, q1, y), _x_at(p1, q1, y + 1), _x_at(p2, q2, y), _x_at(p2, q2, y + 1)]
            lo, hi = min(xs), max(xs)
            # Columns c whose open square (c, c+1) meets (lo, hi).
            start, end = max(0, math.floor(lo)), min(width, math.ceil(hi))
            if end > start:
                ranges.append((start, end))
        merged = _merge(ranges)
        if merged:
            out[y] = merged
    return out


def union(parts: Iterable[Rows]) -> Rows:
    acc: dict[int, list[tuple[int, int]]] = {}
    for rows in parts:
        for y, rs in rows.items():
            acc.setdefault(y, []).extend(rs)
    return {y: _merge(rs) for y, rs in sorted(acc.items())}


def n_pixels(rows: Rows) -> int:
    return sum(b - a for rs in rows.values() for a, b in rs)


def contains(outer: Rows, inner: Rows) -> bool:
    """Whether every pixel of `inner` is in `outer`."""
    for y, rs in inner.items():
        have = outer.get(y, [])
        for a, b in rs:
            if not any(c <= a and b <= d for c, d in have):
                return False
    return True


def meets(a: Rows, b: Rows) -> bool:
    """Whether the two pixel sets share a pixel."""
    for y, rs in a.items():
        for s, e in rs:
            if any(s < d and c < e for c, d in b.get(y, [])):
                return True
    return False


def _decode(data: bytes) -> tuple[int, int, bool, list[bytearray]]:
    """Full-size 8-bit rows: gray (colour type 0) or RGB, alpha composited on white."""
    png = _chunks(data)
    if png.interlace:
        raise PreviewError("interlaced_unsupported")
    channels = _CHANNELS[png.colour]
    bits = channels * png.depth
    stride = (png.width * bits + 7) // 8
    bpp = max(1, bits // 8)
    raw = _inflate(png.idat, png.height * (stride + 1))
    rows = _unfilter(raw, png.height, stride, bpp)
    gray = png.colour == 0
    out = []
    for row in rows:
        line = bytearray()
        for x in range(png.width):
            line.extend(_pixel(_sample(row, x, png, channels), png))
        out.append(line)
    return png.width, png.height, gray, out


def dimensions(data: bytes) -> tuple[int, int]:
    png = _chunks(data)
    return png.width, png.height


def redact_png(data: bytes, regions: Sequence[Sequence[Point]]) -> bytes:
    """A new PNG of `data` with every pixel the regions cover set to `FILL`, and no ancillary
    chunk (raises `PreviewError`)."""
    width, height, gray, rows = _decode(data)
    n = 1 if gray else 3
    covered = union(coverage(r, width, height) for r in regions)
    for y, ranges in covered.items():
        for a, b in ranges:
            rows[y][a * n : b * n] = bytes([FILL]) * ((b - a) * n)
    return _encode(width, height, gray, [bytes(r) for r in rows])


def check_regions(png: bytes, regions: Sequence[Sequence[Point]]) -> tuple[int, int]:
    """Decode `png` and return (covered pixels checked, covered pixels not overwritten)."""
    width, height, gray, rows = _decode(png)
    n = 1 if gray else 3
    covered = union(coverage(r, width, height) for r in regions)
    bad = 0
    for y, ranges in covered.items():
        for a, b in ranges:
            seg = rows[y][a * n : b * n]
            bad += sum(1 for i in range(0, len(seg), n) if any(seg[i : i + n]))
    return n_pixels(covered), bad


def chunk_types(data: bytes) -> list[str]:
    """The chunk types of a PNG in order (no CRC check: the decoder does that)."""
    if not data.startswith(PNG_SIGNATURE):
        raise PreviewError("format_unsupported")
    pos, out = len(PNG_SIGNATURE), []
    while pos + 8 <= len(data):
        (n,) = struct.unpack(">I", data[pos : pos + 4])
        out.append(data[pos + 4 : pos + 8].decode("latin-1"))
        pos += 12 + n
    return out
