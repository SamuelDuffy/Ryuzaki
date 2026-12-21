"""Synthetic image fixtures for FF02 (image ingestion and rendering). SYNTHETIC ONLY.

    uv run python scripts/ff02_image_fixtures.py            # the committed matrix
    uv run python scripts/ff02_image_fixtures.py --batch N --out DIR   # an N-photo batch

The matrix (tests/fixtures/synthetic_only/ff02_images/) holds minimal, malformed, unsupported
and orientation-bearing JPEG, WebP, TIFF and HEIC files, and `ledger.json`: each file's SHA-256,
the reader it must get, its stored grid, its declared orientation, its pages and the preview
status or reason it must have. Pixels are flat colour blocks drawn here; nothing is a real photo.
The HEIC files are written box by box (no HEVC encoder is used or needed: the stream bytes are
filler, which is why their preview is `codec_unavailable` on every host anyway).

The batch (`--batch`) writes N small JPEG, WebP and TIFF photos (format by index) with EXIF
capture times one minute apart, for the 2,000-photo scale check; it is not committed.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import struct
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures" / "synthetic_only" / "ff02_images"
RED, BLUE, GREEN, WHITE = (220, 30, 30), (30, 60, 220), (30, 170, 60), (255, 255, 255)


def marker_image(w: int = 48, h: int = 24) -> Image.Image:
    """Blue field with a red top-left quadrant: where red lands shows how the grid was turned."""
    a = np.zeros((h, w, 3), dtype=np.uint8)
    a[:, :] = BLUE
    a[: h // 2, : w // 2] = RED
    return Image.fromarray(a)


def exif_bytes(
    orientation: int | None = None, when: str | None = None, offset: str | None = None
) -> bytes:
    ex = Image.Exif()
    if orientation is not None:
        ex[274] = orientation
    if when is not None:
        sub = ex.get_ifd(0x8769)
        sub[0x9003] = when
        if offset is not None:
            sub[0x9011] = offset
    return ex.tobytes()


def jpeg(im: Image.Image, **kw: Any) -> bytes:
    b = io.BytesIO()
    im.save(b, format="JPEG", quality=90, **kw)
    return b.getvalue()


def webp(im: Image.Image, **kw: Any) -> bytes:
    b = io.BytesIO()
    im.save(b, format="WEBP", **kw)
    return b.getvalue()


def tiff(im: Image.Image, **kw: Any) -> bytes:
    b = io.BytesIO()
    im.save(b, format="TIFF", **kw)
    return b.getvalue()


def box(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", 8 + len(body)) + kind + body


def full(kind: bytes, body: bytes, version: int = 0, flags: int = 0) -> bytes:
    return box(kind, bytes([version]) + flags.to_bytes(3, "big") + body)


def heic(width: int, height: int, irot: int | None, exif_tiff: bytes | None) -> bytes:
    """A minimal HEIC container: ftyp, meta (hdlr, pitm, iinf, iloc, iprp) and mdat."""
    ftyp = box(b"ftyp", b"heic" + b"\x00\x00\x00\x00" + b"mif1heic")
    hevc = b"\x00\x00\x00\x10" + b"\x26\x01" * 8  # filler, not a decodable HEVC stream
    payload = b"" if exif_tiff is None else struct.pack(">I", 0) + exif_tiff
    items = [(1, b"hvc1", hevc)] + ([(2, b"Exif", payload)] if exif_tiff is not None else [])

    def meta(mdat_start: int) -> bytes:
        hdlr = full(b"hdlr", b"\x00" * 4 + b"pict" + b"\x00" * 12 + b"\x00")
        pitm = full(b"pitm", struct.pack(">H", 1))
        infe = b"".join(
            full(b"infe", struct.pack(">HH", i, 0) + t + b"\x00", 2) for i, t, _ in items
        )
        iinf = full(b"iinf", struct.pack(">H", len(items)) + infe)
        body, at = b"\x44\x00" + struct.pack(">H", len(items)), mdat_start
        for i, _, data in items:
            body += struct.pack(">HHHII", i, 0, 1, at, len(data))
            at += len(data)
        iloc = full(b"iloc", body)
        props = full(b"ispe", struct.pack(">II", width, height))
        assoc = [0x81]
        if irot is not None:
            props += box(b"irot", bytes([irot]))
            assoc.append(0x82)
        ipco = box(b"ipco", props)
        ipma = full(b"ipma", struct.pack(">IHB", 1, 1, len(assoc)) + bytes(assoc))
        return full(b"meta", hdlr + pitm + iinf + iloc + box(b"iprp", ipco + ipma))[4:]

    # `full` prefixes version/flags; meta's own FullBox header is rebuilt here.
    probe = box(b"meta", b"\x00\x00\x00\x00" + meta(0)[8:])
    start = len(ftyp) + len(probe) + 8
    m = box(b"meta", b"\x00\x00\x00\x00" + meta(start)[8:])
    assert len(m) == len(probe)
    return ftyp + m + box(b"mdat", b"".join(d for _, _, d in items))


def tiff_with_loop() -> bytes:
    """A TIFF whose second IFD points back at the first."""
    raw = bytearray(tiff(marker_image(8, 8)))
    first = struct.unpack("<I", raw[4:8])[0]
    n = struct.unpack("<H", raw[first : first + 2])[0]
    raw[first + 2 + 12 * n : first + 6 + 12 * n] = struct.pack("<I", first)
    return bytes(raw)


def matrix() -> dict[str, tuple[bytes, dict[str, Any]]]:
    out: dict[str, tuple[bytes, dict[str, Any]]] = {}

    def add(name: str, data: bytes, **expect: Any) -> None:
        out[name] = (data, expect)

    m = marker_image()
    when = exif_bytes(None, "2026:03:12 21:40:12", "+01:00")
    add(
        "jpeg-minimal.jpg",
        jpeg(marker_image(8, 6)),
        reader="image_jpeg",
        width=8,
        height=6,
        preview="ready",
    )
    add(
        "jpeg-progressive.jpg",
        jpeg(m, progressive=True),
        reader="image_jpeg",
        width=48,
        height=24,
        preview="ready",
        codec="progressive_dct",
    )
    add(
        "jpeg-capture-time.jpg",
        jpeg(m, exif=when),
        reader="image_jpeg",
        width=48,
        height=24,
        preview="ready",
        capture_time="2026-03-12T21:40:12",
        offset="+01:00",
    )
    for o in range(1, 9):
        add(
            f"jpeg-orientation-{o}.jpg",
            jpeg(m, exif=exif_bytes(o)),
            reader="image_jpeg",
            width=48,
            height=24,
            preview="ready",
            orientation=o,
        )
    add(
        "jpeg-cmyk.jpg",
        jpeg(m.convert("CMYK")),
        reader="image_jpeg",
        width=48,
        height=24,
        preview="ready",
    )
    noise = Image.fromarray(
        np.random.default_rng(7).integers(0, 255, (128, 256, 3), dtype=np.uint8)
    )
    good = jpeg(noise)
    sos = good.index(b"\xff\xda")
    add(
        "jpeg-truncated.jpg",
        good[: sos + (len(good) - sos) // 2],
        reader="image_jpeg",
        width=256,
        height=128,
        preview="unavailable",
        reason="corrupt",
    )
    add(
        "jpeg-no-frame.jpg",
        b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9",
        reader="image_jpeg",
        intake="failed",
    )
    add(
        "webp-lossy.webp",
        webp(m, quality=80),
        reader="image_webp",
        width=48,
        height=24,
        preview="ready",
        codec="vp8",
    )
    rgba = m.convert("RGBA")
    add(
        "webp-lossless-alpha.webp",
        webp(rgba, lossless=True),
        reader="image_webp",
        width=48,
        height=24,
        preview="ready",
    )
    add(
        "webp-orientation-3.webp",
        webp(m, quality=80, exif=exif_bytes(3)),
        reader="image_webp",
        width=48,
        height=24,
        preview="ready",
        orientation=3,
    )
    frames = [marker_image(16, 16), marker_image(16, 16).transpose(Image.Transpose.ROTATE_90)]
    add(
        "webp-animated.webp",
        webp(frames[0], save_all=True, append_images=frames[1:], duration=100),
        reader="image_webp",
        width=16,
        height=16,
        preview="unavailable",
        reason="animated_unsupported",
    )
    w = webp(m, quality=80)
    add("webp-truncated.webp", w[: len(w) // 2], reader="image_webp", intake="failed")
    add(
        "tiff-lzw.tif",
        tiff(m, compression="tiff_lzw"),
        reader="image_tiff",
        width=48,
        height=24,
        preview="ready",
        pages=1,
        codec="lzw",
    )
    pages = [marker_image(48, 24), marker_image(30, 40), marker_image(64, 16)]
    add(
        "tiff-three-pages.tif",
        tiff(pages[0], save_all=True, append_images=pages[1:]),
        reader="image_tiff",
        width=48,
        height=24,
        preview="ready",
        pages=3,
        page_sizes=[[48, 24], [30, 40], [64, 16]],
    )
    add(
        "tiff-orientation-8.tif",
        tiff(m, tiffinfo={274: 8}),
        reader="image_tiff",
        width=48,
        height=24,
        preview="ready",
        orientation=8,
        pages=1,
    )
    g16 = Image.fromarray(np.arange(24 * 48, dtype=np.uint16).reshape(24, 48) * 50)
    add(
        "tiff-gray16.tif",
        tiff(g16),
        reader="image_tiff",
        width=48,
        height=24,
        preview="ready",
        pages=1,
    )
    fl = Image.fromarray(np.ones((24, 48), dtype=np.float32))
    add(
        "tiff-float.tif",
        tiff(fl),
        reader="image_tiff",
        width=48,
        height=24,
        preview="unavailable",
        reason="mode_unsupported",
        pages=1,
    )
    add("tiff-ifd-loop.tif", tiff_with_loop(), reader="image_tiff", intake="failed")
    add(
        "tiff-big.tif",
        b"II+\x00\x08\x00\x00\x00" + b"\x10\x00\x00\x00\x00\x00\x00\x00" + b"\x00" * 16,
        reader="unsupported",
        reason="bigtiff_unsupported",
    )
    ex = exif_bytes(None, "2026:03:12 21:41:00", None)[6:]
    add(
        "heic-rotated.heic",
        heic(64, 32, 3, ex),
        reader="image_heic",
        width=64,
        height=32,
        preview="unavailable",
        reason="codec_unavailable",
        orientation=6,
        capture_time="2026-03-12T21:41:00",
    )
    h = heic(64, 32, None, None)
    add("heic-truncated.heic", h[: len(h) - 30], reader="image_heic", intake="failed")
    return out


def write_matrix() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    ledger = []
    for name, (data, expect) in matrix().items():
        (OUT / name).write_bytes(data)
        ledger.append(
            {
                "file": name,
                "sha256": hashlib.sha256(data).hexdigest(),
                "n_bytes": len(data),
                **expect,
            }
        )
    doc = {
        "fixture_version": "ff02-images-v1",
        "synthetic_only": True,
        "generator": "scripts/ff02_image_fixtures.py",
        "files": ledger,
    }
    (OUT / "ledger.json").write_text(
        json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8"
    )


def batch_photo(i: int) -> tuple[str, bytes]:
    """Photo `i` of a synthetic batch: JPEG, WebP or TIFF by index, 64x48, with a capture time."""
    a = np.zeros((48, 64, 3), dtype=np.uint8)
    a[:, :] = ((i * 37) % 256, (i * 91) % 256, (i * 53) % 256)
    a[: 8 + i % 32, : 8 + i % 48] = RED
    im = Image.fromarray(a, "RGB")
    minute = i % (60 * 24)
    exif = exif_bytes(
        1 + i % 8, f"2026:03:{1 + i // 1440:02d} {minute // 60:02d}:{minute % 60:02d}:00", "+00:00"
    )
    kind = i % 10
    if kind < 7:
        return f"photo-{i:05d}.jpg", jpeg(im, exif=exif)
    if kind < 9:
        return f"photo-{i:05d}.webp", webp(im, quality=70, exif=exif)
    # A TIFF's tags are its own IFD0 (no capture time written here: libtiff refuses the EXIF IFD).
    return f"photo-{i:05d}.tif", tiff(im, compression="tiff_lzw", tiffinfo={274: 1 + i % 8})


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--batch", type=int, default=0)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    if not args.batch:
        write_matrix()
        return 0
    if args.out is None:
        raise SystemExit("--batch needs --out")
    args.out.mkdir(parents=True, exist_ok=True)
    for i in range(args.batch):
        name, data = batch_photo(i)
        (args.out / name).write_bytes(data)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
