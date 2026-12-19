"""ER03 fixture: three views of one floor plane for the fragility report (SYNTHETIC ONLY).

    uv run python scripts/make_fragility_case.py
    # -> tests/fixtures/synthetic_only/fragility/

- `E1-frontal.png`, `E2-oblique.png`, `E3-side.png`: 800 x 600 1-bit PNGs (stored deflate
  blocks, stable bytes) of an 8 x 6 checkerboard of 100 mm squares on the plane Z = 0, each
  seen by a known pinhole camera (E1 near-frontal from above, E2 oblique from the front, E3
  oblique from the side).
- `expected.json`: the cameras, the true length, and two fragility plans written against
  exhibit ids (the image refs are filled in from the case manifest after upload):
  - `driven_by_one_view`: E1 is declared with a tight 0.5 px placement uncertainty but its end
    point is marked 8 px to the right of the true corner; E2 and E3 are declared at 2 px. E1
    dominates the inverse-variance combination, so excluding E1 must move the combined length
    beyond the 5 mm tolerance and name E1.
  - `stable`: the same three views with every point at its true (rounded) pixel and 1 px
    placement; no declared perturbation may move the length beyond 5 mm.
  Both plans declare the same perturbations: exclude each view; exclude control c5 (an edge
  midpoint, so the controlled region is unchanged) of each view; placement uncertainty of 1 px
  and of 4 px in every view; and 4 px in one view at a time.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
from textstyle_core.photogrammetry_sim import Camera, on_plane, png_1bit, render_checkerboard

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures" / "synthetic_only" / "fragility"
SQUARE, COLS, ROWS = 100.0, 8, 6
CAMS: dict[str, tuple[str, Camera]] = {
    "E1": (
        "E1-frontal.png",
        Camera(800, 600, 700.0, (400.0, 300.0, 800.0), (400.0, 300.0, 0.0), (0.0, 1.0, 0.0)),
    ),
    "E2": (
        "E2-oblique.png",
        Camera(800, 600, 700.0, (400.0, -450.0, 600.0), (400.0, 300.0, 0.0), (0.0, 0.0, 1.0)),
    ),
    "E3": (
        "E3-side.png",
        Camera(800, 600, 700.0, (1250.0, 300.0, 650.0), (400.0, 300.0, 0.0), (0.0, 0.0, 1.0)),
    ),
}
CONTROLS = [(0, 0), (800, 0), (800, 600), (0, 600), (400, 0), (400, 600)]
MEASURE = ((100.0, 200.0), (700.0, 200.0))
TOLERANCE_MM = 5.0
E1_END_OFFSET_PX = 8


def _px(cam: Camera, xy: tuple[float, float]) -> dict[str, int]:
    u, v = cam.project(on_plane(np.array([xy], dtype=np.float64)))[0]
    return {"x": round(float(u)), "y": round(float(v))}


def _declaration(cam: Camera, sigma: float, end_offset: int) -> dict[str, Any]:
    end = _px(cam, MEASURE[1])
    return {
        "unit": "mm",
        "placement_sigma_px": sigma,
        "control_sigma": 0.5,
        "controls": [
            {"point_id": f"c{i + 1}", "at": _px(cam, xy), "x": float(xy[0]), "y": float(xy[1])}
            for i, xy in enumerate(CONTROLS)
        ],
        "measurements": [
            {
                "measurement_id": "m1",
                "start": _px(cam, MEASURE[0]),
                "end": {"x": end["x"] + end_offset, "y": end["y"]},
                "membership": "on_plane",
            }
        ],
    }


PERTURBATIONS: list[dict[str, Any]] = [
    *({"kind": "exclude_exhibit", "file_id": f} for f in CAMS),
    *({"kind": "exclude_control", "file_id": f, "point_id": "c5"} for f in CAMS),
    {"kind": "placement_sigma", "value_px": 1.0},
    {"kind": "placement_sigma", "value_px": 4.0},
    *({"kind": "placement_sigma", "value_px": 4.0, "file_id": f} for f in CAMS),
]


def _plan(sigmas: dict[str, float], offsets: dict[str, int]) -> dict[str, Any]:
    return {
        "measurement_id": "m1",
        "views": {
            f: _declaration(cam, sigmas[f], offsets.get(f, 0)) for f, (_, cam) in CAMS.items()
        },
        "tolerance": {"absolute": TOLERANCE_MM, "unit": "mm"},
        "perturbations": PERTURBATIONS,
    }


def build() -> tuple[dict[str, bytes], dict[str, Any]]:
    images = {
        name: png_1bit(render_checkerboard(cam, SQUARE, COLS, ROWS)) for name, cam in CAMS.values()
    }
    expected: dict[str, Any] = {
        "synthetic_only": True,
        "unit": "mm",
        "true_length": float(np.hypot(*np.subtract(MEASURE[1], MEASURE[0]))),
        "images": {
            f: {
                "filename": name,
                "width": cam.width,
                "height": cam.height,
                "sha256": hashlib.sha256(images[name]).hexdigest(),
                "camera": {"focal_px": cam.focal_px, "centre": list(cam.centre)},
            }
            for f, (name, cam) in CAMS.items()
        },
        "plans": {
            "driven_by_one_view": _plan(
                {"E1": 0.5, "E2": 2.0, "E3": 2.0}, {"E1": E1_END_OFFSET_PX}
            ),
            "stable": _plan({"E1": 1.0, "E2": 1.0, "E3": 1.0}, {}),
        },
    }
    return images, expected


def main() -> None:
    images, expected = build()
    OUT.mkdir(parents=True, exist_ok=True)
    for name, data in images.items():
        (OUT / name).write_bytes(data)
    (OUT / "expected.json").write_text(json.dumps(expected, indent=2) + "\n", encoding="utf-8")
    print(OUT)


if __name__ == "__main__":
    main()
