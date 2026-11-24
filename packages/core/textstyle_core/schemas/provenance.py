"""Run manifests and metric records (outline 22.1, 22A.2, 22A.3, 22A.4).

Unknown provenance values are None, never guessed (CLAUDE.md rule 3).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ARTIFACT_SCHEMA_VERSION = "1"

RunCategory = Literal["EXPLORE", "VALIDATE", "SEALED_TEST", "EXTERNAL_TEST", "DEMO_FIXTURE"]
MetricStatus = Literal["ok", "insufficient", "unavailable"]
MetricDirection = Literal["higher_is_better", "lower_is_better"]


class RunManifest(BaseModel):
    """Immutable configuration and lineage for one run (outline 22A.2 + 22.1)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: str = Field(min_length=1)
    run_category: RunCategory
    artifact_schema_version: str = ARTIFACT_SCHEMA_VERSION

    experiment_id: str | None = None
    hypothesis_id: str | None = None
    generated_at_utc: datetime | None = None
    git_sha: str | None = None
    dirty_tree: bool | None = None
    docker_image_digest: str | None = None
    python_version: str | None = None
    torch_version: str | None = None
    hardware_summary: str | None = None
    dataset_source: str | None = None
    # Cross-domain runs: where comparators were FIT (train split), when it differs from
    # dataset_source (where pairs were evaluated).
    fit_dataset_source: str | None = None
    fit_split_manifest_hash: str | None = None
    dataset_version: str | None = None
    source_rights_decision_id: str | None = None
    raw_data_hash_or_approved_fingerprint: str | None = None
    author_assignment_hash: str | None = None
    pair_sampler_version: str | None = None
    pair_manifest_hash: str | None = None
    split_manifest_hash: str | None = None
    group_bootstrap_config: dict[str, Any] | None = None
    seed: int | None = None
    training_author_count: int | None = Field(default=None, ge=0)
    val_author_count: int | None = Field(default=None, ge=0)
    test_author_count: int | None = Field(default=None, ge=0)
    test_pair_count: int | None = Field(default=None, ge=0)
    preproc_revision: str | None = None
    feature_revision: str | None = None
    encoder_revision_and_weight_hash: dict[str, str] | None = None
    tokenizer_revision: str | None = None
    window_strategy: str | None = None
    thresholds_and_selection_split: dict[str, Any] | None = None
    calibration_method: str | None = None
    calibration_population: str | None = None
    positive_prevalence: float | None = Field(default=None, ge=0.0, le=1.0)
    inference_timing_procedure: str | None = None
    metric_definition_version: str | None = None
    code_artifact_hash: str | None = None
    dependency_lock_hash: str | None = None

    @model_validator(mode="after")
    def _thresholds_not_from_test(self) -> RunManifest:
        # CLAUDE.md rule 2: thresholds come from validation only.
        sel = self.thresholds_and_selection_split
        if sel is not None and sel.get("selection_split") == "test":
            raise ValueError("thresholds must not be selected on the test split")
        return self


class MetricRecord(BaseModel):
    """One metric value with its denominators and provenance (outline 22A.4)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    metric_id: str = Field(min_length=1)
    human_title: str = Field(min_length=1)
    direction: MetricDirection
    value: float | None
    result_status: MetricStatus
    numerator: float | None = None
    denominator: float | None = None
    statistical_unit: str
    slice: str
    threshold_source: str | None = None
    score_semantics: str | None = None
    ci_lower: float | None = None
    ci_upper: float | None = None
    estimation_method: str | None = None
    n_authors: int = Field(ge=0)
    n_pairs: int = Field(ge=0)
    source_artifact_hash: str | None = None
    defined_at: str | None = None
    warnings: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _value_matches_status(self) -> MetricRecord:
        if self.result_status == "ok":
            if self.value is None:
                raise ValueError("status 'ok' requires a value")
            if self.value != self.value or self.value in (float("inf"), float("-inf")):
                raise ValueError("metric value must be finite")
        elif self.value is not None:
            raise ValueError(f"status '{self.result_status}' requires value=None")
        if (self.ci_lower is None) != (self.ci_upper is None):
            raise ValueError("ci_lower and ci_upper must both be set or both be None")
        return self
