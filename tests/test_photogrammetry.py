"""BT04 single-plane measurement (experimental): fit, uncertainty and abstention.

Synthetic only: every image point comes from a known pinhole camera
(textstyle_core.photogrammetry_sim); the truth stays in the test. The oracle gate itself runs
in scripts/bt04_oracle.py (fast slice here, full run marked slow).
"""

from __future__ import annotations

import importlib.util
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np
import pytest
from pydantic import ValidationError
from textstyle_core.photogrammetry import (
    MeasureError,
    convex_hull,
    fit_homography,
    in_hull,
    measure_plane,
)
from textstyle_core.photogrammetry_sim import Camera, on_plane, png_1bit, render_checkerboard
from textstyle_core.schemas.artifacts import ArtifactRef, ImageLocator
from textstyle_core.schemas.photogrammetry import PlaneMeasureDeclaration

ROOT = Path(__file__).resolve().parents[1]
REF = ArtifactRef(
    case_id="0" * 32,
    file_id="E1",
    file_sha256="0" * 64,
    parse_revision="0" * 32,
    locator=ImageLocator(),
)
CAM = Camera(1600, 1200, 1400.0, (500.0, -900.0, 1000.0), (500.0, 400.0, 0.0), (0.0, 0.0, 1.0))
CONTROLS = [(0, 0), (1000, 0), (1000, 800), (0, 800), (500, 0), (500, 800)]


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _px(xy: tuple[float, float], z: float = 0.0) -> dict[str, int]:
    w = on_plane(np.array([xy], dtype=np.float64))
    w[:, 2] = z
    u, v = CAM.project(w)[0]
    return {"x": round(float(u)), "y": round(float(v))}


def _decl(
    controls: Sequence[tuple[float, float]] = CONTROLS,
    measures: list[tuple[tuple[float, float], tuple[float, float], str]] | None = None,
    checks: list[tuple[tuple[float, float], tuple[float, float], float]] | None = None,
    distortion: dict[str, Any] | None = None,
    control_z: dict[int, float] | None = None,
) -> PlaneMeasureDeclaration:
    measures = [((250, 400), (750, 400), "on_plane")] if measures is None else measures
    return PlaneMeasureDeclaration.model_validate(
        {
            "unit": "mm",
            "placement_sigma_px": 1.0,
            "control_sigma": 0.5,
            "distortion": distortion,
            "controls": [
                {
                    "point_id": f"c{i}",
                    "at": _px(xy, (control_z or {}).get(i, 0.0)),
                    "x": xy[0],
                    "y": xy[1],
                }
                for i, xy in enumerate(controls)
            ],
            "measurements": [
                {"measurement_id": f"m{i}", "start": _px(a), "end": _px(b), "membership": mem}
                for i, (a, b, mem) in enumerate(measures)
            ],
            "checks": [
                {
                    "check_id": f"k{i}",
                    "start": _px(a),
                    "end": _px(b),
                    "known_length": known,
                    "known_tolerance": 0.0,
                }
                for i, (a, b, known) in enumerate(checks or [])
            ],
        }
    )


def test_dlt_recovers_an_exact_homography() -> None:
    plane = np.array(CONTROLS, dtype=np.float64)
    img = CAM.project(on_plane(plane))
    h = fit_homography(img, plane)
    q = np.c_[img, np.ones(len(img))] @ h.T
    assert np.allclose(q[:, :2] / q[:, 2:], plane, atol=1e-6)


def test_hull_membership() -> None:
    hull = convex_hull(np.array([[0, 0], [10, 0], [10, 10], [0, 10], [5, 5]], dtype=np.float64))
    assert len(hull) == 4
    assert in_hull(np.array([5.0, 5.0]), hull, 0.0)
    assert in_hull(np.array([11.0, 5.0]), hull, 2.0)
    assert not in_hull(np.array([13.0, 5.0]), hull, 2.0)


def test_oblique_measurement_and_held_out_check() -> None:
    p = measure_plane(_decl(checks=[((300, 100), (700, 700), 721.11)]), REF, 1600, 1200)
    assert p.status == "experimental" and p.unit == "mm"
    assert p.fit.status == "fitted" and p.fit.degrees_of_freedom == 4
    (m,) = p.measurements
    assert m.status == "measured" and m.estimate is not None
    assert m.estimate.interval_low <= 500.0 <= m.estimate.interval_high
    assert m.estimate.coverage == 0.95
    b = m.estimate.budget
    assert b.distortion_bound is None  # not declared: not accounted for
    assert b.placement > b.resolution > 0
    (c,) = p.checks
    assert c.status == "agrees" and c.reasons == ()


def test_deterministic() -> None:
    d = _decl(distortion={"max_displacement_px": 5.0, "basis": "examiner_estimate"})
    a, b = (measure_plane(d, REF, 1600, 1200) for _ in range(2))
    assert a == b
    m = a.measurements[0].estimate
    assert m is not None and m.budget.distortion_bound is not None and m.budget.distortion_bound > 0


@pytest.mark.parametrize(
    ("controls", "reason"),
    [
        (CONTROLS[:3], "too_few_controls"),
        ([(0, 0), (500, 0), (1000, 0), (1000, 2)], "degenerate_controls"),
        ([(0, 0), (1000, 0), (1000, 800), (0, 800), (0, 800)], "duplicate_control"),
    ],
)
def test_poor_controls_abstain(controls: Sequence[tuple[float, float]], reason: str) -> None:
    p = measure_plane(_decl(controls=controls), REF, 1600, 1200)
    assert p.fit.status == "abstained" and p.fit.reasons == (reason,)
    assert [m.reasons for m in p.measurements] == [("no_plane_fit",)]
    assert all(m.estimate is None for m in p.measurements)


def test_off_plane_control_is_inconsistent() -> None:
    p = measure_plane(_decl(control_z={2: 150.0}), REF, 1600, 1200)
    assert p.fit.reasons == ("controls_inconsistent",)
    assert p.fit.consistency_p_value is not None and p.fit.consistency_p_value < 0.001


def test_membership_and_region() -> None:
    p = measure_plane(
        _decl(
            measures=[
                ((250, 400), (750, 400), "off_plane"),
                ((250, 400), (750, 400), "unknown"),
                ((250, 400), (1400, 400), "on_plane"),
            ]
        ),
        REF,
        1600,
        1200,
    )
    assert [m.reasons for m in p.measurements] == [
        ("off_plane_declared",),
        ("membership_unknown",),
        ("outside_control_region",),
    ]


def test_clustered_controls_give_wide_or_withheld() -> None:
    small = [(0, 0), (60, 0), (60, 50), (0, 50), (30, 0)]
    p = measure_plane(
        _decl(controls=small, measures=[((5, 5), (55, 45), "on_plane")]), REF, 1600, 1200
    )
    (m,) = p.measurements
    # Either measured with an honest interval around the truth, or withheld as too uncertain.
    if m.estimate is not None:
        truth = float(np.hypot(50, 40))
        assert m.estimate.interval_low <= truth <= m.estimate.interval_high
    else:
        assert m.reasons == ("uncertainty_too_large",)


def test_off_plane_check_withholds_measurements() -> None:
    d = _decl(checks=[((300, 300), (700, 300), 400.0)])
    # Replace the check endpoints with an object 200 mm above the plane.
    raw = d.model_dump(mode="json")
    raw["checks"][0]["start"] = _px((300, 300), 200.0)
    raw["checks"][0]["end"] = _px((700, 300), 200.0)
    p = measure_plane(PlaneMeasureDeclaration.model_validate(raw), REF, 1600, 1200)
    assert p.checks[0].status == "disagrees"
    assert [m.reasons for m in p.measurements] == [("check_length_disagreement",)]
    assert p.measurements[0].estimate is None


def test_declaration_validation() -> None:
    d = _decl().model_dump(mode="json")
    with pytest.raises(MeasureError) as e:
        measure_plane(PlaneMeasureDeclaration.model_validate(d), REF, 100, 100)
    assert e.value.code == "point_out_of_bounds"
    same = {**d, "measurements": [{**d["measurements"][0], "end": d["measurements"][0]["start"]}]}
    with pytest.raises(ValidationError):
        PlaneMeasureDeclaration.model_validate(same)
    with pytest.raises(ValidationError):
        PlaneMeasureDeclaration.model_validate({**d, "measurements": [], "checks": []})
    dup = {**d, "controls": [{**d["controls"][0], "point_id": "m0"}, *d["controls"][1:]]}
    with pytest.raises(ValidationError):
        PlaneMeasureDeclaration.model_validate(dup)


def test_rendered_png_is_deterministic() -> None:
    cam = Camera(80, 60, 70.0, (40.0, -45.0, 60.0), (40.0, 30.0, 0.0), (0.0, 0.0, 1.0))
    img = render_checkerboard(cam, 10.0, 8, 6)
    assert img.shape == (60, 80) and 0 < img.mean() < 1
    assert png_1bit(img) == png_1bit(img.copy())


def test_ui_fixture_is_current() -> None:
    mod = _script("make_plane_measure")
    png, expected = mod.build()
    fix = ROOT / "tests" / "fixtures" / "synthetic_only" / "plane_measure"
    assert (fix / "E1-floor-plane.png").read_bytes() == png
    assert json.loads((fix / "expected.json").read_text()) == expected


def test_oracle_fast_slice() -> None:
    """A small slice of the predeclared gate (the full run is scripts/bt04_oracle.py)."""
    oracle = _script("bt04_oracle")
    keep = {"oblique", "too_few_controls", "off_plane_control", "off_plane_object_as_check"}
    out = oracle.run(8, lambda s: s.name in keep)
    sc = out["scenarios"]
    assert sc["too_few_controls"]["abstention_rate"] == 1.0
    assert sc["off_plane_control"]["abstention_rate"] == 1.0
    assert sc["oblique"]["measured_checks"] > 0


@pytest.mark.slow
def test_oracle_gate_full() -> None:
    oracle = _script("bt04_oracle")
    out = oracle.run(200, seed0=1000)  # the recorded run: artifacts/runs/bt04_oracle-75513953
    assert out["gate_passed"], out["verdicts"]
