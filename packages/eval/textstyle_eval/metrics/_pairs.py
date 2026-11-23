"""Pair container, minimum-count rules and MetricRecord builders shared by all metrics.

A pair compares two sides. A positive pair (label 1) has the same author on both sides;
a negative pair (label 0) has two different authors. ``PairSet`` enforces this so that
author counts and author-grouped resampling are well defined.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
from numpy.typing import ArrayLike, NDArray
from textstyle_core.schemas.provenance import MetricDirection, MetricRecord

METRIC_DEFINITION_VERSION = "w1e-1"
PAIR_UNIT = "pair"


@dataclass(frozen=True)
class MinCounts:
    """Explicit minimum-count rules. Below any of them a metric is ``insufficient``.

    Zero denominators are always insufficient regardless of these values.
    """

    # Ranking / rate metrics: positives (same-author pairs) and negatives.
    min_positive_pairs: int = 10
    min_negative_pairs: int = 10
    min_positive_authors: int = 2
    min_negative_authors: int = 2
    # TPR@FPR<=t needs floor(t * n_negatives) >= this, i.e. the FPR budget must allow at
    # least this many false positives. With 1: >=20 negatives for 5%, >=100 for 1%.
    min_allowed_false_positives: int = 1
    # Precision at a fixed threshold needs this many predicted positives.
    min_predicted_positives: int = 1
    # Selective metrics.
    min_eligible_pairs: int = 10
    min_classified_pairs: int = 10
    # Calibration bins with fewer pairs are flagged ``low_n`` (still reported).
    min_bin_pairs: int = 10

    def __post_init__(self) -> None:
        for name, value in self.__dict__.items():
            if value < 1:
                raise ValueError(f"MinCounts.{name} must be >= 1 (zero denominators are never ok)")


DEFAULT_MIN_COUNTS = MinCounts()


@dataclass(frozen=True)
class PairSet:
    """Scored, labelled pairs for one slice of one run.

    scores: model output per pair (higher = more likely same author).
    labels: 1 = same author, 0 = different authors.
    author_a / author_b: author IDs of the two sides (equal iff label is 1).
    abstain: optional bool mask, True where the system returned INCONCLUSIVE.
    pair_ids: optional IDs, used to check alignment in paired comparisons.
    score_semantics: what the score means, e.g. "uncalibrated similarity" (CLAUDE.md rule 5).
    """

    scores: NDArray[np.float64]
    labels: NDArray[np.bool_]
    author_a: NDArray[np.str_]
    author_b: NDArray[np.str_]
    score_semantics: str
    slice: str = "all"
    abstain: NDArray[np.bool_] | None = None
    pair_ids: NDArray[np.str_] | None = None
    _n_authors: int = field(init=False, repr=False, compare=False)

    @classmethod
    def from_arrays(
        cls,
        scores: ArrayLike,
        labels: ArrayLike,
        author_a: ArrayLike,
        author_b: ArrayLike,
        *,
        score_semantics: str,
        slice: str = "all",
        abstain: ArrayLike | None = None,
        pair_ids: ArrayLike | None = None,
    ) -> PairSet:
        s = np.asarray(scores, dtype=np.float64).reshape(-1)
        raw_labels = np.asarray(labels).reshape(-1)
        if raw_labels.size and not np.isin(raw_labels, (0, 1)).all():
            raise ValueError("labels must be 0/1 or bool")
        return cls(
            scores=s,
            labels=raw_labels.astype(bool),
            author_a=np.asarray(author_a, dtype=str).reshape(-1),
            author_b=np.asarray(author_b, dtype=str).reshape(-1),
            score_semantics=score_semantics,
            slice=slice,
            abstain=None if abstain is None else np.asarray(abstain, dtype=bool).reshape(-1),
            pair_ids=None if pair_ids is None else np.asarray(pair_ids, dtype=str).reshape(-1),
        )

    def __post_init__(self) -> None:
        n = self.scores.shape[0]
        arrays: list[tuple[str, NDArray[Any] | None]] = [
            ("labels", self.labels),
            ("author_a", self.author_a),
            ("author_b", self.author_b),
            ("abstain", self.abstain),
            ("pair_ids", self.pair_ids),
        ]
        for name, arr in arrays:
            if arr is not None and arr.shape != (n,):
                raise ValueError(f"{name} has shape {arr.shape}, expected ({n},)")
        if not np.isfinite(self.scores).all():
            raise ValueError("scores must be finite")
        if not self.score_semantics:
            raise ValueError("score_semantics is required")
        same = self.author_a == self.author_b
        if (same != self.labels).any():
            raise ValueError(
                "label 1 requires author_a == author_b and label 0 requires them to differ"
            )
        object.__setattr__(
            self, "_n_authors", int(np.unique(np.concatenate([self.author_a, self.author_b])).size)
        )

    @property
    def n_pairs(self) -> int:
        return int(self.scores.shape[0])

    @property
    def n_authors(self) -> int:
        return self._n_authors

    @property
    def n_pos(self) -> int:
        return int(self.labels.sum())

    @property
    def n_neg(self) -> int:
        return self.n_pairs - self.n_pos

    def authors_in(self, mask: NDArray[np.bool_]) -> int:
        """Distinct authors over both sides of the pairs selected by ``mask``."""
        return int(np.unique(np.concatenate([self.author_a[mask], self.author_b[mask]])).size)

    def take(self, idx: NDArray[np.intp]) -> PairSet:
        """Subset/replicate pairs by integer index (used by the bootstraps)."""
        return PairSet(
            scores=self.scores[idx],
            labels=self.labels[idx],
            author_a=self.author_a[idx],
            author_b=self.author_b[idx],
            score_semantics=self.score_semantics,
            slice=self.slice,
            abstain=None if self.abstain is None else self.abstain[idx],
            pair_ids=None if self.pair_ids is None else self.pair_ids[idx],
        )


def class_count_problems(pairs: PairSet, mc: MinCounts) -> list[str]:
    """Reasons a metric needing both classes is not estimable (empty list = fine)."""
    problems = []
    n_pos, n_neg = pairs.n_pos, pairs.n_neg
    if n_pos < mc.min_positive_pairs:
        problems.append(f"positive pairs {n_pos} < min_positive_pairs {mc.min_positive_pairs}")
    if n_neg < mc.min_negative_pairs:
        problems.append(f"negative pairs {n_neg} < min_negative_pairs {mc.min_negative_pairs}")
    pos_auth = pairs.authors_in(pairs.labels)
    if pos_auth < mc.min_positive_authors:
        problems.append(
            f"positive authors {pos_auth} < min_positive_authors {mc.min_positive_authors}"
        )
    neg_auth = pairs.authors_in(~pairs.labels)
    if neg_auth < mc.min_negative_authors:
        problems.append(
            f"negative authors {neg_auth} < min_negative_authors {mc.min_negative_authors}"
        )
    return problems


def make_record(
    pairs: PairSet,
    *,
    metric_id: str,
    human_title: str,
    direction: MetricDirection,
    defined_at: str,
    value: float | None = None,
    problems: list[str] | None = None,
    numerator: float | None = None,
    denominator: float | None = None,
    threshold_source: str | None = None,
    warnings: list[str] | None = None,
) -> MetricRecord:
    """Build a MetricRecord; any ``problems`` make it ``insufficient`` with value None."""
    warns = list(warnings or [])
    if problems:
        status = "insufficient"
        value = None
        warns = [f"insufficient: {p}" for p in problems] + warns
    elif value is None or not np.isfinite(value):
        # Defensive: a computation that yields no finite number is never reported as ok.
        status = "insufficient"
        value = None
        warns.append("insufficient: metric not finite")
    else:
        status = "ok"
        value = float(value)
    return MetricRecord(
        metric_id=metric_id,
        human_title=human_title,
        direction=direction,
        value=value,
        result_status=status,
        numerator=numerator,
        denominator=denominator,
        statistical_unit=PAIR_UNIT,
        slice=pairs.slice,
        threshold_source=threshold_source,
        score_semantics=pairs.score_semantics,
        n_authors=pairs.n_authors,
        n_pairs=pairs.n_pairs,
        defined_at=f"textstyle_eval.metrics.{defined_at}@{METRIC_DEFINITION_VERSION}",
        warnings=warns,
    )


def fmt_rate(t: float) -> str:
    """0.05 -> '0p05' for metric IDs."""
    return f"{t:g}".replace(".", "p")
