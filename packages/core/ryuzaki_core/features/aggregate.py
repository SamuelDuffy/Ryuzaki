"""Robust corpus-level aggregation of per-message features (outline 07.5).

For each feature, messages whose denominator is 0 are "not applicable" and are
excluded from the statistics; their share is reported as `<feature>.missing`.
A statistic with no applicable message is None, never 0, NaN or Inf.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np

from ..schemas import Corpus, Message
from .registry import FEATURES, REGISTRY_VERSION, extract_message

_QUANTILES = {"median": 0.5, "q25": 0.25, "q75": 0.75}


@dataclass(frozen=True)
class AggregatedFeatures:
    """Feature statistics for one collection of messages. Contains no raw text."""

    values: dict[str, float | None]
    n_messages: int
    registry_version: str = REGISTRY_VERSION


def stat_names() -> tuple[str, ...]:
    """Ordered names of the distance-relevant statistics, e.g. 'char_count.median'."""
    return tuple(f"{f.name}.{agg}" for f in FEATURES for agg in f.aggregations)


def missing_names() -> tuple[str, ...]:
    return tuple(f"{f.name}.missing" for f in FEATURES)


def _finite_or_none(x: float) -> float | None:
    return x if np.isfinite(x) else None


def aggregate_texts(texts: Iterable[str]) -> AggregatedFeatures:
    per_message = [extract_message(t) for t in texts]
    n = len(per_message)
    values: dict[str, float | None] = {}
    for spec in FEATURES:
        pairs = [m[spec.name] for m in per_message]
        applicable = [(num, den) for num, den in pairs if den > 0]
        values[f"{spec.name}.missing"] = (n - len(applicable)) / n if n else None
        ratios = [num / den for num, den in applicable]
        for agg in spec.aggregations:
            key = f"{spec.name}.{agg}"
            if not applicable:
                values[key] = None
            elif agg == "pooled":
                den_sum = sum(den for _, den in applicable)
                values[key] = _finite_or_none(sum(num for num, _ in applicable) / den_sum)
            else:
                q = float(np.quantile(np.asarray(ratios, dtype=np.float64), _QUANTILES[agg]))
                values[key] = _finite_or_none(q)
    return AggregatedFeatures(values=values, n_messages=n)


def aggregate_messages(messages: Iterable[Message]) -> AggregatedFeatures:
    return aggregate_texts(m.text for m in messages)


def aggregate_corpus(corpus: Corpus) -> AggregatedFeatures:
    return aggregate_messages(corpus.messages)
