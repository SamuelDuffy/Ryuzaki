"""FF02: JPEG, WebP, TIFF and HEIC header readers and the Pillow previewer, on the synthetic
matrix (tests/fixtures/synthetic_only/ff02_images, ledger.json). Synthetic only."""

from __future__ import annotations

import contextlib
import io
import json
import struct
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image
from ryuzaki_core.ingest import artifact_readers as ar
from ryuzaki_core.ingest.image_formats import (
    EXIF_DISPLAY,
    TIFF_MAX_PAGES,
    ImageHeaderError,
    _heif_orientation,
    read_header,
    sniff,
)
from ryuzaki_core.ingest.image_preview import PreviewError
from ryuzaki_core.ingest.image_render import (
    RASTER_MAX_PIXELS,
    decoder_support,
    render_preview,
)

ROOT = Path(__file__).resolve().parents[1]
MATRIX = ROOT / "tests" / "fixtures" / "synthetic_only" / "ff02_images"
LEDGER: list[dict[str, Any]] = json.loads((MATRIX / "ledger.json").read_text())["files"]


def _data(name: str) -> bytes:
    return (MATRIX / name).read_bytes()


def _readable() -> list[dict[str, Any]]:
    return [e for e in LEDGER if e.get("intake") != "failed" and e["reader"] != "unsupported"]


def _render(e: dict[str, Any], page: int = 0, max_side: int = 256) -> Any:
    data = _data(e["file"])
    got = ar.read(ar.READERS[e["reader"]], data, None)
    facts = ar.image_facts(e["reader"], got.header, got.image)
    assert got.header is not None and facts is not None
    return render_preview(got.header, data, page, max_side, facts.orientation)


def test_fixture_hashes_match_the_ledger() -> None:
    import hashlib

    for e in LEDGER:
        assert hashlib.sha256(_data(e["file"])).hexdigest() == e["sha256"], e["file"]


@pytest.mark.parametrize("e", LEDGER, ids=lambda e: e["file"])
def test_detected_reader_and_header(e: dict[str, Any]) -> None:
    data = _data(e["file"])
    reader = ar.detect_reader(data)
    assert reader.name == e["reader"]
    if e.get("intake") == "failed":
        with pytest.raises(ar.ArtifactReadError):
            ar.read(reader, data, None)
        return
    got = ar.read(reader, data, None)
    if reader.name == "unsupported":
        assert got.header is None
        return
    assert got.dimensions is not None
    assert (got.dimensions.width, got.dimensions.height) == (e["width"], e["height"])
    facts = ar.image_facts(reader.name, got.header, got.image)
    assert facts is not None
    if "orientation" in e:
        assert facts.orientation == e["orientation"]
    if "pages" in e:
        assert facts.n_pages == e["pages"]
    if "page_sizes" in e:
        assert [[p.width, p.height] for p in facts.pages] == e["page_sizes"]
    if "codec" in e:
        assert facts.codec == e["codec"]
    if "capture_time" in e:
        assert got.image is not None and got.image.time.time is not None
        assert got.image.time.time.wall.isoformat() == e["capture_time"]
        assert got.image.time.time.offset == e.get("offset")


@pytest.mark.parametrize("e", _readable(), ids=lambda e: e["file"])
def test_preview_status_matches_the_ledger(e: dict[str, Any]) -> None:
    if e["preview"] == "ready":
        r = _render(e)
        assert r.preview.png.startswith(b"\x89PNG")
        assert _render(e).preview.png == r.preview.png  # deterministic
    else:
        with pytest.raises(PreviewError) as err:
            _render(e)
        assert err.value.code == e["reason"]


def _quadrants(png: bytes) -> np.ndarray[Any, Any]:
    """The 2x2 grid of which quadrants are red (the marker), from a decoded preview."""
    a = np.asarray(Image.open(io.BytesIO(png)).convert("RGB")).astype(int)
    h, w = a.shape[:2]
    out = np.zeros((2, 2), dtype=int)
    for i in range(2):
        for j in range(2):
            px = a[(2 * i + 1) * h // 4, (2 * j + 1) * w // 4]
            out[i, j] = int(px[0] > 150 and px[2] < 120)
    return out


@pytest.mark.parametrize("o", range(1, 9))
def test_jpeg_orientation_is_applied_to_the_preview_only(o: int) -> None:
    e = next(x for x in LEDGER if x["file"] == f"jpeg-orientation-{o}.jpg")
    r = _render(e)
    assert r.orientation_applied == o
    # Stored: red top-left quadrant. The preview shows what EXIF orientation `o` says.
    stored = np.array([[1, 0], [0, 0]])
    assert (_quadrants(r.preview.png) == EXIF_DISPLAY[o](stored)).all()
    swapped = o in (5, 6, 7, 8)
    assert (r.preview.width, r.preview.height) == ((24, 48) if swapped else (48, 24))
    # The original grid is unchanged: source size is the stored grid.
    assert (r.preview.source_width, r.preview.source_height) == (48, 24)


@pytest.mark.parametrize(
    ("name", "o"), [("tiff-orientation-8.tif", 8), ("webp-orientation-3.webp", 3)]
)
def test_tiff_and_webp_orientation(name: str, o: int) -> None:
    r = _render(next(x for x in LEDGER if x["file"] == name))
    assert r.orientation_applied == o
    assert (_quadrants(r.preview.png) == EXIF_DISPLAY[o](np.array([[1, 0], [0, 0]]))).all()


def test_tiff_pages_render_from_their_own_page() -> None:
    e = next(x for x in LEDGER if x["file"] == "tiff-three-pages.tif")
    sizes = [(_render(e, p).preview.width, _render(e, p).preview.height) for p in range(3)]
    assert sizes == [tuple(s) for s in e["page_sizes"]]
    with pytest.raises(PreviewError):
        _render(e, 3)


def test_view_size_and_large_photo_uses_draft() -> None:
    big = Image.fromarray(np.full((3000, 4000, 3), 90, dtype=np.uint8))
    buf = io.BytesIO()
    big.save(buf, format="JPEG", quality=80)
    data = buf.getvalue()
    got = ar.read(ar.READERS["image_jpeg"], data, None)
    assert got.header is not None
    r = render_preview(got.header, data, 0, 1600, None)
    assert (r.preview.width, r.preview.height) == (1600, 1200)
    t = render_preview(got.header, data, 0, 256, None)
    assert (t.preview.width, t.preview.height) == (256, 192)


def test_bounds_refuse_before_decoding() -> None:
    # A JPEG header claiming 20,000 x 20,000 with no scan data behind it.
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 17, 8, 20_000, 20_000, 3) + b"\x01\x22\x00" * 3
    data = b"\xff\xd8" + sof + b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00"
    header = read_header("jpeg", data)
    assert header.width * header.height > RASTER_MAX_PIXELS
    with pytest.raises(PreviewError) as err:
        render_preview(header, data, 0, 256, None)
    assert err.value.code == "pixels_exceeded"


@pytest.mark.parametrize("e", _readable(), ids=lambda e: e["file"])
def test_every_truncation_fails_closed(e: dict[str, Any]) -> None:
    data = _data(e["file"])
    fmt = sniff(data)
    assert fmt is not None
    for cut in range(0, len(data), max(1, len(data) // 97)):
        with contextlib.suppress(ImageHeaderError):
            read_header(fmt, data[:cut])


def test_tiff_page_limit_and_loop() -> None:
    page = Image.fromarray(np.zeros((2, 2), dtype=np.uint8))
    buf = io.BytesIO()
    page.save(buf, format="TIFF", save_all=True, append_images=[page] * TIFF_MAX_PAGES)
    with pytest.raises(ImageHeaderError) as err:
        read_header("tiff", buf.getvalue())
    assert err.value.code == "too_many_pages"
    with pytest.raises(ImageHeaderError):
        read_header("tiff", _data("tiff-ifd-loop.tif"))


def test_heif_transforms_map_to_exif_values() -> None:
    assert _heif_orientation(0, None) == 1
    assert _heif_orientation(3, None) == 6  # 270 degrees anticlockwise = 90 clockwise
    assert _heif_orientation(1, None) == 8
    assert _heif_orientation(0, (0,)) == 2
    assert _heif_orientation(0, (1,)) == 4


def test_heic_and_avif_sniffing() -> None:
    assert sniff(_data("heic-rotated.heic")) == "heic"
    avif = struct.pack(">I", 24) + b"ftypavif" + b"\x00\x00\x00\x00" + b"avifmif1"
    assert sniff(avif) is None
    mp4 = struct.pack(">I", 20) + b"ftypisom" + b"\x00\x00\x00\x00" + b"mp41"
    assert sniff(mp4) is None


def test_host_support_names_decoders_and_gaps() -> None:
    assert decoder_support("heic").available is False
    assert decoder_support("heic").reason == "codec_unavailable"
    for fmt in ("jpeg", "webp", "tiff"):
        s = decoder_support(fmt)
        assert s.available and s.decoder is not None and s.decoder.startswith("pillow ")


def test_png_reader_is_unchanged_and_reads_orientation() -> None:
    from ryuzaki_core.ingest.image_metadata import read_image_metadata

    m = read_image_metadata(b"not a png")
    assert m.orientation_status == "unreadable"
    assert ar.READERS["image_png"].version == "2"
