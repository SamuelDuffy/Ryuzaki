"""Writing-feature profile contracts (roadmap Phase 09, handoff 1).

A writing-feature profile is an `AnalysisResult` (feature `writing_features`, class
`derived_measurement`) whose payload is a `WritingFeaturesPayload`. It describes observable
writing habits of the selected messages. It makes no claim of uniqueness, identification,
authorship or likelihood ratio, and it has no reference cohort (`reference` is always
`no_comparable_reference` in this version).

Semantics:
- One row per enabled registry feature, in registry order. A row pools the registry's own
  (numerator, denominator) pairs over the messages where the denominator is positive. The
  denominator is the registry's: messages, token-bearing messages, cased letters or word
  tokens, as `denominator_unit` says. A feature with no applicable message, or that the
  declared language does not support, is `unavailable`: its numbers are null, never zero.
- Stability compares two chronological halves of equal size, taken from messages with a usable
  time. Each side shows its numerator, denominator and rate. Uncertainty is estimated only when
  every half has enough blocks of messages; otherwise it says `cannot_estimate` and why.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .evidence import AnalysisResult, MessageRef, Timestamp, _aware_utc, _Frozen

WRITING_FEATURES_PAYLOAD_VERSION: Literal["writing-features-v1"] = "writing-features-v1"
WRITING_FEATURES_FEATURE = "writing_features"

EligibilityPolicy = Literal["scoring_eligible", "all_messages"]
"""`scoring_eligible`: messages the style pipeline would score (system, bot, empty, media,
forwarded and fully quoted messages are excluded; quoted lines inside a message are dropped
before measuring). `all_messages`: every parsed message, text as imported."""

FeatureStatus = Literal["available", "unavailable"]
UnavailableReason = Literal[
    "no_applicable_messages", "language_not_declared", "language_not_supported"
]
Applicability = Literal["applicable", "not_applicable", "all"]
StabilityStatus = Literal["available", "insufficient_dated_messages"]
UncertaintyState = Literal["estimated", "cannot_estimate"]
UncertaintyReason = Literal["too_few_blocks", "feature_unavailable", "undefined_in_resamples"]
NotClaimed = Literal["uniqueness", "identification", "authorship", "likelihood_ratio"]

STATEMENT = (
    "Descriptive profile of observed writing habits in the selected messages. It does not "
    "show uniqueness, identify a person, support an authorship conclusion or give a "
    "likelihood ratio."
)


class WritingPolicy(_Frozen):
    """What was measured: the message policy, the time policy and the declared language."""

    eligibility: EligibilityPolicy
    include_assumed_times: bool = False
    """Stability uses explicit times; assumed times (zoneless, read as UTC) only when set."""
    language: str | None = Field(default=None, pattern=r"^[a-z]{2,3}$")
    """The examiner-declared language of the writing. Nothing is detected: a language-bound
    feature is unavailable unless the declared language is the one its word list serves."""


class ExclusionCount(_Frozen):
    reason: str = Field(min_length=1, max_length=40)
    count: int = Field(gt=0)


class WritingVolume(_Frozen):
    """What the rows are computed over."""

    n_parsed_in_scope: int = Field(ge=0)
    n_eligible: int = Field(ge=0)
    n_excluded: int = Field(ge=0)
    exclusions: tuple[ExclusionCount, ...] = ()
    n_tokens: int = Field(ge=0)
    """Word tokens in the eligible messages (registry tokenizer)."""
    n_accounts: int = Field(ge=0)
    """Distinct accounts among the eligible messages."""

    @model_validator(mode="after")
    def _check(self) -> WritingVolume:
        if self.n_eligible + self.n_excluded != self.n_parsed_in_scope:
            raise ValueError("eligible and excluded messages must add up to the messages in scope")
        if sum(x.count for x in self.exclusions) != self.n_excluded:
            raise ValueError("exclusion counts must add up to n_excluded")
        return self


class FeatureRow(_Frozen):
    """One registry feature over the eligible messages."""

    name: str = Field(min_length=1, max_length=60)
    group: str = Field(min_length=1, max_length=30)
    definition: str = Field(min_length=1, max_length=600)
    version: str = Field(min_length=1, max_length=10)
    """The registry's per-feature definition version."""
    units: str = Field(min_length=1, max_length=60)
    denominator_unit: str = Field(min_length=1, max_length=40)
    language: str | None = None
    """The language the feature's word list serves; None = language-independent."""
    statistic: Literal["pooled_ratio"] = "pooled_ratio"
    """Sum of numerators over sum of denominators, across the applicable messages."""
    status: FeatureStatus
    reason: UnavailableReason | None = None
    numerator: float | None = None
    denominator: float | None = None
    rate: float | None = None
    n_eligible: int = Field(ge=0)
    n_applicable: int = Field(ge=0)
    n_not_applicable: int = Field(ge=0)
    thin: bool
    """Fewer applicable messages than the declared minimum (`thin_below`)."""

    @model_validator(mode="after")
    def _check(self) -> FeatureRow:
        if self.n_applicable + self.n_not_applicable != self.n_eligible:
            raise ValueError("applicable and not applicable must add up to the eligible messages")
        if self.status == "available":
            if self.reason is not None or None in (self.numerator, self.denominator, self.rate):
                raise ValueError("an available row has numbers and no reason")
            if not self.denominator or self.denominator <= 0 or self.n_applicable == 0:
                raise ValueError("an available row has a positive denominator")
        elif self.reason is None or any(
            v is not None for v in (self.numerator, self.denominator, self.rate)
        ):
            raise ValueError("an unavailable row has a reason and no numbers")
        return self


class HalfSide(_Frozen):
    """One chronological half for one feature."""

    numerator: float | None = None
    denominator: float | None = None
    rate: float | None = None
    n_applicable: int = Field(ge=0)

    @model_validator(mode="after")
    def _check(self) -> HalfSide:
        have = [v is not None for v in (self.numerator, self.denominator, self.rate)]
        if any(have) != all(have):
            raise ValueError("a side has all its numbers or none")
        if all(have) and (not self.denominator or self.denominator <= 0):
            raise ValueError("a side with numbers has a positive denominator")
        return self


class HalfDifferenceUncertainty(_Frozen):
    """Block-bootstrap interval of the (second minus first) difference, or why none exists."""

    state: UncertaintyState
    reason: UncertaintyReason | None = None
    level: float | None = None
    lower: float | None = None
    upper: float | None = None

    @model_validator(mode="after")
    def _check(self) -> HalfDifferenceUncertainty:
        est = self.state == "estimated"
        if est != (self.reason is None):
            raise ValueError("only a state that cannot estimate has a reason")
        if est != all(v is not None for v in (self.level, self.lower, self.upper)):
            raise ValueError("an estimate has level and bounds, and nothing else does")
        return self


class StabilityRow(_Frozen):
    name: str = Field(min_length=1, max_length=60)
    first: HalfSide
    second: HalfSide
    difference: float | None = None
    """second.rate minus first.rate; null unless both sides have a rate."""
    uncertainty: HalfDifferenceUncertainty

    @model_validator(mode="after")
    def _check(self) -> StabilityRow:
        both = self.first.rate is not None and self.second.rate is not None
        if both != (self.difference is not None):
            raise ValueError("a difference needs both rates, and only then exists")
        return self


class HalfSpan(_Frozen):
    n_messages: int = Field(ge=0)
    start_utc: datetime | None = None
    end_utc: datetime | None = None

    _utc = field_validator("start_utc", "end_utc")(_aware_utc)


class StabilityMethod(_Frozen):
    """The predeclared rules, echoed so the result is reproducible."""

    split: Literal["equal_halves_by_time_rank"] = "equal_halves_by_time_rank"
    """Eligible messages with a usable time, ordered by time, exhibit and row; the first and
    last floor(n/2) form the halves. With an odd count the middle message is in neither."""
    min_messages_per_half: int
    blocks_per_half: int
    min_messages_per_block: int
    interval: Literal["block_bootstrap_percentile"] = "block_bootstrap_percentile"
    level: float
    replicates: int
    seed: int


class StabilitySection(_Frozen):
    status: StabilityStatus
    reason: str | None = Field(default=None, max_length=80)
    method: StabilityMethod
    n_dated_used: int = Field(ge=0)
    n_undated_or_unusable: int = Field(ge=0)
    """Eligible messages with no usable time (unknown, or assumed when not included)."""
    n_dropped_middle: int = Field(ge=0)
    first_half: HalfSpan
    second_half: HalfSpan
    rows: tuple[StabilityRow, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> StabilitySection:
        if (self.status == "available") != (self.reason is None):
            raise ValueError("only a section that is not available has a reason")
        if self.status != "available" and self.rows:
            raise ValueError("an unavailable stability section has no rows")
        return self


class WritingFeaturesPayload(_Frozen):
    payload_version: Literal["writing-features-v1"] = WRITING_FEATURES_PAYLOAD_VERSION
    registry_version: str = Field(min_length=1, max_length=10)
    scope_of_claim: Literal["descriptive_only"] = "descriptive_only"
    not_claimed: tuple[NotClaimed, ...] = (
        "uniqueness",
        "identification",
        "authorship",
        "likelihood_ratio",
    )
    statement: str = STATEMENT
    reference: Literal["no_comparable_reference"] = "no_comparable_reference"
    policy: WritingPolicy
    thin_below: int = Field(ge=1)
    volume: WritingVolume
    features: tuple[FeatureRow, ...]
    stability: StabilitySection

    @model_validator(mode="after")
    def _check(self) -> WritingFeaturesPayload:
        if self.statement != STATEMENT:
            raise ValueError("the descriptive-only statement is fixed")
        names = [r.name for r in self.features]
        if len(set(names)) != len(names):
            raise ValueError("feature rows are unique")
        if any(r.n_eligible != self.volume.n_eligible for r in self.features):
            raise ValueError("every row covers the eligible messages")
        if self.stability.rows and [r.name for r in self.stability.rows] != names:
            raise ValueError("stability rows follow the feature rows")
        return self


SENSITIVITY_VERSION: Literal["reuse-sensitivity-v1"] = "reuse-sensitivity-v1"
"""Versions the exclusion policy below, separately from the profile payload and the reuse engine."""
SensitivityMode = Literal["exclude_verified_reuse"]
ReuseExclusionClass = Literal["exact", "normalized", "near_copy", "template"]
SENSITIVITY_STATEMENT = (
    "Sensitivity view: the same descriptive profile recomputed without complete messages that "
    "carry verified reused passages. It shows how much recurring text drives each rate. It is "
    "not a correction and not a comparison reference."
)


class SensitivityPolicy(_Frozen):
    """The declared exclusion policy. A message is excluded whole when it carries at least one
    verified reused passage, whatever the passage's length or share of the message."""

    mode: SensitivityMode = "exclude_verified_reuse"
    version: Literal["reuse-sensitivity-v1"] = SENSITIVITY_VERSION
    unit: Literal["complete_message"] = "complete_message"
    classes: tuple[Literal["exact", "normalized", "near_copy"], ...] = (
        "exact",
        "normalized",
        "near_copy",
    )
    templates: Literal["excluded"] = "excluded"
    """Messages whose only reuse is a recurring template are excluded too (class `template`)."""
    precedence: tuple[ReuseExclusionClass, ...] = ("exact", "normalized", "near_copy", "template")
    """A message is counted once, under the first class in this order that applies to it."""
    reuse_revision: str = Field(min_length=1, max_length=10)
    near_copy_enabled: bool
    reuse_partial: bool
    """True when the reuse search was bounded, so some reused messages may not be excluded."""
    reuse_partial_reasons: tuple[str, ...] = ()


class SensitivityExclusion(_Frozen):
    reuse_class: ReuseExclusionClass
    count: int = Field(ge=0)


class SensitivitySlice(_Frozen):
    """Exclusion and denominators for one slice: the whole scope, or one account."""

    account_ref: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    """None for the whole scope."""
    n_baseline_eligible: int = Field(ge=0)
    n_excluded: int = Field(ge=0)
    n_retained: int = Field(ge=0)
    exclusions: tuple[SensitivityExclusion, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> SensitivitySlice:
        if self.n_baseline_eligible != self.n_excluded + self.n_retained:
            raise ValueError("retained plus excluded equals the baseline eligible messages")
        if sum(e.count for e in self.exclusions) != self.n_excluded:
            raise ValueError("exclusions by class add up to the excluded messages")
        return self


class WritingSensitivity(_Frozen):
    """The sensitivity profile beside the baseline. `profile` has the baseline's shape (rows,
    volume, stability) over the retained messages; its volume lists the exclusions as
    `verified_reuse`."""

    payload_version: Literal["writing-features-sensitivity-v1"] = "writing-features-sensitivity-v1"
    scope_of_claim: Literal["descriptive_only"] = "descriptive_only"
    statement: str = SENSITIVITY_STATEMENT
    policy: SensitivityPolicy
    config_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    slices: tuple[SensitivitySlice, ...]
    """The whole scope first, then one slice per account (ordered by account ref)."""
    profile: WritingFeaturesPayload

    @model_validator(mode="after")
    def _check(self) -> WritingSensitivity:
        if self.statement != SENSITIVITY_STATEMENT:
            raise ValueError("the sensitivity statement is fixed")
        if not self.slices or self.slices[0].account_ref is not None:
            raise ValueError("the first slice is the whole scope")
        if self.slices[0].n_retained != self.profile.volume.n_eligible:
            raise ValueError("the profile covers the retained messages")
        return self


class WritingFeaturesResult(AnalysisResult):
    """`AnalysisResult` with the writing-features payload typed (same JSON and `result_id`)."""

    payload: WritingFeaturesPayload  # type: ignore[assignment]


class WritingFeatureRecord(_Frozen):
    """One message's measurement for one feature: metadata and numbers, never text."""

    ref: MessageRef
    account_ref: str = Field(pattern=r"^[0-9a-f]{32}$")
    timestamp: Timestamp
    numerator: float
    denominator: float
    applicable: bool
    """False when the denominator is 0: the message is counted as a missing observation."""
