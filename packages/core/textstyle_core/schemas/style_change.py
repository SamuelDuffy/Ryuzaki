"""Within-account writing-style change contracts (roadmap Phase 04): EXPLORATORY measurements.

A style-change scan is an `AnalysisResult` (feature `style_change_scan`, class
`algorithmic_candidate`) whose payload is a `StyleChangePayload`. It compares one account's
earlier reference interval with its later, time-ordered windows and reports where the writing
pattern moved most. It is a description of a writing pattern, never a takeover, handoff or
identity conclusion: topic, routine, device, editing and export coverage all move it.

Semantics:
- One account (exhibit-scoped ref), one range `[start, end)` split at `reference_end` into the
  reference interval `[start, reference_end)` and the scan interval `[reference_end, end)`.
- Eligible messages are ordered by UTC, then source ordinal. Undated messages are omitted and
  disclosed; assumed (zoneless) times are used only with `include_assumed`.
- Windows are approximately `target_tokens` regex-v1 tokens at whole-message boundaries, built
  separately inside each interval, so the reference fit never depends on scan-interval content.
- The per-boundary statistic is the weighted mean, over feature families, of the average
  absolute difference between the median standardized feature values of the `side_windows`
  windows on each side. Standardization uses reference medians and MADs with fixed floors.
- The run statistic (`scan_value`) is the maximum over eligible boundaries. It is a series-level
  anomaly statistic; only a null calibration can turn it into a flag. No null calibration has
  passed the release gate, so `claim_enabled` is always False and every case result abstains
  with `null_not_calibrated`.
- These results never enter a comparison verdict, the comparison report or its printable
  document (`excluded_from`).
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .evidence import AnalysisResult, MessageRef, _aware_utc, _Frozen

STYLE_CHANGE_PAYLOAD_VERSION: Literal["style-change-v1"] = "style-change-v1"
STYLE_CHANGE_FEATURE = "style_change_scan"
STYLE_CHANGE_WINDOWS_MAX = 400
"""Most windows one scan returns; a larger selection is refused with a narrower-range hint."""

StyleFamily = Literal["length", "casing", "punctuation", "emoji", "function_word"]
STYLE_FAMILIES: tuple[StyleFamily, ...] = (
    "length",
    "casing",
    "punctuation",
    "emoji",
    "function_word",
)
LengthBand = Literal["short", "medium", "long"]
WindowRole = Literal["reference", "scan"]
StyleChangeOutcome = Literal["possible_style_change", "no_supported_change", "abstain"]
StyleChangeAbstention = Literal[
    "insufficient_reference",
    "insufficient_scan",
    "gap_across_candidate",
    "unresolved_chronology",
    "unsupported_length_band",
    "ambiguous_peaks",
    "null_not_calibrated",
    "source_unavailable",
]
BoundaryIneligible = Literal["sparse_window", "coverage", "gap"]
LocalizationStatus = Literal["localized", "ambiguous_peaks", "unresolved_chronology"]
ExclusionCode = Literal[
    "system", "bot", "quote", "forward", "empty", "media", "repeated", "undated", "assumed_time"
]
ConfoundName = Literal["platform", "length", "conversations", "topic", "register", "device"]


class StyleChangeConfig(_Frozen):
    """Frozen scan parameters (pinned in the result's config digest). The defaults are the
    roadmap's starting values; family weights and coverage minimums are set a priori (equal
    weights), not fitted, until a development cohort freezes them."""

    target_tokens: int = Field(default=128, ge=16, le=2048)
    max_message_tokens: int = Field(default=512, ge=1)
    min_window_fraction: float = Field(default=0.5, ge=0.0, le=1.0)
    min_messages_per_window: int = Field(default=5, ge=1)
    min_reference_windows: int = Field(default=8, ge=2)
    side_windows: int = Field(default=4, ge=1)
    clip: float = Field(default=5.0, gt=0)
    """Standardized values are clipped to [-clip, clip]."""
    family_weights: tuple[tuple[StyleFamily, float], ...] = tuple((f, 1.0) for f in STYLE_FAMILIES)
    min_valid_windows_per_side: int = Field(default=3, ge=1)
    """A feature contributes at a boundary when it is defined in this many windows per side."""
    min_family_feature_fraction: float = Field(default=0.5, gt=0.0, le=1.0)
    min_families: int = Field(default=3, ge=1, le=len(STYLE_FAMILIES))
    near_peak_fraction: float = Field(default=0.9, gt=0.0, le=1.0)
    """Boundaries at or above this fraction of the peak are near-peak (region and competition)."""
    max_gap_days: float = Field(default=90.0, gt=0)
    """A boundary whose windows span an inter-message gap longer than this is not scanned."""
    repeat_min_chars: int = Field(default=20, ge=1)
    """A message equal (case and whitespace folded) to an earlier one of this length is a repeat."""
    length_bands: tuple[float, float] = (8.0, 24.0)
    """Median tokens per reference message: below the first is short, from the second long."""

    @model_validator(mode="after")
    def _check(self) -> StyleChangeConfig:
        if tuple(f for f, _ in self.family_weights) != STYLE_FAMILIES:
            raise ValueError("one weight per family, in family order")
        if any(w < 0 for _, w in self.family_weights) or not any(
            w > 0 for _, w in self.family_weights
        ):
            raise ValueError("family weights are non-negative and not all zero")
        if not 0 < self.length_bands[0] < self.length_bands[1]:
            raise ValueError("length bands are increasing")
        return self


class StyleChangeNullStratum(_Frozen):
    """Whole-series maxima of stable same-author histories in one calibration stratum."""

    length_band: LengthBand
    min_eligible_boundaries: int = Field(ge=1)
    max_eligible_boundaries: int = Field(ge=1)
    min_reference_windows: int = Field(ge=1)
    n_histories: int = Field(ge=1)
    n_authors: int = Field(ge=1)
    cutoff: float = Field(ge=0)
    maxima: tuple[float, ...] = Field(min_length=1)
    """Sorted ascending; the null-calibrated score is the share at or above the observed max."""

    @model_validator(mode="after")
    def _check(self) -> StyleChangeNullStratum:
        if self.min_eligible_boundaries > self.max_eligible_boundaries:
            raise ValueError("stratum bounds are ordered")
        if list(self.maxima) != sorted(self.maxima) or len(self.maxima) != self.n_histories:
            raise ValueError("one sorted maximum per history")
        return self


class StyleChangeNull(_Frozen):
    """A null calibration (from a run under artifacts/runs/<run_id>/). The case route has none:
    no calibration has passed the release gate, so case results abstain."""

    run_id: str = Field(min_length=1, max_length=120)
    population: str = Field(min_length=1, max_length=300)
    """Who the stable histories are (named whenever a null-calibrated score is shown)."""
    config_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    """Digest of the `StyleChangeConfig` the maxima were computed with (must match)."""
    localization_margin_windows: int | None = Field(default=None, ge=0)
    """Fitted on a separate labeled calibration subset; None = not fitted."""
    strata: tuple[StyleChangeNullStratum, ...] = Field(min_length=1)


class StyleChangeSelection(_Frozen):
    """The pinned selection: one account, its range and the reference split."""

    account_ref: str = Field(pattern=r"^[0-9a-f]{32}$")
    file_id: str
    start_utc: datetime
    reference_end_utc: datetime
    end_utc: datetime
    include_assumed: bool = False

    _utc = field_validator("start_utc", "reference_end_utc", "end_utc")(_aware_utc)

    @model_validator(mode="after")
    def _check(self) -> StyleChangeSelection:
        if not self.start_utc < self.reference_end_utc < self.end_utc:
            raise ValueError("start < reference_end < end")
        return self


class StyleChangeCounts(_Frozen):
    """Every message of the account in the source scope, once, by what happened to it."""

    n_account_messages: int = Field(ge=0)
    n_outside_range: int = Field(ge=0)
    n_excluded: tuple[tuple[ExclusionCode, int], ...] = ()
    """Messages in range (or undated) not used for text, by pinned rule. `undated` messages are
    omitted wherever they fall; `assumed_time` ones only without `include_assumed`."""
    n_reference_used: int = Field(ge=0)
    n_scan_used: int = Field(ge=0)
    n_reference_dropped_tail: int = Field(ge=0)
    n_scan_dropped_tail: int = Field(ge=0)
    n_capped: int = Field(ge=0)
    """Messages over `max_message_tokens` (counted at the cap)."""
    n_reference_windows: int = Field(ge=0)
    n_reference_windows_usable: int = Field(ge=0)
    n_scan_windows: int = Field(ge=0)
    n_boundaries: int = Field(ge=0)
    n_boundaries_eligible: int = Field(ge=0)
    n_boundaries_ineligible: tuple[tuple[BoundaryIneligible, int], ...] = ()

    @model_validator(mode="after")
    def _check(self) -> StyleChangeCounts:
        windowed = (
            self.n_reference_used
            + self.n_scan_used
            + self.n_reference_dropped_tail
            + self.n_scan_dropped_tail
        )
        if (
            self.n_outside_range + sum(n for _, n in self.n_excluded) + windowed
            != self.n_account_messages
        ):
            raise ValueError("counts must partition the account's messages")
        if self.n_boundaries_eligible + sum(n for _, n in self.n_boundaries_ineligible) != (
            self.n_boundaries
        ):
            raise ValueError("boundary counts must add up")
        return self


class StyleChangeWindow(_Frozen):
    """One window: its source rows in order and descriptive summaries (no text)."""

    index: int = Field(ge=0)
    role: WindowRole
    usable: bool
    """Has at least `min_messages_per_window` messages."""
    n_messages: int = Field(ge=1)
    n_tokens: int = Field(ge=1)
    start_utc: datetime
    end_utc: datetime
    """Times of the first and last message (inclusive; may be equal)."""
    row_indices: tuple[int, ...] = Field(min_length=1)
    """Source ordinals in the payload's exhibit, in scan order."""
    first_ref: MessageRef
    last_ref: MessageRef
    median_tokens_per_message: float
    family_deviation: tuple[tuple[StyleFamily, float | None], ...]
    """Mean absolute standardized deviation from the reference per family (descriptive)."""
    n_conversations: int = Field(ge=1)
    """Activity overlay: distinct conversations. It has no influence on the text score."""

    _utc = field_validator("start_utc", "end_utc")(_aware_utc)

    @model_validator(mode="after")
    def _check(self) -> StyleChangeWindow:
        if len(self.row_indices) != self.n_messages:
            raise ValueError("one row per message")
        if self.start_utc > self.end_utc:
            raise ValueError("a window starts before it ends")
        return self


class StyleChangeBoundary(_Frozen):
    """The boundary before window `index`, with `side_windows` windows on each side."""

    index: int = Field(ge=1)
    statistic: float | None
    """None when too few families are defined. Computed from window order only."""
    family_statistics: tuple[tuple[StyleFamily, float | None], ...]
    eligible: bool
    ineligible_reason: BoundaryIneligible | None = None
    tied_timestamp: bool
    """The messages on either side of the boundary share a UTC instant."""

    @model_validator(mode="after")
    def _check(self) -> StyleChangeBoundary:
        if self.eligible != (self.ineligible_reason is None):
            raise ValueError("an ineligible boundary says why")
        if self.eligible and self.statistic is None:
            raise ValueError("an eligible boundary has a statistic")
        return self


class StyleChangeLocalization(_Frozen):
    """Where the peak sits: the contiguous near-peak region, widened by the calibrated margin."""

    status: LocalizationStatus
    peak_boundary: int = Field(ge=1)
    region_first: int = Field(ge=1)
    region_last: int = Field(ge=1)
    margin_windows: int | None = Field(default=None, ge=0)
    """None = no margin was fitted: the range is the near-peak region only, with no coverage
    claim."""
    range_first: int = Field(ge=1)
    range_last: int = Field(ge=1)
    width_windows: int = Field(ge=1)
    coverage_claim: Literal[False] = False
    """Empirical interval coverage is not claimed until checked on held-out switches."""
    peak_before_utc: datetime
    peak_after_utc: datetime
    """Last message time before and first message time after the peak boundary."""

    _utc = field_validator("peak_before_utc", "peak_after_utc")(_aware_utc)

    @model_validator(mode="after")
    def _check(self) -> StyleChangeLocalization:
        if not self.range_first <= self.region_first <= self.peak_boundary <= self.region_last:
            raise ValueError("the peak is inside its region, inside the range")
        if self.region_last > self.range_last:
            raise ValueError("the range covers the region")
        if self.width_windows != self.range_last - self.range_first + 1:
            raise ValueError("width matches the range")
        return self


class StyleChangeConfound(_Frozen):
    """A factor other than the writer that can move the statistic, reference vs. scan."""

    name: ConfoundName
    status: Literal["measured", "not_measured"]
    reference_value: str | None = Field(default=None, max_length=60)
    scan_value: str | None = Field(default=None, max_length=60)
    unit: str | None = Field(default=None, max_length=40)

    @model_validator(mode="after")
    def _check(self) -> StyleChangeConfound:
        if (self.status == "measured") != (self.reference_value is not None):
            raise ValueError("a measured confound has values; an unmeasured one has none")
        return self


class StyleChangePayload(_Frozen):
    """The style-change feature's payload inside `AnalysisResult` (exploratory)."""

    payload_version: Literal["style-change-v1"] = STYLE_CHANGE_PAYLOAD_VERSION
    exploratory: Literal[True] = True
    claim_enabled: Literal[False] = False
    """No case-facing claim: the release gate has not been met (docs/notes/04-style-change.md)."""
    excluded_from: tuple[Literal["comparison_verdict", "comparison_report"], ...] = (
        "comparison_verdict",
        "comparison_report",
    )
    selection: StyleChangeSelection
    config: StyleChangeConfig
    tokenizer: str
    feature_registry_version: str
    file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    parse_revision: str = Field(pattern=r"^[0-9a-f]{32}$")
    order: Literal["utc_then_source_ordinal"] = "utc_then_source_ordinal"
    counts: StyleChangeCounts
    length_band: LengthBand | None
    """From the reference median tokens per message; None without a usable reference."""
    windows: tuple[StyleChangeWindow, ...] = Field(max_length=STYLE_CHANGE_WINDOWS_MAX)
    boundaries: tuple[StyleChangeBoundary, ...]
    scan_value: float | None
    """Maximum statistic over eligible boundaries (earliest on ties)."""
    localization: StyleChangeLocalization | None
    null_run_id: str | None = None
    null_population: str | None = None
    null_score: float | None = None
    """Share of the matched null stratum's maxima at or above `scan_value` (None: no null)."""
    outcome: StyleChangeOutcome
    abstentions: tuple[StyleChangeAbstention, ...] = ()
    confounds: tuple[StyleChangeConfound, ...]
    topic_overlay: Literal["not_measured"] = "not_measured"

    @model_validator(mode="after")
    def _check(self) -> StyleChangePayload:
        if [w.index for w in self.windows] != list(range(len(self.windows))):
            raise ValueError("windows are indexed in order")
        roles = [w.role for w in self.windows]
        if roles != sorted(roles, key=lambda r: r == "scan"):
            raise ValueError("reference windows come first")
        if (self.outcome == "abstain") != bool(self.abstentions):
            raise ValueError("an abstention says why, and only an abstention does")
        if (self.null_score is None) != (self.null_run_id is None):
            raise ValueError("a null score names its calibration run")
        if self.null_run_id is not None and self.null_population is None:
            raise ValueError("a null calibration names its population")
        if self.outcome != "abstain" and self.null_score is None:
            raise ValueError("a flag or a no-change outcome needs a null calibration")
        return self


class StyleChangeResult(AnalysisResult):
    """`AnalysisResult` with the style-change payload typed (same JSON and `result_id`)."""

    payload: StyleChangePayload  # type: ignore[assignment]
