"""Single-plane photogrammetry (BT04, experimental): a plane homography from examiner-declared
controls, lengths on that plane with propagated uncertainty, and explicit abstention.

Method (predeclared; every constant below is fixed before any oracle run):

1. Controls: at least four, no two at the same pixel or plane coordinate, and some four of them
   with every three well apart from a line in both the image and the plane (each triangle at
   least `MIN_TRIANGLE_FRACTION` of the controls' hull area). Otherwise no fit.
2. Fit: normalized direct linear transform (Hartley), image -> plane.
3. Consistency: control residuals in pixels against their declared variance (placement, pixel
   grid, distortion bound, control coordinates mapped to pixels). A chi-square test with
   2N - 8 degrees of freedom below `CONSISTENCY_ALPHA` withholds the fit: a control off the
   plane, a wrong coordinate or undeclared distortion. With four controls it is untested.
4. Uncertainty: a seeded simulation (`SIMULATION_SAMPLES` draws) perturbs every control and
   endpoint pixel (normal placement, uniform +/-0.5 px grid) and every control coordinate
   (normal), refits and remeasures; the standard uncertainty is the draws' standard deviation.
   Each source is also simulated alone for the budget. A declared distortion bound (radial,
   growing with r^3, full size at the image corner) is systematic, not random: every point is
   moved by the full bound inward and outward, and the larger length change is added linearly.
   The interval is the length +/- (1.96 x standard uncertainty + distortion bound), 95%.
5. A length is withheld when an endpoint is not declared on the plane, lies outside the controls'
   image hull (beyond `HULL_TOLERANCE_PX`), maps beyond the plane's horizon, flips across it in
   more than `MAX_UNSTABLE_FRACTION` of draws, or when the interval's half-width exceeds
   `MAX_RELATIVE_HALF_WIDTH` of the length.
6. Check lengths are measured the same way but never enter the fit. A check agrees when its
   known length +/- tolerance overlaps its interval. Any disagreement withholds every
   measurement (`check_length_disagreement`).

Pure numpy and scipy; deterministic for the same declaration and image size. No pixel is read.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from typing import Literal

import numpy as np
from numpy.typing import NDArray
from scipy.stats import chi2  # type: ignore[import-untyped]

from .schemas.artifacts import ArtifactRef, Point
from .schemas.photogrammetry import (
    CheckLengthResult,
    FitReason,
    LengthEstimate,
    LengthReason,
    PlaneFit,
    PlaneLength,
    PlaneMeasureDeclaration,
    PlaneMeasureMethod,
    PlaneMeasurePayload,
    PlaneSegment,
    UncertaintyBudget,
)

PHOTOGRAMMETRY_REVISION = "bt04-plane-v2"
"""v1 drew distortion at random per point; it under-covered under real (systematic) distortion
in the oracle (artifacts/runs/bt04_oracle-8840f0ac), so v2 adds it as a bound."""
COVERAGE = 0.95
Z95 = 1.959963984540054
SIMULATION_SAMPLES = 1000
SIMULATION_SEED = 20261219
CONSISTENCY_ALPHA = 0.001
MAX_RELATIVE_HALF_WIDTH = 0.25
MIN_TRIANGLE_FRACTION = 0.05
HULL_TOLERANCE_PX = 2.0
MAX_UNSTABLE_FRACTION = 0.01
GRID_VARIANCE = 1.0 / 12.0

F = NDArray[np.float64]
Component = Literal["placement", "resolution", "control_coordinates"]
_COMPONENTS: tuple[Component, ...] = ("placement", "resolution", "control_coordinates")


class MeasureError(ValueError):
    """A declaration that can't be measured on this image (fixed code, no values)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def method() -> PlaneMeasureMethod:
    return PlaneMeasureMethod(
        coverage=COVERAGE,
        simulation_samples=SIMULATION_SAMPLES,
        simulation_seed=SIMULATION_SEED,
        consistency_alpha=CONSISTENCY_ALPHA,
        max_relative_half_width=MAX_RELATIVE_HALF_WIDTH,
        min_triangle_fraction=MIN_TRIANGLE_FRACTION,
        hull_tolerance_px=HULL_TOLERANCE_PX,
        max_unstable_fraction=MAX_UNSTABLE_FRACTION,
    )


# -- geometry ---------------------------------------------------------------------------------


def _xy(p: Point) -> tuple[float, float]:
    return (float(p.x), float(p.y))


def _normalizer(pts: F) -> F:
    """Batched Hartley normalization: (B, N, 2) -> (B, 3, 3), centroid to 0, mean radius sqrt 2."""
    c = pts.mean(axis=1)
    d = np.linalg.norm(pts - c[:, None, :], axis=2).mean(axis=1)
    s = np.sqrt(2.0) / np.maximum(d, 1e-12)
    t = np.zeros((pts.shape[0], 3, 3))
    t[:, 0, 0] = s
    t[:, 1, 1] = s
    t[:, 0, 2] = -s * c[:, 0]
    t[:, 1, 2] = -s * c[:, 1]
    t[:, 2, 2] = 1.0
    return t


def _homogeneous(pts: F) -> F:
    return np.concatenate([pts, np.ones((*pts.shape[:-1], 1))], axis=-1)


def fit_homographies(img: F, plane: F) -> F:
    """Normalized DLT for a batch: image (B, N, 2) -> plane (B, N, 2) gives (B, 3, 3)."""
    ti, tp = _normalizer(img), _normalizer(plane)
    a = np.einsum("bij,bnj->bni", ti, _homogeneous(img))
    b = np.einsum("bij,bnj->bni", tp, _homogeneous(plane))
    u, v = a[..., 0], a[..., 1]
    x, y = b[..., 0] / b[..., 2], b[..., 1] / b[..., 2]
    z, o = np.zeros_like(u), np.ones_like(u)
    r1 = np.stack([u, v, o, z, z, z, -x * u, -x * v, -x], axis=-1)
    r2 = np.stack([z, z, z, u, v, o, -y * u, -y * v, -y], axis=-1)
    m = np.concatenate([r1, r2], axis=1)
    _, _, vh = np.linalg.svd(m)
    hn = vh[:, -1, :].reshape(-1, 3, 3)
    h: F = np.linalg.inv(tp) @ hn @ ti
    out: F = h / np.linalg.norm(h, axis=(1, 2), keepdims=True)
    return out


def fit_homography(img: F, plane: F) -> F:
    out: F = fit_homographies(img[None], plane[None])[0]
    return out


def _map(h: F, pts: F) -> tuple[F, F]:
    """Batched: h (B, 3, 3), pts (B, K, 2) -> plane points (B, K, 2) and w (B, K)."""
    q = np.einsum("bij,bkj->bki", h, _homogeneous(pts))
    w = q[..., 2]
    safe = np.where(np.abs(w) < 1e-15, 1e-15, w)
    return q[..., :2] / safe[..., None], w


def convex_hull(pts: F) -> F:
    """Monotone chain, counter-clockwise in a y-up sense; collinear points dropped."""
    p = sorted({(float(a), float(b)) for a, b in pts})
    if len(p) < 3:
        return np.array(p, dtype=np.float64).reshape(-1, 2)

    def cross(o: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[tuple[float, float]] = []
    for q in p:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], q) <= 0:
            lower.pop()
        lower.append(q)
    upper: list[tuple[float, float]] = []
    for q in reversed(p):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], q) <= 0:
            upper.pop()
        upper.append(q)
    return np.array(lower[:-1] + upper[:-1], dtype=np.float64)


def polygon_area(poly: F) -> float:
    if len(poly) < 3:
        return 0.0
    x, y = poly[:, 0], poly[:, 1]
    return float(abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))) / 2.0)


def _segment_distance(p: F, a: F, b: F) -> float:
    ab = b - a
    t = float(np.clip(np.dot(p - a, ab) / max(float(np.dot(ab, ab)), 1e-12), 0.0, 1.0))
    return float(np.linalg.norm(p - (a + t * ab)))


def in_hull(p: F, hull: F, tolerance: float) -> bool:
    """Inside the convex hull, or within `tolerance` of its boundary."""
    n = len(hull)
    if n < 3:
        return False
    edges = [(hull[i], hull[(i + 1) % n]) for i in range(n)]
    crosses = [(b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) for a, b in edges]
    if all(c >= 0 for c in crosses) or all(c <= 0 for c in crosses):
        return True
    return min(_segment_distance(p, a, b) for a, b in edges) <= tolerance


def _well_spread(img: F, plane: F) -> bool:
    """Some four controls with every three well apart from a line, in both spaces."""
    areas = [polygon_area(convex_hull(img)), polygon_area(convex_hull(plane))]
    if min(areas) <= 1e-9:
        return False

    def tri(p: F, i: int, j: int, k: int) -> float:
        a, b, c = p[i], p[j], p[k]
        return float(abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) / 2.0)

    for quad in combinations(range(len(img)), 4):
        if all(
            tri(p, *t) >= MIN_TRIANGLE_FRACTION * area
            for p, area in ((img, areas[0]), (plane, areas[1]))
            for t in combinations(quad, 3)
        ):
            return True
    return False


# -- noise ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Scene:
    width: int
    height: int
    placement: float
    control_sigma: float
    distortion_px: float | None

    def radial(self, pts: F) -> tuple[F, F]:
        """Unit radial directions and the distortion bound (px) at each point."""
        c = np.array([self.width / 2.0, self.height / 2.0])
        d = pts - c
        r = np.linalg.norm(d, axis=-1)
        rc = float(np.hypot(self.width / 2.0, self.height / 2.0))
        bound = (self.distortion_px or 0.0) * (r / rc) ** 3
        unit = d / np.where(r < 1e-12, 1.0, r)[..., None]
        return unit, bound

    def pixel_variance(self, pts: F) -> F:
        _, bound = self.radial(pts)
        out: F = self.placement**2 + GRID_VARIANCE + bound**2 / 3.0
        return out


def _perturb(
    scene: _Scene, img: F, plane: F, ends: F, components: tuple[Component, ...], n: int
) -> tuple[F, F, F]:
    """`n` draws of the control pixels, control coordinates and endpoint pixels."""
    pts = np.concatenate([img, ends], axis=0)
    shape = (n, *pts.shape)
    noisy = np.broadcast_to(pts, shape).copy()
    noisy_plane = np.broadcast_to(plane, (n, *plane.shape)).copy()
    for i, comp in enumerate(_COMPONENTS):
        if comp not in components:
            continue
        rng = np.random.default_rng([SIMULATION_SEED, i])
        if comp == "placement":
            noisy += rng.normal(0.0, scene.placement, shape)
        elif comp == "resolution":
            noisy += rng.uniform(-0.5, 0.5, shape)
        elif comp == "control_coordinates" and scene.control_sigma > 0:
            noisy_plane += rng.normal(0.0, scene.control_sigma, noisy_plane.shape)
    k = len(img)
    return noisy[:, :k], noisy_plane, noisy[:, k:]


@dataclass(frozen=True)
class _Simulated:
    lengths: F  # (n, M)
    flipped: NDArray[np.bool_]  # (n, M)


def _simulate(
    scene: _Scene, img: F, plane: F, ends: F, components: tuple[Component, ...]
) -> _Simulated:
    ci, cp, ce = _perturb(scene, img, plane, ends, components, SIMULATION_SAMPLES)
    h = fit_homographies(ci, cp)
    _, wc = _map(h, ci)
    q, we = _map(h, ce)
    side = np.sign(np.median(wc, axis=1))
    bad_controls = np.any(np.sign(wc) != side[:, None], axis=1)
    flips = np.sign(we) != side[:, None]
    a, b = q[:, 0::2], q[:, 1::2]
    lengths = np.linalg.norm(a - b, axis=2)
    flipped = flips[:, 0::2] | flips[:, 1::2] | bad_controls[:, None]
    return _Simulated(lengths, flipped)


def _distortion_bounds(scene: _Scene, img: F, plane: F, ends: F, lengths: F) -> F:
    """Largest length change when every point moves by the full declared radial bound, inward
    and outward (a systematic shift, so it is added to the interval, not drawn at random)."""
    out = np.zeros(len(lengths))
    if not scene.distortion_px:
        return out
    for sign in (1.0, -1.0):
        ui, bi = scene.radial(img)
        ue, be = scene.radial(ends)
        h = fit_homography(img + sign * ui * bi[:, None], plane)
        q, _ = _map(h[None], (ends + sign * ue * be[:, None])[None])
        moved = np.linalg.norm(q[0, 0::2] - q[0, 1::2], axis=1)
        out = np.maximum(out, np.abs(moved - lengths))
    return out


def _sd(sim: _Simulated, j: int) -> float:
    ok = ~sim.flipped[:, j]
    if ok.sum() < 2:
        return float("inf")
    return float(np.std(sim.lengths[ok, j], ddof=1))


# -- measure ----------------------------------------------------------------------------------


def _check_bounds(decl: PlaneMeasureDeclaration, width: int, height: int) -> None:
    pts = [c.at for c in decl.controls]
    for s in (*decl.measurements, *decl.checks):
        pts += [s.start, s.end]
    if any(p.x > width or p.y > height for p in pts):
        raise MeasureError("point_out_of_bounds", "A point lies outside the image.")


def _fit(scene: _Scene, img: F, plane: F) -> tuple[PlaneFit, F | None]:
    n = len(img)
    dof = max(0, 2 * n - 8)
    if n < 4:
        return PlaneFit(
            status="abstained", reasons=("too_few_controls",), n_controls=n, degrees_of_freedom=0
        ), None
    if len({tuple(p) for p in img}) < n or len({tuple(p) for p in plane}) < n:
        reason: FitReason = "duplicate_control"
        return PlaneFit(
            status="abstained", reasons=(reason,), n_controls=n, degrees_of_freedom=dof
        ), None
    if not _well_spread(img, plane):
        return PlaneFit(
            status="abstained",
            reasons=("degenerate_controls",),
            n_controls=n,
            degrees_of_freedom=dof,
        ), None
    h = fit_homography(img, plane)
    g = np.asarray(np.linalg.inv(h), dtype=np.float64)
    proj, w = _map(g[None], plane[None])
    resid = img - proj[0]
    # Pixels per plane unit at each control (local area scale of plane -> image).
    eps = 1e-3 * max(float(np.ptp(plane[:, 0])), float(np.ptp(plane[:, 1])), 1e-9)
    px, _ = _map(g[None], (plane + np.array([eps, 0.0]))[None])
    py, _ = _map(g[None], (plane + np.array([0.0, eps]))[None])
    jx, jy = (px[0] - proj[0]) / eps, (py[0] - proj[0]) / eps
    scale2 = np.abs(jx[:, 0] * jy[:, 1] - jx[:, 1] * jy[:, 0])
    var = scene.pixel_variance(img) + scene.control_sigma**2 * scale2
    stat = float(np.sum(np.sum(resid**2, axis=1) / var))
    rms = float(np.sqrt(np.mean(np.sum(resid**2, axis=1))))
    p_value = float(chi2.sf(stat, dof)) if dof > 0 else None
    same_side = bool(np.all(np.sign(w) == np.sign(w[0, 0])))
    if not same_side or (p_value is not None and p_value < CONSISTENCY_ALPHA):
        return PlaneFit(
            status="abstained",
            reasons=("controls_inconsistent",),
            n_controls=n,
            degrees_of_freedom=dof,
            rms_residual_px=rms,
            consistency_p_value=p_value,
        ), None
    return PlaneFit(
        status="fitted",
        n_controls=n,
        degrees_of_freedom=dof,
        rms_residual_px=rms,
        consistency_p_value=p_value,
    ), h


@dataclass(frozen=True)
class _Measured:
    reasons: tuple[LengthReason, ...]
    estimate: LengthEstimate | None


def _measure_segments(
    scene: _Scene, img: F, plane: F, h: F, segs: list[PlaneSegment], extra: list[list[LengthReason]]
) -> list[_Measured]:
    ends = np.array([_xy(p) for s in segs for p in (s.start, s.end)], dtype=np.float64)
    hull = convex_hull(img)
    q, w = _map(h[None], ends[None])
    side = np.sign(np.median(_map(h[None], img[None])[1]))
    total = _simulate(scene, img, plane, ends, _COMPONENTS)
    alone = {c: _simulate(scene, img, plane, ends, (c,)) for c in _COMPONENTS}
    lengths = np.linalg.norm(q[0, 0::2] - q[0, 1::2], axis=1)
    bias = _distortion_bounds(scene, img, plane, ends, lengths)
    out: list[_Measured] = []
    for j in range(len(segs)):
        reasons = list(extra[j])
        pts = ends[2 * j : 2 * j + 2]
        if not all(in_hull(p, hull, HULL_TOLERANCE_PX) for p in pts):
            reasons.append("outside_control_region")
        if np.any(np.sign(w[0, 2 * j : 2 * j + 2]) != side):
            reasons.append("beyond_horizon")
        length = float(lengths[j])
        if float(np.mean(total.flipped[:, j])) > MAX_UNSTABLE_FRACTION:
            reasons.append("unstable_fit")
        sd = _sd(total, j)
        half = Z95 * sd + float(bias[j])
        if not reasons and half > MAX_RELATIVE_HALF_WIDTH * length:
            reasons.append("uncertainty_too_large")
        if reasons:
            out.append(_Measured(tuple(dict.fromkeys(reasons)), None))
            continue
        budget = UncertaintyBudget(
            placement=_sd(alone["placement"], j),
            resolution=_sd(alone["resolution"], j),
            control_coordinates=_sd(alone["control_coordinates"], j),
            distortion_bound=float(bias[j]) if scene.distortion_px is not None else None,
        )
        out.append(
            _Measured(
                (),
                LengthEstimate(
                    length=length,
                    standard_uncertainty=sd,
                    interval_low=max(0.0, length - half),
                    interval_high=length + half,
                    coverage=COVERAGE,
                    budget=budget,
                ),
            )
        )
    return out


def measure_plane(
    decl: PlaneMeasureDeclaration, image: ArtifactRef, width: int, height: int
) -> PlaneMeasurePayload:
    """Fit the plane from the controls and measure every declared length and check."""
    _check_bounds(decl, width, height)
    scene = _Scene(
        width=width,
        height=height,
        placement=decl.placement_sigma_px,
        control_sigma=decl.control_sigma,
        distortion_px=decl.distortion.max_displacement_px if decl.distortion else None,
    )
    img = np.array([_xy(c.at) for c in decl.controls], dtype=np.float64).reshape(-1, 2)
    plane = np.array([(c.x, c.y) for c in decl.controls], dtype=np.float64).reshape(-1, 2)
    fit, h = _fit(scene, img, plane)
    segs: list[PlaneSegment] = [*decl.measurements, *decl.checks]
    declared: dict[str, list[LengthReason]] = {
        "off_plane": ["off_plane_declared"],
        "unknown": ["membership_unknown"],
        "on_plane": [],
    }
    extra = [declared[m.membership] for m in decl.measurements] + [[] for _ in decl.checks]
    if h is None:
        done = [_Measured(("no_plane_fit",), None) for _ in segs]
    else:
        done = _measure_segments(scene, img, plane, h, segs, extra)
    nm = len(decl.measurements)
    checks: list[CheckLengthResult] = []
    for c, r in zip(decl.checks, done[nm:], strict=True):
        status: Literal["agrees", "disagrees", "abstained"] = "abstained"
        if r.estimate is not None:
            lo, hi = r.estimate.interval_low, r.estimate.interval_high
            overlap = c.known_length - c.known_tolerance <= hi and lo <= (
                c.known_length + c.known_tolerance
            )
            status = "agrees" if overlap else "disagrees"
        checks.append(
            CheckLengthResult(
                check_id=c.check_id,
                status=status,
                reasons=r.reasons,
                known_length=c.known_length,
                known_tolerance=c.known_tolerance,
                estimate=r.estimate,
            )
        )
    failed = any(c.status == "disagrees" for c in checks)
    lengths: list[PlaneLength] = []
    for m, r in zip(decl.measurements, done[:nm], strict=True):
        if r.estimate is not None and failed:
            r = _Measured(("check_length_disagreement",), None)
        lengths.append(
            PlaneLength(
                measurement_id=m.measurement_id,
                status="measured" if r.estimate is not None else "abstained",
                reasons=r.reasons,
                estimate=r.estimate,
            )
        )
    return PlaneMeasurePayload(
        image=image,
        unit=decl.unit,
        distortion_declared=decl.distortion is not None,
        method=method(),
        fit=fit,
        measurements=tuple(lengths),
        checks=tuple(checks),
    )
