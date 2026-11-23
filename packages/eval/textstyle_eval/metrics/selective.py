"""Coverage, abstention and selective risk for a system that can return INCONCLUSIVE.

Outline 09A.2:
  COVERAGE       = classified / total eligible pairs
  ABSTENTION     = inconclusive / total eligible pairs
  SELECTIVE RISK = errors / classified pairs (conditional error)
The abstention decision comes from ``PairSet.abstain`` (no mask = nothing abstained).
Classified pairs are predicted positive when ``score >= threshold``.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from textstyle_core.schemas.provenance import MetricRecord

from textstyle_eval.metrics._pairs import DEFAULT_MIN_COUNTS, MinCounts, PairSet, make_record


@dataclass(frozen=True)
class SelectiveResult:
    coverage: MetricRecord
    abstention: MetricRecord
    selective_risk: MetricRecord

    def records(self) -> list[MetricRecord]:
        return [self.coverage, self.abstention, self.selective_risk]


def selective_metrics(
    pairs: PairSet,
    threshold: float,
    *,
    threshold_source: str,
    min_counts: MinCounts = DEFAULT_MIN_COUNTS,
) -> SelectiveResult:
    if not threshold_source:
        raise ValueError("threshold_source is required")
    n = pairs.n_pairs
    abstain = pairs.abstain if pairs.abstain is not None else np.zeros(n, dtype=bool)
    classified = ~abstain
    n_cls = int(classified.sum())
    n_abs = n - n_cls
    pred = pairs.scores >= threshold
    errors = int((classified & (pred != pairs.labels)).sum())
    src = f"{threshold_source}; threshold={threshold!r}"

    elig_problems = []
    if n < min_counts.min_eligible_pairs:
        elig_problems.append(
            f"eligible pairs {n} < min_eligible_pairs {min_counts.min_eligible_pairs}"
        )
    cls_problems = []
    if n_cls < min_counts.min_classified_pairs:
        cls_problems.append(
            f"classified pairs {n_cls} < min_classified_pairs {min_counts.min_classified_pairs}"
        )

    return SelectiveResult(
        coverage=make_record(
            pairs,
            metric_id="coverage",
            human_title="Coverage (classified / eligible)",
            direction="higher_is_better",
            defined_at="selective.selective_metrics",
            value=n_cls / n if n else None,
            problems=elig_problems,
            numerator=n_cls,
            denominator=n,
        ),
        abstention=make_record(
            pairs,
            metric_id="abstention_rate",
            human_title="Abstention rate (inconclusive / eligible)",
            direction="lower_is_better",
            defined_at="selective.selective_metrics",
            value=n_abs / n if n else None,
            problems=elig_problems,
            numerator=n_abs,
            denominator=n,
        ),
        selective_risk=make_record(
            pairs,
            metric_id="selective_risk",
            human_title="Selective risk (errors / classified)",
            direction="lower_is_better",
            defined_at="selective.selective_metrics",
            value=errors / n_cls if n_cls else None,
            problems=cls_problems,
            numerator=errors,
            denominator=n_cls,
            threshold_source=src,
        ),
    )
