"""Benchmark run configuration (YAML -> RunConfig)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator
from textstyle_core.schemas import RunCategory, Split

ComparatorKind = Literal[
    "char_ngram",
    "stylometry",
    "stylometry_within_topic",
    "stylo_diff_lr",
    "luar",
    "star",
    "luar_snorm",
    "star_snorm",
    "mock",
]


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ComparatorConfig(_Strict):
    """One comparator (experiment arm). `params` are passed to its constructor/windowing."""

    id: str = Field(min_length=1, pattern=r"^[A-Za-z0-9_.-]+$")  # e.g. "E0"
    kind: ComparatorKind
    params: dict[str, Any] = Field(default_factory=dict)


class BootstrapConfig(_Strict):
    n_resamples: int = Field(default=1000, ge=10)
    seed: int = 0
    ci_level: float = Field(default=0.95, gt=0.0, lt=1.0)


class RunConfig(_Strict):
    run_name: str = Field(min_length=1, pattern=r"^[A-Za-z0-9_.-]+$")
    run_category: RunCategory
    hypothesis_id: str | None = None
    dataset_config: Path
    """A W1-F dataset config (datasets/configs/*.yaml), resolved against base_dir."""
    fit_dataset_config: Path | None = None
    """Cross-domain: fit comparators on THIS dataset's train split instead (e.g. Reddit),
    then evaluate pairs from `dataset_config`. None = fit and evaluate on the same dataset."""
    eval_split: Split = "val"
    comparators: tuple[ComparatorConfig, ...] = Field(min_length=1)
    max_fprs: tuple[float, ...] = (0.05, 0.01)
    bootstrap: BootstrapConfig = BootstrapConfig()

    @model_validator(mode="after")
    def _check(self) -> RunConfig:
        # CLAUDE.md rule 2 / outline 22A.3: the test split is only touched by a sealed run.
        if self.eval_split == "test" and self.run_category != "SEALED_TEST":
            raise ValueError("eval_split 'test' requires run_category SEALED_TEST")
        if self.run_category == "SEALED_TEST" and self.eval_split != "test":
            raise ValueError("SEALED_TEST runs must evaluate the test split")
        ids = [c.id for c in self.comparators]
        if len(ids) != len(set(ids)):
            raise ValueError("comparator ids must be unique")
        if not all(0.0 < f < 1.0 for f in self.max_fprs):
            raise ValueError("max_fprs must be in (0, 1)")
        return self


def load_run_config(path: Path) -> RunConfig:
    return RunConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
