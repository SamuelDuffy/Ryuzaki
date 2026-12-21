"""BT06 footwear review fixtures (SYNTHETIC ONLY, deterministic).

    uv run python scripts/make_footwear.py
    # -> tests/fixtures/synthetic_only/footwear/

Planted tread maps, not footwear. An outsole is an ellipse in millimetres (100 x 280 mm) filled
with a design's repeating bars; each physical-shoe analog adds its own seeded wear marks. Every
image is an 8-bit grayscale PNG (an RGB one for the format copy) with stored deflate blocks, so
the bytes do not depend on the zlib build, and only arithmetic and square roots are used.

- `E1-questioned-partial.png`  shoe S1 (design A) seen through a known similarity transform of
                               the reference frame (scale 0.8, rotation atan2(0.28, 0.96)),
                               toe half only, with its own 100 mm scale bar;
- `E2-reference-S1.png`        test impression of S1 (design A, size 10) with a scale bar;
- `E3-reference-S1-copy.png`   the same pixels as E2, re-encoded as RGB (a format copy);
- `E4-reference-S2.png`        test impression of S2 (design B, size 9) with a scale bar;
- `E5-questioned-blurred.png`  a design-B impression, box-blurred and low contrast, no scale.
- `expected.json`              sizes, the true transform, the scale-bar endpoints, landmark
                               point pairs (wear-mark centres in both images) and the gallery.
"""

from __future__ import annotations

import hashlib
import json
import struct
import zlib
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures" / "synthetic_only" / "footwear"
W, H = 240, 400
PPMM = 1.3
OFFSET = (W / 2 - 50 * PPMM, 18.0)
"""Reference pixel of the outsole frame's origin (u = 0 mm, v = 0 mm)."""
SIM = (0.768, 0.224, 40.0, 20.0)
"""Reference px -> questioned px: x' = a x - b y + e, y' = b x + a y + f (a = 0.8 * 0.96)."""
INK, PAPER = 50, 220
MARKS = {"S1": [(30.0, 40.0), (68.0, 70.0), (42.0, 110.0), (60.0, 30.0), (50.0, 200.0)],
         "S2": [(35.0, 60.0), (65.0, 120.0), (45.0, 230.0)]}  # fmt: skip
"""Wear-mark centres in outsole mm (u across, v toe to heel), radius 3 mm."""


def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def png(img: NDArray[np.uint8]) -> bytes:
    """8-bit grayscale (2-D) or RGB (3-D) PNG with stored deflate blocks."""
    h, w = img.shape[:2]
    colour = 2 if img.ndim == 3 else 0
    raw = b"".join(b"\x00" + img[y].tobytes() for y in range(h))
    return b"".join(
        [
            b"\x89PNG\r\n\x1a\n",
            _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, colour, 0, 0, 0)),
            _chunk(b"IDAT", zlib.compress(raw, 0)),
            _chunk(b"IEND", b""),
        ]
    )


def tread(
    u: NDArray[np.float64], v: NDArray[np.float64], design: str, shoe: str
) -> NDArray[np.bool_]:
    """Ink at outsole coordinates (mm)."""
    inside = ((u - 50) / 50) ** 2 + ((v - 140) / 140) ** 2 <= 1
    bars = (
        np.mod(u + v * 0.5, 8.0) < 3.5
        if design == "A"
        else np.mod(np.abs(u - 50) * 0.8 + v, 9.0) < 4.0
    )
    for cu, cv in MARKS[shoe]:
        bars ^= (u - cu) ** 2 + (v - cv) ** 2 <= 9.0
    return np.asarray(inside & bars)


def _ref_mm(
    x: NDArray[np.float64], y: NDArray[np.float64]
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    return (x - OFFSET[0]) / PPMM, (y - OFFSET[1]) / PPMM


def _to_ref(
    x: NDArray[np.float64], y: NDArray[np.float64]
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Questioned px -> reference px (the inverse similarity)."""
    a, b, e, f = SIM
    det = a * a + b * b
    dx, dy = x - e, y - f
    return (a * dx + b * dy) / det, (-b * dx + a * dy) / det


def _grid() -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    y, x = np.indices((H, W), dtype=np.float64)
    return x + 0.5, y + 0.5


def _scale_bar(img: NDArray[np.uint8], x0: int, y0: int, ppmm: float) -> dict[str, Any]:
    """A 100 mm bar with 10 mm ticks; returns its end points (pixel grid)."""
    n = round(100 * ppmm)
    img[y0 : y0 + 3, x0 : x0 + n + 1] = INK
    for k in range(11):
        x = x0 + round(10 * k * ppmm)
        img[y0 - (6 if k % 5 == 0 else 3) : y0, x] = INK
    return {"start": {"x": x0, "y": y0 + 1}, "end": {"x": x0 + n, "y": y0 + 1}, "length_mm": 100.0}


def _noise(img: NDArray[np.uint8], seed: int, amp: int) -> NDArray[np.uint8]:
    rng = np.random.default_rng(seed)
    out = img.astype(np.int64) + rng.integers(-amp, amp + 1, img.shape)
    return np.asarray(np.clip(out, 0, 255), dtype=np.uint8)


def _paint(ink: NDArray[np.bool_]) -> NDArray[np.uint8]:
    return np.where(ink, INK, PAPER).astype(np.uint8)


def reference(design: str, shoe: str, seed: int) -> tuple[NDArray[np.uint8], dict[str, Any]]:
    u, v = _ref_mm(*_grid())
    img = _noise(_paint(tread(u, v, design, shoe)), seed, 6)
    return img, _scale_bar(img, 10, H - 8, PPMM)


def questioned() -> tuple[NDArray[np.uint8], dict[str, Any]]:
    u, v = _ref_mm(*_to_ref(*_grid()))
    ink = tread(u, v, "A", "S1") & (v < 150)
    img = _noise(_paint(ink), 11, 10)
    return img, _scale_bar(img, 120, H - 8, PPMM * 0.8)


def blurred() -> NDArray[np.uint8]:
    u, v = _ref_mm(*_grid())
    ink = tread(u, v, "B", "S2") & (v > 60)
    base = np.where(ink, 150, 185).astype(np.int64)
    k = 7
    pad = np.pad(base, k // 2, mode="edge")
    acc = np.zeros_like(base)
    for dy in range(k):
        for dx in range(k):
            acc += pad[dy : dy + H, dx : dx + W]
    return _noise((acc // (k * k)).astype(np.uint8), 13, 2)


def _ref_px(u: float, v: float) -> tuple[float, float]:
    return OFFSET[0] + u * PPMM, OFFSET[1] + v * PPMM


def _q_px(x: float, y: float) -> tuple[float, float]:
    a, b, e, f = SIM
    return a * x - b * y + e, b * x + a * y + f


def build() -> tuple[dict[str, bytes], dict[str, Any]]:
    e1, e1_scale = questioned()
    e2, e2_scale = reference("A", "S1", 21)
    e4, e4_scale = reference("B", "S2", 41)
    files = {
        "E1-questioned-partial.png": png(e1),
        "E2-reference-S1.png": png(e2),
        "E3-reference-S1-copy.png": png(np.repeat(e2[..., None], 3, axis=2)),
        "E4-reference-S2.png": png(e4),
        "E5-questioned-blurred.png": png(blurred()),
    }
    pairs = []
    for i, (cu, cv) in enumerate(m for m in MARKS["S1"] if m[1] < 150):
        rx, ry = _ref_px(cu, cv)
        qx, qy = _q_px(rx, ry)
        pairs.append(
            {
                "pair_id": f"p{i + 1}",
                "reference": {"x": round(rx), "y": round(ry)},
                "questioned": {"x": round(qx), "y": round(qy)},
            }
        )
    a, b, e, f = SIM
    expected: dict[str, Any] = {
        "synthetic_only": True,
        "width": W,
        "height": H,
        "files": {
            name: {"sha256": hashlib.sha256(data).hexdigest(), "file_id": name.split("-")[0]}
            for name, data in files.items()
        },
        "transform": {
            "matrix": [a, b, -b, a, e, f],
            "scale": 0.8,
            "maps": "reference px -> questioned px",
        },
        "scales": {"E1": e1_scale, "E2": e2_scale, "E4": e4_scale},
        "impression_region": {"E1": {"x0": 20, "y0": 30, "x1": 200, "y1": 240}},
        "pairs": pairs,
        "gallery": {
            "E2": {"physical_shoe": "S1", "design": "A", "size": "10"},
            "E4": {"physical_shoe": "S2", "design": "B", "size": "9"},
        },
        "copies": {"E3": "E2"},
    }
    return files, expected


def main() -> None:
    files, expected = build()
    OUT.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (OUT / name).write_bytes(data)
    (OUT / "expected.json").write_text(json.dumps(expected, indent=2) + "\n")
    print(f"wrote {len(files)} images to {OUT}")


if __name__ == "__main__":
    main()
