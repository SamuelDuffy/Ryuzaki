"""RP07: bounded, deterministic PNG previews and the EXIF capture time (stdlib only). The time is
read by the one image-metadata reader (`ingest.image_metadata`, its own suite in
`tests/test_image_metadata.py`); these are RP07's cases of it.

Images are built here in memory or read from the synthetic harbour_mixed fixture.
"""

from __future__ import annotations

import json
import struct
import time
import zlib
from pathlib import Path

import pytest
from textstyle_core.ingest.image_metadata import CaptureTime, read_image_metadata
from textstyle_core.ingest.image_preview import (
    DECODE_MAX_PIXELS,
    DECODE_MAX_SIDE,
    PNG_SIGNATURE,
    PREVIEW_MAX_SIDE,
    PreviewError,
    make_preview,
    preview_size,
)

ROOT = Path(__file__).resolve().parents[1]
MIXED = ROOT / "tests" / "fixtures" / "synthetic_only" / "harbour_mixed"
E7 = json.loads((MIXED / "expected.json").read_text(encoding="utf-8"))["exhibits"]["E7"]


def exif_capture_time(data: bytes) -> CaptureTime | None:
    return read_image_metadata(data).time.time


def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def png(
    w: int,
    h: int,
    colour: int = 0,
    depth: int = 8,
    raw: bytes | None = None,
    *,
    interlace: int = 0,
    extra: bytes = b"",
    palette: bytes = b"",
) -> bytes:
    """A PNG with the given scanlines (filter byte included); zero pixels when `raw` is None."""
    if raw is None:
        ch = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[colour]
        raw = (b"\x00" + bytes((w * ch * depth + 7) // 8)) * h
    ihdr = struct.pack(">IIBBBBB", w, h, depth, colour, 0, 0, interlace)
    plte = _chunk(b"PLTE", palette) if palette else b""
    return (
        PNG_SIGNATURE
        + _chunk(b"IHDR", ihdr)
        + extra
        + plte
        + _chunk(b"IDAT", zlib.compress(raw))
        + _chunk(b"IEND", b"")
    )


def _decoded(p: bytes) -> tuple[int, int, int, bytes]:
    """(width, height, colour type, unfiltered pixels) of a preview this module wrote (filter 0)."""
    w, h, _d, colour = struct.unpack(">IIBB", p[16:26])
    idat = p[p.index(b"IDAT") + 4 :]
    (n,) = struct.unpack(">I", p[p.index(b"IDAT") - 4 : p.index(b"IDAT")])
    raw = zlib.decompress(idat[:n])
    ch = 1 if colour == 0 else 3
    rows = [raw[y * (w * ch + 1) : (y + 1) * (w * ch + 1)] for y in range(h)]
    assert all(r[0] == 0 for r in rows)
    return w, h, colour, b"".join(r[1:] for r in rows)


# -- the fixture -------------------------------------------------------------------------------


def test_fixture_preview_is_deterministic_and_bounded() -> None:
    data = (MIXED / E7["filename"]).read_bytes()
    a, b = make_preview(data), make_preview(bytes(data))
    assert a == b
    assert (a.source_width, a.source_height) == (E7["image"]["width"], E7["image"]["height"])
    assert max(a.width, a.height) == PREVIEW_MAX_SIDE
    assert (a.width, a.height) == preview_size(a.source_width, a.source_height)
    assert a.png.startswith(PNG_SIGNATURE)
    # No metadata travels into the derivative (only IHDR, IDAT, IEND).
    assert b"eXIf" not in a.png and b"tEXt" not in a.png
    assert _decoded(a.png)[:3] == (a.width, a.height, 0)


def test_fixture_exif_time_keeps_its_offset() -> None:
    t = exif_capture_time((MIXED / E7["filename"]).read_bytes())
    want = E7["timestamps"][0]
    assert t is not None and t.tag == "DateTimeOriginal"
    assert t.offset == want["raw"].split(" ")[-1]
    assert t.utc is not None and t.utc.isoformat() == want["utc"]
    assert t.wall.isoformat() == "2026-03-12T21:40:12"


# -- decoding ----------------------------------------------------------------------------------


def _filtered(rows: list[bytes], bpp: int, ftypes: list[int]) -> bytes:
    """Encode unfiltered rows with the given PNG filter per row (the reference algorithm)."""
    out = b""
    prev = bytes(len(rows[0]))
    for row, f in zip(rows, ftypes, strict=True):
        enc = bytearray()
        for i, x in enumerate(row):
            a = row[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            if f == 0:
                pred = 0
            elif f == 1:
                pred = a
            elif f == 2:
                pred = b
            elif f == 3:
                pred = (a + b) // 2
            else:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
            enc.append((x - pred) & 0xFF)
        out += bytes([f]) + bytes(enc)
        prev = row
    return out


def test_every_filter_decodes_exactly() -> None:
    w, h = 7, 10
    rows = [
        bytes((x * 37 + y * 11 + c * 5) % 256 for x in range(w) for c in range(3)) for y in range(h)
    ]
    data = png(w, h, colour=2, raw=_filtered(rows, 3, [0, 1, 2, 3, 4, 4, 3, 2, 1, 0]))
    p = make_preview(data)
    assert (p.width, p.height) == (w, h)  # small images are never enlarged or resampled
    assert _decoded(p.png)[3] == b"".join(rows)


def test_alpha_palette_and_low_bit_depths() -> None:
    # RGBA: an opaque red pixel and a fully transparent one (composited on white).
    rgba = png(2, 1, colour=6, raw=b"\x00" + bytes([255, 0, 0, 255, 0, 0, 0, 0]))
    assert _decoded(make_preview(rgba).png)[3] == bytes([255, 0, 0, 255, 255, 255])
    # 2-bit palette: indexes 0..3 in one byte.
    pal = bytes([0, 0, 0, 10, 20, 30, 40, 50, 60, 255, 255, 255])
    p = png(4, 1, colour=3, depth=2, raw=b"\x00" + bytes([0b00011011]), palette=pal)
    assert _decoded(make_preview(p).png)[3] == pal
    # 1-bit gray and 16-bit gray scale to 8 bits.
    one = png(8, 1, colour=0, depth=1, raw=b"\x00" + bytes([0b10100000]))
    assert _decoded(make_preview(one).png)[3] == bytes([255, 0, 255, 0, 0, 0, 0, 0])
    sixteen = png(2, 1, colour=0, depth=16, raw=b"\x00" + bytes([0x12, 0x34, 0xFF, 0x00]))
    assert _decoded(make_preview(sixteen).png)[3] == bytes([0x12, 0xFF])


def test_downsampling_keeps_the_aspect_and_samples_pixel_centres() -> None:
    w, h = 1024, 512
    rows = [bytes(((x // 4) % 256) for x in range(w)) for _ in range(h)]
    p = make_preview(png(w, h, raw=b"".join(b"\x00" + r for r in rows)))
    assert (p.width, p.height) == (256, 128)
    px = _decoded(p.png)[3]
    assert px[:4] == bytes([0, 1, 2, 3])  # preview x covers original x*4..x*4+3


# -- refusals ----------------------------------------------------------------------------------


def test_bomb_bounds_refuse_before_inflating() -> None:
    with pytest.raises(PreviewError) as e:
        make_preview(png(DECODE_MAX_SIDE + 1, 1))
    assert e.value.code == "dimensions_exceeded"
    # A real bomb: ~9 MB of scanlines in a few KB, refused on its header alone.
    side = int(DECODE_MAX_PIXELS**0.5) + 1
    bomb = png(side, side)
    assert len(bomb) < 64 * 1024
    t0 = time.perf_counter()
    with pytest.raises(PreviewError) as e:
        make_preview(bomb)
    assert e.value.code == "pixels_exceeded"
    assert time.perf_counter() - t0 < 0.5


def test_data_inflating_past_its_header_stops_at_the_bound() -> None:
    lying = png(10, 10, raw=bytes(50 * 1024 * 1024))  # header allows 110 bytes
    with pytest.raises(PreviewError) as e:
        make_preview(lying)
    assert e.value.code == "inflate_exceeded"


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"\xff\xd8\xff\xe0" + bytes(100), "format_unsupported"),
        (png(4, 4)[:-20], "corrupt"),
        (png(4, 4).replace(b"IEND", b"IENX"), "corrupt"),
        (png(4, 4, raw=b"\x00" * 3), "corrupt"),
        (png(4, 4, raw=(b"\x07" + bytes(4)) * 4), "corrupt"),
        (png(4, 4, interlace=1), "interlaced_unsupported"),
        (png(4, 4, colour=2, depth=4), "format_unsupported"),
    ],
)
def test_unreadable_images_name_their_reason(data: bytes, code: str) -> None:
    with pytest.raises(PreviewError) as e:
        make_preview(data)
    assert e.value.code == code


# -- EXIF --------------------------------------------------------------------------------------


def _exif(datetime_original: bytes, offset: bytes | None) -> bytes:
    """A little-endian TIFF with IFD0 -> Exif IFD holding DateTimeOriginal (and its offset)."""
    entries = [(0x9003, datetime_original)] + ([(0x9011, offset)] if offset else [])
    ifd0_at, sub_at = 8, 8 + 2 + 12 + 4
    data_at = sub_at + 2 + 12 * len(entries) + 4
    ifd0 = struct.pack("<H", 1) + struct.pack("<HHII", 0x8769, 4, 1, sub_at) + bytes(4)
    sub, blob = struct.pack("<H", len(entries)), b""
    for tag, value in entries:
        v = value + b"\x00"
        if len(v) <= 4:
            sub += struct.pack("<HHI", tag, 2, len(v)) + v.ljust(4, b"\x00")
        else:
            sub += struct.pack("<HHII", tag, 2, len(v), data_at + len(blob))
            blob += v
    sub += bytes(4)
    assert ifd0_at == 8
    return b"II*\x00" + struct.pack("<I", ifd0_at) + ifd0 + sub + blob


def test_exif_without_offset_is_never_utc() -> None:
    t = exif_capture_time(png(2, 2, extra=_chunk(b"eXIf", _exif(b"2026:03:12 21:40:12", None))))
    assert t is not None
    assert (t.wall.isoformat(), t.offset, t.utc) == ("2026-03-12T21:40:12", None, None)
    with_offset = _exif(b"2026:03:12 21:40:12", b"+05:30")
    t = exif_capture_time(png(2, 2, extra=_chunk(b"eXIf", with_offset)))
    assert t is not None and t.utc is not None
    assert t.utc.isoformat() == "2026-03-12T16:10:12+00:00"


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"XX*\x00" + bytes(20),
        _exif(b"2026:13:40 99:99:99", b"+01:00"),
        _exif(b"yesterday", None),
        b"II*\x00" + struct.pack("<I", 10_000),
    ],
)
def test_malformed_exif_gives_no_time(body: bytes) -> None:
    assert exif_capture_time(png(2, 2, extra=_chunk(b"eXIf", body))) is None


def test_exif_is_read_from_an_image_too_large_to_preview() -> None:
    big = png(DECODE_MAX_SIDE + 1, 1, extra=_chunk(b"eXIf", _exif(b"2026:03:12 21:40:12", None)))
    assert exif_capture_time(big) is not None
    assert exif_capture_time(b"not a png") is None
