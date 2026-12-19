"""BT04 synthetic oracle: single-plane measurement under known cameras (SYNTHETIC ONLY).

    uv run python scripts/bt04_oracle.py [--trials 200]
    # -> artifacts/runs/bt04_oracle-<config digest>/metrics.json

Every scenario is a known pinhole camera (textstyle_core.photogrammetry_sim) viewing a
1000 x 800 mm plane. Each trial simulates the examiner: clicks with 1 px placement noise on the
integer grid, control coordinates with 0.5 mm noise, seeded per trial. Check lengths are held
out of every fit. The gate is predeclared here (GATE) before any run:

- nominal scenarios (frontal, oblique, wide-angle perspective, declared distortion, only the
  four corner controls): held-out
  check lengths agree with their known length (tolerance 0) in at least 90% of measured checks,
  measurement intervals contain the true length in at least 90% of measured lengths, and at
  least 95% of trials produce a fit;
- abstention scenarios (too few controls, near-collinear controls, endpoints outside the
  controlled region, membership not declared, a control 150 mm off the plane): no length is
  reported in at least 95% of trials (the rate with the expected reason code is reported too);
- an off-plane object (200 mm above the plane) used as a check length is reported as
  disagreeing in at least 95% of trials.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from textstyle_core.photogrammetry import PHOTOGRAMMETRY_REVISION, measure_plane, method
from textstyle_core.photogrammetry_sim import Camera, clicks, on_plane
from textstyle_core.schemas.artifacts import ArtifactRef, ImageLocator
from textstyle_core.schemas.photogrammetry import (
    LensDistortionDeclaration,
    PlaneMeasureDeclaration,
    PlaneMeasurePayload,
)

ROOT = Path(__file__).resolve().parents[1]
W, H = 1600, 1200
PLACEMENT_PX = 1.0
CONTROL_SIGMA_MM = 0.5

GATE = {
    "nominal_min_check_agreement": 0.90,
    "nominal_min_truth_coverage": 0.90,
    "nominal_min_fit_rate": 0.95,
    "abstain_min_rate": 0.95,
    "off_plane_check_min_disagreement": 0.95,
}

CONTROLS_6 = [(0, 0), (1000, 0), (1000, 800), (0, 800), (500, 0), (500, 800)]
CHECKS = [((200, 200), (800, 200)), ((300, 100), (700, 700)), ((100, 650), (900, 650))]
MEASURES = [((250, 400), (750, 400)), ((150, 150), (850, 600))]

FRONTAL = Camera(W, H, 1400.0, (500.0, 400.0, 1150.0), (500.0, 400.0, 0.0))
OBLIQUE = Camera(W, H, 1400.0, (500.0, -900.0, 1000.0), (500.0, 400.0, 0.0), (0.0, 0.0, 1.0))
WIDE = Camera(W, H, 700.0, (500.0, -300.0, 380.0), (500.0, 400.0, 0.0), (0.0, 0.0, 1.0))
DISTORTED = Camera(
    W, H, 1400.0, (500.0, -900.0, 1000.0), (500.0, 400.0, 0.0), (0.0, 0.0, 1.0), k1=-0.08
)
REF = ArtifactRef(
    case_id="0" * 32,
    file_id="E1",
    file_sha256="0" * 64,
    parse_revision="0" * 32,
    locator=ImageLocator(),
)


@dataclass(frozen=True)
class Scenario:
    name: str
    kind: str  # "nominal" | "abstain" | "off_plane_check" | "report"
    camera: Camera
    controls: Sequence[tuple[float, float]] = field(default_factory=lambda: list(CONTROLS_6))
    control_z: dict[int, float] = field(default_factory=dict)
    measures: list[tuple[tuple[float, float], tuple[float, float]]] = field(
        default_factory=lambda: list(MEASURES)
    )
    measure_z: float = 0.0
    membership: str = "on_plane"
    checks: list[tuple[tuple[float, float], tuple[float, float]]] = field(
        default_factory=lambda: list(CHECKS)
    )
    check_z: float = 0.0
    declare_distortion: bool = False
    expect: str | None = None  # expected abstention reason (fit or length)


SCENARIOS = [
    Scenario("frontal", "nominal", FRONTAL),
    Scenario("oblique", "nominal", OBLIQUE),
    Scenario("wide_perspective", "nominal", WIDE),
    Scenario("distortion_declared", "nominal", DISTORTED, declare_distortion=True),
    Scenario("distortion_undeclared", "report", DISTORTED),
    Scenario("minimal_four_controls", "nominal", OBLIQUE, controls=CONTROLS_6[:4]),
    Scenario(
        "too_few_controls",
        "abstain",
        OBLIQUE,
        controls=[(0, 0), (1000, 0), (1000, 800)],
        expect="too_few_controls",
    ),
    Scenario(
        "near_collinear_controls",
        "abstain",
        OBLIQUE,
        controls=[(0, 0), (500, 0), (1000, 0), (500, 20)],
        expect="degenerate_controls",
    ),
    Scenario(
        "clustered_controls",
        "abstain",
        OBLIQUE,
        controls=[(0, 0), (200, 0), (200, 160), (0, 160), (100, 0)],
        checks=[],
        expect="outside_control_region",
    ),
    Scenario(
        "membership_unknown",
        "abstain",
        OBLIQUE,
        membership="unknown",
        checks=[],
        expect="membership_unknown",
    ),
    Scenario(
        "off_plane_control",
        "abstain",
        OBLIQUE,
        control_z={2: 150.0},
        expect="controls_inconsistent",
    ),
    Scenario(
        "off_plane_object_as_check",
        "off_plane_check",
        OBLIQUE,
        checks=[((300, 300), (700, 300))],
        check_z=200.0,
    ),
]


def _pix(cam: Camera, pts: Sequence[tuple[float, float]], z: float | dict[int, float]) -> Any:
    world = on_plane(np.array(pts, dtype=np.float64))
    if isinstance(z, dict):
        for i, zi in z.items():
            world[i, 2] = zi
    else:
        world[:, 2] = z
    return cam.project(world)


def _trial(s: Scenario, seed: int) -> tuple[PlaneMeasureDeclaration, PlaneMeasurePayload]:
    rng = np.random.default_rng([seed, 4])
    ctrl = clicks(_pix(s.camera, s.controls, s.control_z), PLACEMENT_PX, rng)
    coords = np.array(s.controls, dtype=np.float64) + rng.normal(
        0.0, CONTROL_SIGMA_MM, (len(s.controls), 2)
    )

    def seg(pairs: list[Any], z: float) -> list[tuple[tuple[int, int], tuple[int, int]]]:
        flat = [p for ab in pairs for p in ab]
        if not flat:
            return []
        c = clicks(_pix(s.camera, flat, z), PLACEMENT_PX, rng)
        return [(c[2 * i], c[2 * i + 1]) for i in range(len(pairs))]

    ms, cs = seg(s.measures, s.measure_z), seg(s.checks, s.check_z)
    distortion = (
        LensDistortionDeclaration(
            max_displacement_px=1.25 * s.camera.corner_distortion_px(), basis="lens_profile"
        )
        if s.declare_distortion
        else None
    )
    decl = PlaneMeasureDeclaration.model_validate(
        {
            "unit": "mm",
            "placement_sigma_px": PLACEMENT_PX,
            "control_sigma": CONTROL_SIGMA_MM,
            "distortion": distortion,
            "controls": [
                {"point_id": f"c{i}", "at": {"x": u, "y": v}, "x": float(x), "y": float(y)}
                for i, ((u, v), (x, y)) in enumerate(zip(ctrl, coords, strict=True))
            ],
            "measurements": [
                {
                    "measurement_id": f"m{i}",
                    "start": {"x": a[0], "y": a[1]},
                    "end": {"x": b[0], "y": b[1]},
                    "membership": s.membership,
                }
                for i, (a, b) in enumerate(ms)
            ],
            "checks": [
                {
                    "check_id": f"k{i}",
                    "start": {"x": a[0], "y": a[1]},
                    "end": {"x": b[0], "y": b[1]},
                    "known_length": _true_len(s.checks[i]),
                    "known_tolerance": 0.0,
                }
                for i, (a, b) in enumerate(cs)
            ],
        }
    )
    return decl, measure_plane(decl, REF, W, H)


def _true_len(ab: tuple[tuple[float, float], tuple[float, float]]) -> float:
    return float(np.hypot(ab[1][0] - ab[0][0], ab[1][1] - ab[0][1]))


def _rate(k: int, n: int) -> float | None:
    return k / n if n else None


def run_scenario(s: Scenario, trials: int, seed0: int = 0) -> dict[str, Any]:
    fitted = abstained_any = abstained_expected = check_n = check_ok = cover_n = cover_ok = 0
    disagree = 0
    rel_err: list[float] = []
    reasons: dict[str, int] = {}
    for t in range(seed0, seed0 + trials):
        _, p = _trial(s, t)
        fitted += p.fit.status == "fitted"
        all_reasons = set(p.fit.reasons) | {r for m in p.measurements for r in m.reasons}
        all_reasons |= {r for c in p.checks for r in c.reasons}
        for r in all_reasons:
            reasons[r] = reasons.get(r, 0) + 1
        if s.expect is not None:
            none_measured = not any(m.status == "measured" for m in p.measurements)
            abstained_any += none_measured
            abstained_expected += none_measured and s.expect in all_reasons
        for c in p.checks:
            if c.status in ("agrees", "disagrees"):
                check_n += 1
                check_ok += c.status == "agrees"
                disagree += c.status == "disagrees"
        if s.measure_z == 0.0 and s.membership == "on_plane":
            for m, truth in zip(p.measurements, s.measures, strict=True):
                if m.estimate is not None:
                    tl = _true_len(truth)
                    cover_n += 1
                    cover_ok += m.estimate.interval_low <= tl <= m.estimate.interval_high
                    rel_err.append(abs(m.estimate.length - tl) / tl)
    out: dict[str, Any] = {
        "kind": s.kind,
        "trials": trials,
        "fit_rate": fitted / trials,
        "reason_trials": dict(sorted(reasons.items())),
        "measured_checks": check_n,
        "check_agreement": _rate(check_ok, check_n),
        "measured_lengths": cover_n,
        "truth_coverage": _rate(cover_ok, cover_n),
        "median_relative_error": float(np.median(rel_err)) if rel_err else None,
    }
    if s.expect is not None:
        out["expected_reason"] = s.expect
        out["abstention_rate"] = abstained_any / trials
        out["expected_reason_rate"] = abstained_expected / trials
    if s.kind == "off_plane_check":
        out["disagreement_rate"] = disagree / trials
    return out


def _passes(name: str, r: dict[str, Any]) -> bool | None:
    if r["kind"] == "nominal":
        return bool(
            r["fit_rate"] >= GATE["nominal_min_fit_rate"]
            and r["check_agreement"] is not None
            and r["check_agreement"] >= GATE["nominal_min_check_agreement"]
            and r["truth_coverage"] is not None
            and r["truth_coverage"] >= GATE["nominal_min_truth_coverage"]
        )
    if r["kind"] == "abstain":
        return bool(r["abstention_rate"] >= GATE["abstain_min_rate"])
    if r["kind"] == "off_plane_check":
        return bool(r["disagreement_rate"] >= GATE["off_plane_check_min_disagreement"])
    return None


def run(
    trials: int, select: Callable[[Scenario], bool] = lambda s: True, seed0: int = 0
) -> dict[str, Any]:
    results = {s.name: run_scenario(s, trials, seed0) for s in SCENARIOS if select(s)}
    verdicts = {n: _passes(n, r) for n, r in results.items()}
    gated = [v for v in verdicts.values() if v is not None]
    return {
        "synthetic_only": True,
        "revision": PHOTOGRAMMETRY_REVISION,
        "method": method().model_dump(mode="json"),
        "gate": GATE,
        "trial_seeds": [seed0, seed0 + trials],
        "setup": {
            "image": [W, H],
            "placement_px": PLACEMENT_PX,
            "control_sigma_mm": CONTROL_SIGMA_MM,
            "plane_mm": [1000, 800],
        },
        "scenarios": results,
        "verdicts": verdicts,
        "gate_passed": all(gated),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", type=int, default=200)
    ap.add_argument("--seed0", type=int, default=0, help="first trial seed")
    args = ap.parse_args()
    out = run(args.trials, seed0=args.seed0)
    digest = hashlib.sha256(
        json.dumps(
            {"trials": args.trials, "seed0": args.seed0, "rev": out["revision"], "gate": GATE}
        ).encode()
    ).hexdigest()[:8]
    d = ROOT / "artifacts" / "runs" / f"bt04_oracle-{digest}"
    d.mkdir(parents=True, exist_ok=True)
    (d / "metrics.json").write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    print(d / "metrics.json")
    for n, v in out["verdicts"].items():
        print(f"{n:28s} {v}")
    print("gate_passed", out["gate_passed"])


if __name__ == "__main__":
    main()
