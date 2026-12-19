"""Evidence fragility contracts (examination review ER03).

A fragility run re-runs one supported, deterministic case analysis under perturbations that
the examiner declares up front, and reports for each one whether the analysis' single
declared quantity moved beyond a declared tolerance, and which exhibit (and which input inside
it) drove the move.

- The plan (`FragilityPlan`) is frozen before anything is computed: the analysis input, the
  tolerance and every perturbation. Its `plan_id` is the digest of all of it. No perturbation
  is added, dropped or chosen after the baseline is seen.
- An analysis is reached through an adapter (`textstyle_core.fragility.FragilityAdapter`) that
  turns the input plus at most one perturbation into an `AnalysisOutcome`: the quantity (or an
  abstention with fixed reason codes), the eligible sample sizes, the analysis version, and
  the per-exhibit parts the quantity is made of. Two adapters exist:
  - `plane_measurement` (BT04): one length measured on several image views of the same scene
    plane, combined across views by inverse-variance weighting. Perturbations: exclude a
    view (exhibit), exclude one control point of a view, set the placement uncertainty.
  - `timeline_counts` (Phase 02): the counted records, or the largest local-bucket count, of a
    timeline scope. Perturbations: exclude an exhibit, change the display zone, include or
    leave out assumed (zoneless) times.
- Every outcome is a `derived_measurement` and the run is descriptive. "Beyond tolerance" says
  that this quantity moved more than the examiner's declared tolerance under that change; it
  says nothing about which hypothesis is true and is never a conclusion.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator

from .artifacts import ArtifactRef
from .evidence import (
    DIGEST_ID_PATTERN,
    EVIDENCE_CASE_ID_PATTERN,
    EVIDENCE_FILE_ID_PATTERN,
    SHA256_PATTERN,
    CoverageCount,
    _aware_utc,
    _Frozen,
    digest_id,
)
from .photogrammetry import PLANE_POINT_ID_PATTERN, LengthUnit, PlaneMeasureDeclaration
from .timeline import TimelineGranularity

FRAGILITY_SCHEMA_VERSION: Literal["fragility-v1"] = "fragility-v1"
FRAGILITY_VIEWS_MAX = 8
FRAGILITY_PERTURBATIONS_MAX = 40
FRAGILITY_TIMELINE_FILES_MAX = 100

FragilityAnalysis = Literal["plane_measurement", "timeline_counts"]

# -- perturbations ----------------------------------------------------------------------------


class ExcludeExhibit(_Frozen):
    """Re-run without one exhibit (a view for `plane_measurement`, a source for
    `timeline_counts`)."""

    kind: Literal["exclude_exhibit"] = "exclude_exhibit"
    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)


class ExcludeControl(_Frozen):
    """`plane_measurement` only: re-run without one control point of one view."""

    kind: Literal["exclude_control"] = "exclude_control"
    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    point_id: str = Field(pattern=PLANE_POINT_ID_PATTERN)


class SetPlacementSigma(_Frozen):
    """`plane_measurement` only: re-run with this placement uncertainty (px) in one view
    (`file_id`) or, without one, in every view."""

    kind: Literal["placement_sigma"] = "placement_sigma"
    value_px: float = Field(gt=0, le=50)
    file_id: str | None = Field(default=None, pattern=EVIDENCE_FILE_ID_PATTERN)


class SetTimezone(_Frozen):
    """`timeline_counts` only: re-run with another IANA display zone."""

    kind: Literal["timezone"] = "timezone"
    timezone: str = Field(min_length=1, max_length=64)


class SetIncludeAssumed(_Frozen):
    """`timeline_counts` only: re-run counting (or not counting) assumed times."""

    kind: Literal["include_assumed"] = "include_assumed"
    value: bool


Perturbation = Annotated[
    ExcludeExhibit | ExcludeControl | SetPlacementSigma | SetTimezone | SetIncludeAssumed,
    Field(discriminator="kind"),
]

# -- analysis inputs --------------------------------------------------------------------------


class PlaneView(_Frozen):
    """One image of the scene plane with the examiner's BT04 declaration for it."""

    image: ArtifactRef
    declaration: PlaneMeasureDeclaration


class PlaneFragilityInput(_Frozen):
    """The same length (`measurement_id`, declared in every view) measured on several views
    and combined by inverse-variance weighting of the views that measured it."""

    analysis: Literal["plane_measurement"] = "plane_measurement"
    measurement_id: str = Field(pattern=PLANE_POINT_ID_PATTERN)
    views: tuple[PlaneView, ...] = Field(min_length=1, max_length=FRAGILITY_VIEWS_MAX)

    @model_validator(mode="after")
    def _check(self) -> PlaneFragilityInput:
        ids = [v.image.file_id for v in self.views]
        if len(set(ids)) != len(ids):
            raise ValueError("each view must be a different exhibit")
        if len({v.declaration.unit for v in self.views}) != 1:
            raise ValueError("every view must declare the same unit")
        for v in self.views:
            if not any(m.measurement_id == self.measurement_id for m in v.declaration.measurements):
                raise ValueError("every view must declare the measurement")
        return self

    @property
    def unit(self) -> LengthUnit:
        return self.views[0].declaration.unit


TimelineQuantity = Literal["counted_records", "peak_bucket_count"]
"""`counted_records`: records counted in the range under the time policy;
`peak_bucket_count`: the largest local-bucket count (the earliest bucket on a tie)."""


class TimelineFragilityInput(_Frozen):
    """A timeline scope and policy, as `GET /timeline` takes them."""

    analysis: Literal["timeline_counts"] = "timeline_counts"
    quantity: TimelineQuantity = "peak_bucket_count"
    file_ids: tuple[str, ...] = Field(default=(), max_length=FRAGILITY_TIMELINE_FILES_MAX)
    """Exhibits in scope; empty for every message exhibit of the case."""
    account_refs: tuple[Annotated[str, Field(pattern=DIGEST_ID_PATTERN)], ...] = Field(
        default=(), max_length=100
    )
    start: datetime | None = None
    end: datetime | None = None
    timezone: str = Field(default="UTC", min_length=1, max_length=64)
    granularity: TimelineGranularity = "day"
    include_assumed: bool = False

    _utc = field_validator("start", "end")(_aware_utc)

    @model_validator(mode="after")
    def _check(self) -> TimelineFragilityInput:
        if len(set(self.file_ids)) != len(self.file_ids):
            raise ValueError("an exhibit is listed twice")
        if self.start is not None and self.end is not None and self.start >= self.end:
            raise ValueError("start must be before end")
        return self


AnalysisInput = Annotated[
    PlaneFragilityInput | TimelineFragilityInput, Field(discriminator="analysis")
]

_ALLOWED: dict[str, frozenset[str]] = {
    "plane_measurement": frozenset({"exclude_exhibit", "exclude_control", "placement_sigma"}),
    "timeline_counts": frozenset({"exclude_exhibit", "timezone", "include_assumed"}),
}


class Tolerance(_Frozen):
    """The largest change of the quantity the examiner declares immaterial, in its unit."""

    absolute: float = Field(ge=0, le=1e9)
    unit: str = Field(min_length=1, max_length=20)


class FragilityPlan(_Frozen):
    """Everything a fragility run computes, declared before the baseline is seen."""

    schema_version: Literal["fragility-v1"] = FRAGILITY_SCHEMA_VERSION
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    input: AnalysisInput
    tolerance: Tolerance
    perturbations: tuple[Perturbation, ...] = Field(
        min_length=1, max_length=FRAGILITY_PERTURBATIONS_MAX
    )

    @model_validator(mode="after")
    def _check(self) -> FragilityPlan:
        allowed = _ALLOWED[self.input.analysis]
        if any(p.kind not in allowed for p in self.perturbations):
            raise ValueError("a perturbation is not supported by this analysis")
        keys = [p.model_dump_json() for p in self.perturbations]
        if len(set(keys)) != len(keys):
            raise ValueError("a perturbation is declared twice")
        if isinstance(self.input, PlaneFragilityInput):
            if self.tolerance.unit != self.input.unit:
                raise ValueError("the tolerance must be in the views' unit")
            for ref in (v.image for v in self.input.views):
                if ref.case_id != self.case_id:
                    raise ValueError("a view belongs to another case")
        elif self.tolerance.unit != "records":
            raise ValueError("a timeline tolerance is in records")
        return self

    def plan_id(self) -> str:
        return digest_id(self.model_dump(mode="json"))


# -- outcomes ---------------------------------------------------------------------------------

OutcomeReason = Literal[
    # plane_measurement
    "no_view_measured",
    "view_abstained",
    "view_excluded",
    # timeline_counts
    "no_dated_record",
    "source_unavailable",
    "too_many_buckets",
    "invalid_timezone",
]
"""`no_view_measured`: no view measured the length; `view_abstained`: at least one view withheld
its length (BT04 reason codes are on the part); `view_excluded`: the perturbation removed a
view; `no_dated_record`: nothing to count; `source_unavailable`: an exhibit could not be read;
`too_many_buckets` / `invalid_timezone`: the timeline refused the zone or range."""


class OutcomePart(_Frozen):
    """One exhibit's share of the quantity: for `plane_measurement` the view's weighted length
    (weight share times its length, so the parts sum to the combined length), for
    `timeline_counts` the exhibit's records in the counted range or peak bucket."""

    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    status: Literal["included", "abstained", "excluded"]
    reasons: tuple[str, ...] = ()
    value: float | None = None
    """The exhibit's own value: the view's length, or the exhibit's count."""
    standard_uncertainty: float | None = Field(default=None, ge=0)
    weight_share: float | None = Field(default=None, ge=0, le=1)
    contribution: float = 0.0
    eligible: tuple[CoverageCount, ...] = ()
    """The exhibit's own sample sizes (controls used, records counted)."""


class AnalysisOutcome(_Frozen):
    """One evaluation of the analysis: the baseline or one perturbation."""

    status: Literal["computed", "abstained"]
    reasons: tuple[OutcomeReason, ...] = ()
    value: float | None = None
    standard_uncertainty: float | None = Field(default=None, ge=0)
    unit: str = Field(min_length=1, max_length=20)
    detail: str | None = Field(default=None, max_length=60)
    """A label of where the value sits (the peak bucket's local label), never message text."""
    eligible: tuple[CoverageCount, ...]
    parts: tuple[OutcomePart, ...]
    analysis_version: str = Field(min_length=1, max_length=200)
    """Adapter and method revisions the value was computed with."""
    config_sha256: str = Field(pattern=SHA256_PATTERN)
    """Digest of the exact evaluated input (after the perturbation)."""

    @model_validator(mode="after")
    def _check(self) -> AnalysisOutcome:
        if (self.status == "computed") != (self.value is not None):
            raise ValueError("a computed outcome has a value, an abstained one has none")
        return self


Verdict = Literal["within_tolerance", "beyond_tolerance", "status_changed", "not_comparable"]
"""`status_changed`: one of baseline and perturbed abstained and the other did not;
`not_comparable`: both abstained."""


class FragilityDriver(_Frozen):
    """What drove a change: the excluded exhibit (and control point), or for a parameter
    change the exhibit whose part moved most. `same_source_as` names other exhibits of the
    case with byte-identical content (one source counted twice); `source_relation` says how
    that was established."""

    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    point_id: str | None = Field(default=None, pattern=PLANE_POINT_ID_PATTERN)
    basis: Literal["excluded_input", "largest_part_change"]
    same_source_as: tuple[str, ...] = ()
    source_relation: Literal["identical_bytes"] = "identical_bytes"


class PerturbationOutcome(_Frozen):
    perturbation: Perturbation
    outcome: AnalysisOutcome
    change: float | None = None
    """Perturbed value minus baseline value (both computed), in the quantity's unit."""
    verdict: Verdict
    driver: FragilityDriver | None = None


class FragilityRun(_Frozen):
    """One stored fragility run. Descriptive `derived_measurement`s; never a conclusion."""

    schema_version: Literal["fragility-v1"] = FRAGILITY_SCHEMA_VERSION
    run_id: str = Field(pattern=DIGEST_ID_PATTERN)
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    snapshot_id: str = Field(pattern=DIGEST_ID_PATTERN)
    plan_id: str = Field(pattern=DIGEST_ID_PATTERN)
    plan: FragilityPlan
    adapter_revision: str = Field(min_length=1, max_length=200)
    created_at: datetime
    observation_class: Literal["derived_measurement"] = "derived_measurement"
    status: Literal["descriptive"] = "descriptive"
    experimental: bool
    """True when the analysis itself is experimental (BT04 photogrammetry)."""
    baseline: AnalysisOutcome
    perturbations: tuple[PerturbationOutcome, ...]
    n_beyond_tolerance: int = Field(ge=0)
    n_status_changed: int = Field(ge=0)

    _utc = field_validator("created_at")(_aware_utc)

    @model_validator(mode="after")
    def _check(self) -> FragilityRun:
        if self.plan.plan_id() != self.plan_id or self.plan.case_id != self.case_id:
            raise ValueError("the run does not match its plan")
        if tuple(p.perturbation for p in self.perturbations) != self.plan.perturbations:
            raise ValueError("the run must evaluate exactly the planned perturbations")
        if self.n_beyond_tolerance != sum(
            p.verdict == "beyond_tolerance" for p in self.perturbations
        ) or self.n_status_changed != sum(
            p.verdict == "status_changed" for p in self.perturbations
        ):
            raise ValueError("the counts do not match the outcomes")
        return self
