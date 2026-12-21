"""BT06 footwear review core: alignment math against known transforms, quality measures and
states, and the declaration contract. Fixtures: tests/fixtures/synthetic_only/footwear
(scripts/make_footwear.py), planted tread maps only."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np
import pytest
from pydantic import ValidationError
from ryuzaki_core.footwear import (
    MIN_CONTRAST,
    MIN_COVERAGE_PERCENT,
    align,
    image_measures,
    luminance,
    quality_record,
)
from ryuzaki_core.schemas.footwear import (
    FootwearComparison,
    FootwearImageDeclaration,
    PointPair,
    Rect,
)

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "synthetic_only" / "footwear"
EXP: dict[str, Any] = json.loads((FIX / "expected.json").read_text())
NAMES = {v["file_id"]: k for k, v in EXP["files"].items()}


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _png(fid: str) -> bytes:
    return (FIX / str(NAMES[fid])).read_bytes()


def _ref(fid: str) -> dict[str, Any]:
    return {
        "case_id": "c" * 32,
        "file_id": fid,
        "file_sha256": EXP["files"][NAMES[fid]]["sha256"],
        "parse_revision": "a" * 32,
        "locator": {"kind": "image"},
    }


def _decl(fid: str = "E1", **over: Any) -> FootwearImageDeclaration:
    d: dict[str, Any] = {
        "image": _ref(fid),
        "role": "questioned",
        "impression_method": "scene_impression",
        "capture": "photograph_perpendicular",
        "scale_present": True,
        "scale_mark": EXP["scales"].get(fid),
        "coverage_percent": 50,
        "impression_region": EXP["impression_region"].get(fid),
    }
    d.update(over)
    return FootwearImageDeclaration.model_validate(d)


def _pairs(r: np.ndarray, q: np.ndarray) -> list[PointPair]:
    return [
        PointPair.model_validate(
            {
                "pair_id": f"p{i}",
                "reference": {"x": int(a[0]), "y": int(a[1])},
                "questioned": {"x": int(b[0]), "y": int(b[1])},
            }
        )
        for i, (a, b) in enumerate(zip(r, q, strict=True))
    ]


# -- fixtures ---------------------------------------------------------------------------------


def test_fixtures_are_current() -> None:
    files, expected = _script("make_footwear").build()
    for name, data in files.items():
        assert (FIX / name).read_bytes() == data, name
    assert json.loads((FIX / "expected.json").read_text()) == expected


# -- alignment --------------------------------------------------------------------------------

R = np.array([[10, 20], [200, 40], [60, 300], [150, 220], [30, 120]], dtype=np.float64)


@pytest.mark.parametrize("model", ["similarity", "affine"])
def test_alignment_recovers_an_exact_similarity(model: str) -> None:
    # x' = 0.6 x - 0.8 y + 300, y' = 0.8 x + 0.6 y + 10 (rotation 53.13 deg, scale 1): integer
    # images of integer points, so the fit is exact.
    q = R @ np.array([[0.6, 0.8], [-0.8, 0.6]]) + np.array([300, 10])
    q = q * 5  # scale 5 keeps the images on the integer grid
    a = align(_pairs(R, q), model)  # type: ignore[arg-type]
    assert a.status == "aligned" and a.matrix is not None
    assert np.allclose(a.matrix, [3.0, 4.0, -4.0, 3.0, 1500.0, 50.0], atol=1e-6)
    assert a.scale == pytest.approx(5.0) and a.rotation_deg == pytest.approx(53.1301, abs=1e-3)
    assert a.rms_px == pytest.approx(0.0, abs=1e-6)
    assert a.residual_dof == (2 * 5 - (4 if model == "similarity" else 6))


def test_affine_recovers_a_shear_the_similarity_cannot() -> None:
    m = np.array([[2.0, 1.0], [0.0, 3.0]])  # x' = 2x + y + 7, y' = 3y - 4
    q = R @ m.T + np.array([7, -4])
    aff = align(_pairs(R, q), "affine")
    assert aff.matrix is not None and np.allclose(aff.matrix, [2, 0, 1, 3, 7, -4], atol=1e-6)
    sim = align(_pairs(R, q), "similarity")
    assert sim.status == "aligned" and (sim.rms_px or 0) > 10  # the residuals show the misfit


def test_alignment_recovers_the_fixture_transform() -> None:
    pairs = [PointPair.model_validate(p) for p in EXP["pairs"]]
    a = align(pairs, "similarity", expected_scale=0.8)
    t = EXP["transform"]["matrix"]
    assert a.status == "aligned" and a.matrix is not None
    assert np.allclose(a.matrix[:4], t[:4], atol=0.01)
    assert np.allclose(a.matrix[4:], t[4:], atol=1.5)
    assert a.rms_px is not None and a.rms_px < 1.0  # integer rounding of the marks only
    assert a.scale == pytest.approx(EXP["transform"]["scale"], abs=0.01)
    assert a.expected_scale == 0.8
    assert [r.pair_id for r in a.residuals] == [p.pair_id for p in pairs]


def test_alignment_abstains_with_reasons() -> None:
    one = _pairs(R[:1], R[:1])
    assert align(one, "similarity").reasons == ("too_few_pairs",)
    assert align(_pairs(R[:2], R[:2]), "affine").reasons == ("too_few_pairs",)
    same = np.array([[5, 5], [5, 5], [5, 5]], dtype=np.float64)
    assert align(_pairs(same, R[:3]), "similarity").reasons == ("coincident_points",)
    line = np.array([[0, 0], [10, 10], [20, 20], [30, 30]], dtype=np.float64)
    assert align(_pairs(line, line), "affine").reasons == ("collinear_points",)
    mirrored = R * np.array([-1, 1]) + np.array([400, 0])
    out = align(_pairs(R, mirrored), "affine")
    assert out.status == "abstained" and out.reasons == ("reflection",) and out.matrix is None


# -- quality ----------------------------------------------------------------------------------


def _quality(fid: str, decl: FootwearImageDeclaration, data: bytes | None = None) -> Any:
    w, h = EXP["width"], EXP["height"]
    region = Rect.model_validate(decl.impression_region or {"x0": 0, "y0": 0, "x1": w, "y1": h})
    return quality_record(decl, w, h, image_measures(_png(fid) if data is None else data, region))


def test_quality_within_screening_limits_and_resolution_from_the_scale() -> None:
    q = _quality("E1", _decl())
    assert q.state == "within_screening_limits" and q.flags == ()
    assert q.measures.status == "measured" and (q.measures.contrast or 0) >= MIN_CONTRAST
    assert q.px_per_mm == pytest.approx(1.04, abs=0.01)  # 104 px over 100 mm
    assert q.ppi == pytest.approx(1.04 * 25.4, abs=0.5)
    again = _quality("E1", _decl())
    assert again == q  # deterministic


def test_quality_low_quality_for_a_blurred_low_contrast_image() -> None:
    q = _quality("E5", _decl("E5", scale_present=False, coverage_percent=60))
    assert q.state == "low_quality"
    assert {"low_contrast", "blurred", "scale_absent"} <= set(q.flags)
    assert q.px_per_mm is None and q.ppi is None


def test_quality_insufficient_coverage_and_not_assessed() -> None:
    low = _quality("E1", _decl(coverage_percent=MIN_COVERAGE_PERCENT - 1))
    assert low.state == "insufficient_coverage" and "insufficient_coverage" in low.flags
    unmarked = _quality("E1", _decl(coverage_percent=None, scale_mark=None))
    assert unmarked.state == "not_assessed"
    assert {"coverage_not_marked", "scale_not_marked"} <= set(unmarked.flags)


def test_quality_measures_unavailable_for_jpeg_and_tiny_regions() -> None:
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 64
    q = _quality("E1", _decl(), jpeg)
    assert q.measures.status == "unavailable" and q.measures.reason == "format_unsupported"
    assert q.measures.contrast is None and q.state == "not_assessed"
    tiny = _quality("E1", _decl(impression_region={"x0": 0, "y0": 0, "x1": 4, "y1": 4}))
    assert tiny.measures.reason == "region_too_small"


def test_a_format_copy_reads_the_same_pixels() -> None:
    assert np.allclose(luminance(_png("E2")), luminance(_png("E3")), atol=1e-12)


# -- contracts --------------------------------------------------------------------------------


def test_declaration_rules() -> None:
    ref = {"role": "reference", "impression_method": "test_impression", "scale_mark": None}
    with pytest.raises(ValidationError):
        _decl("E2", **ref)  # a reference names its shoe and design
    assert _decl("E2", **ref, physical_shoe="S1", design="A", size="10").role == "reference"
    with pytest.raises(ValidationError):
        _decl(size="10")  # a questioned impression has no declared size
    with pytest.raises(ValidationError):
        _decl(physical_shoe="S1")
    with pytest.raises(ValidationError):
        _decl(scale_present=False)  # a scale mark needs a scale
    with pytest.raises(ValidationError):
        _decl(image={**_ref("E1"), "locator": {"kind": "whole"}})
    with pytest.raises(ValidationError):
        _decl(coverage_percent=101)
    with pytest.raises(ValidationError):
        _decl(physical_shoe=None, scene_item="line\nbreak")


def test_comparison_rules() -> None:
    base = {"questioned": _ref("E1"), "reference": _ref("E2")}
    with pytest.raises(ValidationError):
        FootwearComparison.model_validate({**base, "reference": _ref("E1")})
    p = {"pair_id": "p1", "questioned": {"x": 1, "y": 1}, "reference": {"x": 2, "y": 2}}
    with pytest.raises(ValidationError):
        FootwearComparison.model_validate({**base, "pairs": [p, p]})
    with pytest.raises(ValidationError):
        Rect(x0=5, y0=5, x1=5, y1=9)
