"""BT04 UI fixture: a rendered floor plane seen obliquely (SYNTHETIC ONLY, deterministic).

    uv run python scripts/make_plane_measure.py
    # -> tests/fixtures/synthetic_only/plane_measure/

- `E1-floor-plane.png`  800 x 600 1-bit PNG (stored deflate blocks): an 8 x 6 checkerboard of
                        100 mm squares on the plane Z = 0, seen by a known pinhole camera.
- `expected.json`       the camera, and for the UI spec: control points (checker corners: true
                        pixel position rounded to the grid, known plane coordinates in mm), one
                        measurement, one held-out check length, and the true lengths.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
from textstyle_core.photogrammetry_sim import Camera, on_plane, png_1bit, render_checkerboard

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures" / "synthetic_only" / "plane_measure"
PNG = "E1-floor-plane.png"
SQUARE, COLS, ROWS = 100.0, 8, 6
CAM = Camera(800, 600, 700.0, (400.0, -450.0, 600.0), (400.0, 300.0, 0.0), (0.0, 0.0, 1.0))
CONTROLS = [(0, 0), (800, 0), (800, 600), (0, 600), (400, 0), (400, 600)]
MEASURE = ((100, 200), (700, 200))
CHECK = ((200, 400), (600, 500))


def _px(xy: tuple[float, float]) -> dict[str, int]:
    u, v = CAM.project(on_plane(np.array([xy], dtype=np.float64)))[0]
    return {"x": round(float(u)), "y": round(float(v))}


def _len(ab: tuple[tuple[float, float], tuple[float, float]]) -> float:
    return float(np.hypot(ab[1][0] - ab[0][0], ab[1][1] - ab[0][1]))


def build() -> tuple[bytes, dict[str, Any]]:
    png = png_1bit(render_checkerboard(CAM, SQUARE, COLS, ROWS))
    expected: dict[str, Any] = {
        "synthetic_only": True,
        "image": {"filename": PNG, "width": CAM.width, "height": CAM.height},
        "sha256": hashlib.sha256(png).hexdigest(),
        "unit": "mm",
        "camera": {
            "focal_px": CAM.focal_px,
            "centre": list(CAM.centre),
            "target": list(CAM.target),
            "up_hint": list(CAM.up_hint),
        },
        "controls": [
            {"point_id": f"c{i + 1}", "at": _px(xy), "x": float(xy[0]), "y": float(xy[1])}
            for i, xy in enumerate(CONTROLS)
        ],
        "measurement": {
            "start": _px(MEASURE[0]),
            "end": _px(MEASURE[1]),
            "true_length": _len(MEASURE),
        },
        "check": {"start": _px(CHECK[0]), "end": _px(CHECK[1]), "known_length": _len(CHECK)},
    }
    return png, expected


def main() -> None:
    png, expected = build()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / PNG).write_bytes(png)
    (OUT / "expected.json").write_text(json.dumps(expected, indent=2) + "\n", encoding="utf-8")
    print(OUT)


if __name__ == "__main__":
    main()
