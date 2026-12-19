"""Single-plane photogrammetry contracts (BT04, experimental).

The examiner marks, on one image exhibit, control points that lie on one scene plane and whose
plane coordinates are known (in one declared unit), and the endpoints of lengths to measure on
that plane. Points are `Point`s on the original pixel grid of the image (the same grid as an
`ImageLocator` region). A plane homography is fitted from the controls only; independently
known check lengths are never used in the fit and are reported separately.

Every length carries a 95% interval that propagates control and endpoint placement (declared
by the examiner), the integer pixel grid, the declared control-coordinate uncertainty and, when
declared, a bound on lens distortion (as a systematic shift). A length is withheld
(`abstained`, with fixed reason codes) when the controls are too few, degenerate or mutually
inconsistent, when an endpoint is not declared on the plane, lies outside the controlled
region or beyond the plane's horizon, when the interval is too wide to be useful, or when a
held-out check length disagrees.

A single image cannot show that an endpoint lies on the plane: membership is the examiner's
declaration. Results are `derived_measurement`s with payload status `experimental`; they are
measurements under stated assumptions, never conclusions.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .artifacts import ArtifactRef, Point
from .evidence import AnalysisResult, _Frozen

PLANE_MEASURE_FEATURE = "plane_measurement"
PLANE_MEASURE_PAYLOAD_VERSION: Literal["plane-measure-v1"] = "plane-measure-v1"
PLANE_POINT_ID_PATTERN = r"^[A-Za-z0-9_.-]{1,40}$"
PLANE_CONTROLS_MAX = 20
PLANE_MEASUREMENTS_MAX = 20
PLANE_CHECKS_MAX = 20
PLANE_COORD_MAX = 1e6

LengthUnit = Literal["mm", "cm", "m", "in", "ft"]
PlaneMembership = Literal["on_plane", "unknown", "off_plane"]
"""The examiner's declaration for a measurement: only `on_plane` lengths are measured."""
DistortionBasis = Literal["calibration_report", "lens_profile", "examiner_estimate"]

FitReason = Literal[
    "too_few_controls",
    "degenerate_controls",
    "controls_inconsistent",
    "duplicate_control",
]
"""Why no plane was fitted: fewer than four controls; no four controls (in pixels and in plane
coordinates) with every three well apart from a line; the controls' residuals exceed what the
declared uncertainties explain (a control off the plane, a wrong coordinate or undeclared
distortion); two controls at the same pixel or the same plane coordinate."""
LengthReason = Literal[
    "no_plane_fit",
    "off_plane_declared",
    "membership_unknown",
    "outside_control_region",
    "beyond_horizon",
    "unstable_fit",
    "uncertainty_too_large",
    "check_length_disagreement",
]
"""Why a length was withheld: no plane; the examiner declared an endpoint off the plane, or did
not declare it on the plane; an endpoint lies outside the controls' convex hull in the image
(extrapolation); an endpoint maps beyond the plane's horizon; the fit flips across the horizon
under the declared noise; the 95% interval's half-width exceeds the predeclared fraction of the
length; a held-out check length disagreed (measurements only)."""


class LensDistortionDeclaration(_Frozen):
    """A bound on uncorrected radial lens distortion: at most `max_displacement_px` pixels at
    the image corner, growing with the cube of the distance from the image centre. Treated as
    a systematic bound added to each interval (the image is not undistorted)."""

    max_displacement_px: float = Field(ge=0, le=200)
    basis: DistortionBasis


class PlaneControlPoint(_Frozen):
    """A control point: where it is in the image and its known plane coordinates."""

    point_id: str = Field(pattern=PLANE_POINT_ID_PATTERN)
    at: Point
    x: float = Field(ge=-PLANE_COORD_MAX, le=PLANE_COORD_MAX)
    y: float = Field(ge=-PLANE_COORD_MAX, le=PLANE_COORD_MAX)


class PlaneSegment(_Frozen):
    """Two endpoints in the image (start != end)."""

    start: Point
    end: Point

    @model_validator(mode="after")
    def _distinct(self) -> PlaneSegment:
        if self.start == self.end:
            raise ValueError("a segment has two different endpoints")
        return self


class MeasurementDeclaration(PlaneSegment):
    measurement_id: str = Field(pattern=PLANE_POINT_ID_PATTERN)
    membership: PlaneMembership


class CheckLengthDeclaration(PlaneSegment):
    """An independently known length on the plane, withheld from the fit. `known_tolerance` is
    the half-width of its own measurement uncertainty, in the declared unit."""

    check_id: str = Field(pattern=PLANE_POINT_ID_PATTERN)
    known_length: float = Field(gt=0, le=PLANE_COORD_MAX)
    known_tolerance: float = Field(ge=0, le=PLANE_COORD_MAX)


class PlaneMeasureDeclaration(_Frozen):
    """Everything the examiner declares for one plane measurement."""

    unit: LengthUnit
    placement_sigma_px: float = Field(gt=0, le=50)
    """Standard deviation of the examiner's point placement, per axis, in original pixels."""
    control_sigma: float = Field(ge=0, le=PLANE_COORD_MAX)
    """Standard deviation of each control's known plane coordinates, per axis, in `unit`."""
    distortion: LensDistortionDeclaration | None = None
    controls: tuple[PlaneControlPoint, ...] = Field(max_length=PLANE_CONTROLS_MAX)
    measurements: tuple[MeasurementDeclaration, ...] = Field(
        default=(), max_length=PLANE_MEASUREMENTS_MAX
    )
    checks: tuple[CheckLengthDeclaration, ...] = Field(default=(), max_length=PLANE_CHECKS_MAX)

    @model_validator(mode="after")
    def _ids(self) -> PlaneMeasureDeclaration:
        ids = [c.point_id for c in self.controls]
        ids += [m.measurement_id for m in self.measurements] + [c.check_id for c in self.checks]
        if len(ids) != len(set(ids)):
            raise ValueError("every control, measurement and check has its own id")
        if not self.measurements and not self.checks:
            raise ValueError("at least one measurement or check")
        return self


# -- results ----------------------------------------------------------------------------------


class UncertaintyBudget(_Frozen):
    """Standard uncertainty of a length from each random source alone (same unit), by
    simulation, and the systematic distortion bound added linearly to the interval."""

    placement: float = Field(ge=0)
    resolution: float = Field(ge=0)
    control_coordinates: float = Field(ge=0)
    distortion_bound: float | None = Field(default=None, ge=0)
    """Largest length change from the declared distortion bound; None when none was declared
    (then distortion is not accounted for)."""


class LengthEstimate(_Frozen):
    """The length, the standard uncertainty of its random sources, and the 95% interval
    (length +/- 1.96 x standard uncertainty + distortion bound)."""

    length: float = Field(ge=0)
    standard_uncertainty: float = Field(ge=0)
    interval_low: float
    interval_high: float
    coverage: float = Field(gt=0, lt=1)
    budget: UncertaintyBudget

    @model_validator(mode="after")
    def _ordered(self) -> LengthEstimate:
        if not self.interval_low <= self.length <= self.interval_high:
            raise ValueError("the interval contains the length")
        return self


class PlaneFit(_Frozen):
    status: Literal["fitted", "abstained"]
    reasons: tuple[FitReason, ...] = ()
    n_controls: int = Field(ge=0)
    degrees_of_freedom: int = Field(ge=0)
    """2 x controls - 8: zero means the fit has no redundancy and its consistency is untested."""
    rms_residual_px: float | None = Field(default=None, ge=0)
    consistency_p_value: float | None = Field(default=None, ge=0, le=1)

    @model_validator(mode="after")
    def _why(self) -> PlaneFit:
        if (self.status == "abstained") != bool(self.reasons):
            raise ValueError("an abstained fit says why, and only an abstained one")
        return self


class PlaneLength(_Frozen):
    """One measurement's result."""

    measurement_id: str = Field(pattern=PLANE_POINT_ID_PATTERN)
    status: Literal["measured", "abstained"]
    reasons: tuple[LengthReason, ...] = ()
    estimate: LengthEstimate | None = None

    @model_validator(mode="after")
    def _why(self) -> PlaneLength:
        if (self.status == "abstained") != bool(self.reasons):
            raise ValueError("an abstained length says why, and only an abstained one")
        if (self.status == "measured") != (self.estimate is not None):
            raise ValueError("a measured length has an estimate, and only a measured one")
        return self


class CheckLengthResult(_Frozen):
    """A held-out check: the length measured from the fit against the known length. `agrees`
    when the known length +/- its tolerance overlaps the 95% interval."""

    check_id: str = Field(pattern=PLANE_POINT_ID_PATTERN)
    status: Literal["agrees", "disagrees", "abstained"]
    reasons: tuple[LengthReason, ...] = ()
    known_length: float = Field(gt=0)
    known_tolerance: float = Field(ge=0)
    estimate: LengthEstimate | None = None


class PlaneMeasureMethod(_Frozen):
    """The predeclared settings every result was computed with."""

    model: Literal["planar_homography_dlt"] = "planar_homography_dlt"
    coverage: float
    simulation_samples: int
    simulation_seed: int
    consistency_alpha: float
    max_relative_half_width: float
    min_triangle_fraction: float
    hull_tolerance_px: float
    max_unstable_fraction: float


class PlaneMeasurePayload(_Frozen):
    version: Literal["plane-measure-v1"] = PLANE_MEASURE_PAYLOAD_VERSION
    status: Literal["experimental"] = "experimental"
    image: ArtifactRef
    unit: LengthUnit
    distortion_declared: bool
    method: PlaneMeasureMethod
    fit: PlaneFit
    measurements: tuple[PlaneLength, ...]
    checks: tuple[CheckLengthResult, ...]


class PlaneMeasureResult(AnalysisResult):
    """`AnalysisResult` with the plane-measurement payload typed (same JSON and `result_id`)."""

    payload: PlaneMeasurePayload  # type: ignore[assignment]
