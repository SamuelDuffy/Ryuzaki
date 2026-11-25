"""Quality gates, component scores and the user-facing comparison report."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

REPORT_SCHEMA_VERSION = "1.1"  # 1.1: + optional log10_likelihood_ratio (2026-11-25)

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

    @model_validator(mode="after")
    def _check_semantics(self) -> ComparisonReport:
        if self.calibrated_score is not None and not self.calibration_population:
            raise ValueError("calibrated_score requires a named calibration_population")
        if self.log10_likelihood_ratio is not None and not self.calibration_population:
            raise ValueError("log10_likelihood_ratio requires a named calibration_population")
        if self.decision == "INCONCLUSIVE" and not self.abstention_reason:
            raise ValueError("INCONCLUSIVE requires an abstention_reason")
        if self.decision != "INCONCLUSIVE" and self.abstention_reason is not None:
            raise ValueError("abstention_reason is only valid for INCONCLUSIVE")
        insufficient = not (self.quality_a.sufficient and self.quality_b.sufficient)
        if insufficient and self.decision != "INCONCLUSIVE":
            raise ValueError("insufficient input must yield INCONCLUSIVE")
        return self
