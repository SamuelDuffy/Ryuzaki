"""RP10 pure parts: span and cell redaction, the value matcher, pixel coverage and the PNG
rewrite. Synthetic inputs only."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

import pytest
from textstyle_core.ingest.image_preview import PNG_SIGNATURE, PreviewError
from textstyle_core.ingest.image_redact import (
    _decode,
    check_regions,
    chunk_types,
    contains,
    coverage,
    meets,
    n_pixels,
    redact_png,
    union,
)
from textstyle_core.redaction import (
    PLACEHOLDER,
    SpanError,
    checked_values,
    count_in_bytes,
    count_values,
    redact_cells,
    redact_spans,
)

E7 = Path(__file__).resolve().parent / "fixtures/synthetic_only/harbour_mixed/E7-gate-camera.png"


def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def _rgb(w: int, h: int, value: int = 200, extra: bytes = b"") -> bytes:
    raw = (b"\x00" + bytes([value]) * (3 * w)) * h
    return (
        PNG_SIGNATURE
        + _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + extra
        + _chunk(b"IDAT", zlib.compress(raw))
        + _chunk(b"IEND", b"")
    )


# -- text ---------------------------------------------------------------------------------------


def test_spans_are_utf16_merged_and_replaced_by_a_fixed_token() -> None:
    text = "a\U0001f600 secret here, secret"  # one astral character: 2 UTF-16 units
    start = text.index("secret") + 1  # +1: the emoji is two units
    out, values = redact_spans(text, [(start, start + 6), (start + 3, start + 10)])
    assert values == ["secret her"]
    assert out == "a\U0001f600 " + PLACEHOLDER + "e, secret"
    # A span inside the surrogate pair, or past the end, is refused.
    with pytest.raises(SpanError):
        redact_spans(text, [(2, 4)])
    with pytest.raises(SpanError):
        redact_spans(text, [(0, 999)])


def test_cells_by_column_name() -> None:
    cells, values = redact_cells(["id", "badge", "note"], ["1", "B-1", "x"], ["badge"])
    assert cells == ["1", PLACEHOLDER, "x"] and values == ["B-1"]


def test_value_matching_is_case_and_space_insensitive_and_ignores_the_placeholder() -> None:
    values = checked_values(["Skerrin  Berth", " ", "red"])
    assert values == ["red", "skerrin berth"]
    assert count_values("at SKERRIN\nberth", values) == 1
    assert count_values(f"only {PLACEHOLDER} here", values) == 0
    assert count_in_bytes(b"...SKERRIN BERTH...", values) == 1


# -- pixels -------------------------------------------------------------------------------------


def test_coverage_of_an_axis_aligned_box_is_exact() -> None:
    box = [(20, 20), (110, 20), (110, 44), (20, 44)]
    rows = coverage(box, 320, 240)
    assert sorted(rows) == list(range(20, 44))
    assert all(r == [(20, 110)] for r in rows.values())
    assert n_pixels(rows) == 90 * 24


def test_coverage_includes_every_pixel_a_slanted_edge_touches() -> None:
    tri = [(0, 0), (10, 0), (0, 10)]
    rows = coverage(tri, 20, 20)
    # Row 0 spans x in (0, 10); row 9 meets the hypotenuse between x=0 and x=1.
    assert rows[0] == [(0, 10)] and rows[9] == [(0, 1)]
    # Every pixel whose centre is inside is covered (superset of the centre rule).
    for y in range(10):
        for x in range(10):
            if x + 0.5 + y + 0.5 < 10:
                assert any(a <= x < b for a, b in rows[y])


def test_contains_and_meets() -> None:
    a = coverage([(0, 0), (10, 0), (10, 10), (0, 10)], 20, 20)
    b = coverage([(2, 2), (5, 2), (5, 5), (2, 5)], 20, 20)
    c = coverage([(8, 8), (15, 8), (15, 15), (8, 15)], 20, 20)
    assert contains(a, b) and not contains(a, c) and meets(a, c)
    assert not meets(b, coverage([(12, 12), (14, 12), (14, 14)], 20, 20))
    assert n_pixels(union([a, b])) == 100


def test_redact_png_overwrites_regions_and_drops_metadata() -> None:
    text = _chunk(b"tEXt", b"Comment\x00secret")
    png = _rgb(30, 20, extra=text)
    assert "tEXt" in chunk_types(png)
    box = [(5, 5), (15, 5), (15, 12), (5, 12)]
    out = redact_png(png, [box])
    assert chunk_types(out) == ["IHDR", "IDAT", "IEND"] and b"secret" not in out
    assert check_regions(out, [box]) == (70, 0)
    w, h, _, rows = _decode(out)
    assert (w, h) == (30, 20)
    assert rows[5][15 * 3] == 200 and rows[4][5 * 3] == 200  # just outside: unchanged
    assert redact_png(png, [box]) == out  # deterministic


def test_pixel_check_finds_an_unredacted_region() -> None:
    png = _rgb(30, 20)
    box = [(5, 5), (15, 5), (15, 12), (5, 12)]
    n, bad = check_regions(png, [box])
    assert n == bad == 70


def test_fixture_image_redaction_keeps_size_and_drops_exif() -> None:
    data = E7.read_bytes()
    assert "eXIf" in chunk_types(data)
    out = redact_png(data, [[(20, 20), (110, 20), (110, 44), (20, 44)]])
    assert chunk_types(out) == ["IHDR", "IDAT", "IEND"]
    assert check_regions(out, [[(20, 20), (110, 20), (110, 44), (20, 44)]])[1] == 0
    assert _decode(out)[:2] == (320, 240)


def test_unsupported_image_is_refused_with_a_code() -> None:
    with pytest.raises(PreviewError):
        redact_png(b"not a png", [[(0, 0), (1, 0), (0, 1)]])
