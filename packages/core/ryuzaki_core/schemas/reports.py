"""Quality gates, component scores and the user-facing comparison report."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

REPORT_SCHEMA_VERSION = "1.6"
# 1.1: + optional log10_likelihood_ratio (2026-11-25)
# 1.2: + optional case_validation (2026-11-25, approved by the owner)
# 1.3: + optional style_features (2026-11-26, approved by the owner)
# 1.4: + optional log10_lr_bounds, mismatch_conditions; CaseValidation + optional cllr_min,
#      cllr_cal (2026-12-09, approved by the owner; docs/notes/I1.md). Older reports stay valid.
# 1.5: + optional eligibility (T03, docs/notes/T03.md): one validation-eligibility state per
#      applicable case condition. Older reports stay valid and read as "not recorded".
# 1.6: + eligibility condition "conversation" and abstention reasons
#      same_conversation_not_validated / conversation_separation_unknown (forum route; owner
#      decision 2026-12-14, docs/notes/forum-same-conversation.md). Older reports stay valid.

NotValidatedReason = Literal[
    "not_validated_register",
    "time_gap_not_validated",
    "language_not_validated",
    # schema 1.5, T03:
    "time_gap_unknown",
    "message_counts_not_validated",
    "genre_not_confirmed",
    "coverage_metadata_missing",
    "evidence_not_comparable",
    # schema 1.6, forum same-conversation condition:
    "same_conversation_not_validated",
    "conversation_separation_unknown",
]
"""Abstention reasons (schema 1.4, 1.5) for a case outside the validated conditions (rule 6)."""

Decision = Literal["SUPPORTS", "INCONSISTENT", "INCONCLUSIVE"]

# CLAUDE.md rule 5: a raw cosine is never a probability.
ScoreSemantics = Literal[
    "uncalibrated_similarity",
    "uncalibrated_distance",
    "calibrated_probability",
]


class QualityReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    eligible_messages: int = Field(ge=0)
    total_tokens: int = Field(ge=0)
    n_windows: int = Field(ge=0)
    languages: dict[str, int] = Field(default_factory=dict)
    excluded_reason_counts: dict[str, int] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    sufficient: bool
    # Optional corpus statistics (outline 06.5); None when not computed.
    n_total_messages: int | None = Field(default=None, ge=0)
    unique_words: int | None = Field(default=None, ge=0)
    n_conversations: int | None = Field(default=None, ge=0)
    time_span_seconds: float | None = Field(default=None, ge=0.0)


class ComponentScore(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(min_length=1)
    version: str = Field(min_length=1)
    raw_score: float | None
    score_semantics: ScoreSemantics
    n_windows: int = Field(ge=0)
    """Windows scored; 0 for corpus-level scorers, which set n_messages instead."""
    n_messages: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _components_are_uncalibrated(self) -> ComponentScore:
        if self.score_semantics == "calibrated_probability":
            raise ValueError("component scores are raw; only fusion output may be calibrated")
        return self


class ValidatedRate(BaseModel):
    """A rate measured on validation pairs, with an author-grouped bootstrap CI (rule 7).
    value is None when there were too few pairs or authors to measure it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    value: float | None = Field(default=None, ge=0.0, le=1.0)
    ci_lower: float | None = Field(default=None, ge=0.0, le=1.0)
    ci_upper: float | None = Field(default=None, ge=0.0, le=1.0)
    numerator: int = Field(ge=0)
    denominator: int = Field(ge=0)


class OutcomeRates(BaseModel):
    """How often each decision was given for one kind of validation pair."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    n_authors: int = Field(ge=0)
    n_pairs: int = Field(ge=0)
    supports: ValidatedRate
    inconclusive: ValidatedRate
    inconsistent: ValidatedRate
    misleading_lr: ValidatedRate
    """Same author: LR < 1 (points away from the truth). Different authors: LR > 1."""


class CaseValidation(BaseModel):
    """Performance of THIS method, with THESE thresholds, on validation data matching the case's
    conditions (register and message counts). Every number traces to `validated_run`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    writing_register: str = Field(min_length=1)
    calibration_population: str = Field(min_length=1)
    validated_run: str = Field(min_length=1)
    condition_known_messages: int = Field(ge=1)
    condition_questioned_messages: int = Field(ge=1)
    case_known_messages: int = Field(ge=0)
    case_questioned_messages: int = Field(ge=0)
    same_author: OutcomeRates
    different_author: OutcomeRates
    cllr: float | None = Field(default=None, ge=0.0)
    """Log-likelihood-ratio cost in bits on this condition (lower is better; 1 = uninformative)."""
    cllr_min: float | None = Field(default=None, ge=0.0)
    """Discrimination part of Cllr: Cllr after the best monotone (PAV) recalibration (1.4)."""
    cllr_cal: float | None = None
    """Calibration part of Cllr: cllr - cllr_min (1.4)."""
    note: str


class LrBounds(BaseModel):
    """The log10 LR range the validation data empirically support (ELUB). Reported next to the
    LR, never applied to it: an LR outside the range rests on extrapolation by the calibration.
    Measured on the calibration half of `source_run` for the stated condition."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    method: Literal["elub"] = "elub"
    lower: float = Field(le=0.0)
    upper: float = Field(ge=0.0)
    source_run: str = Field(min_length=1)
    condition_known_messages: int | None = Field(default=None, ge=1)
    """None when pooled over every size the route serves (the condition had no own bound)."""
    condition_questioned_messages: int | None = Field(default=None, ge=1)
    n_same_pairs: int = Field(ge=1)
    n_diff_pairs: int = Field(ge=1)
    n_authors: int = Field(ge=1)


class DecisionRates(BaseModel):
    """Decision rates for one kind of validation pair in a mismatch cell (R7)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    n_authors: int = Field(ge=0)
    n_pairs: int = Field(ge=0)
    supports: ValidatedRate
    inconclusive: ValidatedRate
    inconsistent: ValidatedRate


MismatchAxis = Literal["register", "time_gap", "short_questioned", "language"]
CellShortfall = Literal[
    "too_few_validation_authors",
    "error_rate_above_ceiling",
    "support_threshold_above_lr_bound",
]


class _Cell(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    axis: MismatchAxis
    cell: str = Field(min_length=1)
    """The condition, e.g. "> 18 months" or "5 questioned messages"."""
    writing_register: str = Field(min_length=1)
    source_analysis: str = Field(min_length=1)


class ValidatedCell(_Cell):
    status: Literal["validated"] = "validated"
    same_author: DecisionRates | None
    different_author: DecisionRates | None


class NotValidatedCell(_Cell):
    status: Literal["not_validated"] = "not_validated"
    reasons: list[CellShortfall] = Field(min_length=1)
    same_author: DecisionRates | None
    different_author: DecisionRates | None


class NoDataCell(_Cell):
    """No validation pairs exist for this condition."""

    status: Literal["no_data"] = "no_data"


MismatchCell = Annotated[
    ValidatedCell | NotValidatedCell | NoDataCell, Field(discriminator="status")
]


EligibilityState = Literal[
    "validated",
    "outside_validated_scope",
    "insufficient_validation_data",
    "unknown_case_conditions",
]
"""validated: the case's condition was validated. outside_validated_scope: validation measured
it and an error rate is above the ceiling. insufficient_validation_data: too few validation
authors, no pairs, or coverage not recorded. unknown_case_conditions: the case does not show
which condition it is in (e.g. no dates, a challenged genre)."""

EligibilityCondition = Literal[
    "language",
    "writing_register",
    "genre_declaration",
    "calibration_population",
    "message_counts",
    "time_gap",
    "evidence_quality",
    "conversation",
]

Withheld = Literal["SUPPORTS", "INCONSISTENT", "LIKELIHOOD_RATIO"]


class ErrorRate(BaseModel):
    """One error type measured for a condition, with the distinct authors behind it (rule 7)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    rate: ValidatedRate
    n_authors: int = Field(ge=0)


class ConditionEligibility(BaseModel):
    """Whether one condition of this case is inside what validation covered (schema 1.5)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    condition: EligibilityCondition
    state: EligibilityState
    reason: str = Field(min_length=1)
    """Machine code for the state, e.g. "dates_missing", "too_few_validation_authors"."""
    detail: str = Field(min_length=1)
    source: str | None = None
    """The study the state and rates come from (artifact path or validated run); None if none."""
    false_supports: ErrorRate | None = None
    """Different-author validation pairs answered SUPPORTS, where measured."""
    false_inconsistent: ErrorRate | None = None
    """Same-author validation pairs answered INCONSISTENT, where measured."""
    withholds: list[Withheld] = Field(default_factory=list)
    """What this condition does not allow the report to give."""


class GenreCheck(BaseModel):
    """The declared kind of writing against the automatic check (schema 1.5)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    declared: str | None
    detected_known: str
    detected_questioned: str
    challenged: bool
    """Both sides' checks agree with each other and not with the declared genre."""
    confirmed: bool
    """The examiner confirmed the declared genre for this comparison (recorded with it)."""


class Eligibility(BaseModel):
    """Validation eligibility of this case, condition by condition (schema 1.5, T03)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    coverage_metadata: bool
    """False when the model profile was built before validation coverage was recorded."""
    conditions: list[ConditionEligibility]
    genre_check: GenreCheck | None = None


DifferenceAssessment = Literal["similar", "within_normal_variation", "unusually_different"]


class StyleFeature(BaseModel):
    """One readable style habit, compared between the two sides. Illustration for the examiner,
    not an input to the likelihood ratio."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(min_length=1)
    label: str = Field(min_length=1)
    units: str = Field(min_length=1)
    value_known: float
    value_questioned: float
    percentile_known: float = Field(ge=0.0, le=100.0)
    """Where the value sits in the reference population (0-100)."""
    percentile_questioned: float = Field(ge=0.0, le=100.0)
    difference: DifferenceAssessment
    """Against same-author pairs in validation: similar (<= median difference within one
    writer), within_normal_variation (<= 90th percentile), unusually_different (above it)."""
    shared_unusual: bool
    """Both sides in the same 10% tail of the reference population and not unusually different."""
    validated_auc: float = Field(ge=0.0, le=1.0)
    validated_auc_ci_lower: float = Field(ge=0.0, le=1.0)
    validated_auc_ci_upper: float = Field(ge=0.0, le=1.0)
    validated_n_authors: int = Field(ge=1)


class StyleFeatures(BaseModel):
    """Readable features confirmed on held-out validation authors for this genre."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    writing_register: str = Field(min_length=1)
    source_analysis: str = Field(min_length=1)
    features: list[StyleFeature]
    note: str


class ComparisonReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: str = REPORT_SCHEMA_VERSION
    decision: Decision
    abstention_reason: str | None = None
    components: list[ComponentScore]
    calibrated_score: float | None = Field(default=None, ge=0.0, le=1.0)
    log10_likelihood_ratio: float | None = None
    """Validation-calibrated log10 LR: log10 P(evidence | same author) / P(evidence | a
    different member of `calibration_population`). Forensic output; never a probability."""
    calibration_population: str | None = None
    quality_a: QualityReport
    quality_b: QualityReport
    model_versions: dict[str, str]
    limitations: list[str]
    case_validation: CaseValidation | None = None
    """Validation performance under the case's conditions (schema 1.2); None if unavailable."""
    style_features: StyleFeatures | None = None
    """Readable style habits compared (schema 1.3); illustration only, not the LR's basis."""
    log10_lr_bounds: LrBounds | None = None
    """What the validation data support for this route and condition (schema 1.4)."""
    mismatch_conditions: list[MismatchCell] | None = None
    """Validation cells this case falls in beyond its size condition (schema 1.4, R7)."""
    eligibility: Eligibility | None = None
    """Validation eligibility per case condition (schema 1.5); None = not recorded."""

    @model_validator(mode="after")
    def _check_semantics(self) -> ComparisonReport:
        if self.calibrated_score is not None and not self.calibration_population:
            raise ValueError("calibrated_score requires a named calibration_population")
        if self.log10_likelihood_ratio is not None and not self.calibration_population:
            raise ValueError("log10_likelihood_ratio requires a named calibration_population")
        if self.log10_lr_bounds is not None and self.log10_likelihood_ratio is None:
            raise ValueError("log10_lr_bounds requires a log10_likelihood_ratio")
        if self.decision == "INCONCLUSIVE" and not self.abstention_reason:
            raise ValueError("INCONCLUSIVE requires an abstention_reason")
        if self.decision != "INCONCLUSIVE" and self.abstention_reason is not None:
            raise ValueError("abstention_reason is only valid for INCONCLUSIVE")
        conds = self.eligibility.conditions if self.eligibility else []
        withheld = {w for c in conds for w in c.withholds}
        if self.decision in withheld:
            raise ValueError(f"eligibility withholds {self.decision}")
        if "LIKELIHOOD_RATIO" in withheld and self.log10_likelihood_ratio is not None:
            raise ValueError("eligibility withholds the likelihood ratio")
        insufficient = not (self.quality_a.sufficient and self.quality_b.sufficient)
        if insufficient and self.decision != "INCONCLUSIVE":
            raise ValueError("insufficient input must yield INCONCLUSIVE")
        return self
