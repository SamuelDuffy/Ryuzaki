"""Calibration metrics: Brier, log loss, ECE and adaptive ECE with per-bin counts.

Scores must be probabilities in [0, 1]. Scores whose ``score_semantics`` says they are
uncalibrated (e.g. raw cosine) are refused with status "unavailable" (CLAUDE.md rule 5).
Both classes must meet the minimum pair/author counts; calibration on one class is not
informative.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from textstyle_core.schemas.provenance import MetricRecord

from textstyle_eval.metrics._pairs import (
    DEFAULT_MIN_COUNTS,
    MinCounts,
    PairSet,
    class_count_problems,
    make_record,
)


def _check_probs(pairs: PairSet) -> None:
    if pairs.scores.size and (pairs.scores.min() < 0.0 or pairs.scores.max() > 1.0):
        raise ValueError("calibration metrics need probabilities in [0, 1]")


def _unavailable(pairs: PairSet, metric_id: str, title: str, defined_at: str) -> MetricRecord:
    return MetricRecord(
        metric_id=metric_id,
        human_title=title,
        direction="lower_is_better",
        value=None,
        result_status="unavailable",
        statistical_unit="pair",
        slice=pairs.slice,
        score_semantics=pairs.score_semantics,
        n_authors=pairs.n_authors,
        n_pairs=pairs.n_pairs,
        defined_at=f"textstyle_eval.metrics.calibration.{defined_at}",
        warnings=["unavailable: scores are uncalibrated similarities, not probabilities"],
    )


def _is_uncalibrated(pairs: PairSet) -> bool:
    return "uncalibrated" in pairs.score_semantics.lower()


def brier(pairs: PairSet, *, min_counts: MinCounts = DEFAULT_MIN_COUNTS) -> MetricRecord:
    if _is_uncalibrated(pairs):
        return _unavailable(pairs, "brier", "Brier score", "brier")
    _check_probs(pairs)
    problems = class_count_problems(pairs, min_counts)
    value = None
    if not problems:
        value = float(np.mean((pairs.scores - pairs.labels) ** 2))
    return make_record(
        pairs,
        metric_id="brier",
        human_title="Brier score",
        direction="lower_is_better",
        defined_at="calibration.brier",
        value=value,
        problems=problems,
    )


def log_loss(
    pairs: PairSet, *, eps: float = 1e-15, min_counts: MinCounts = DEFAULT_MIN_COUNTS
) -> MetricRecord:
    """Mean negative log-likelihood; probabilities clipped to [eps, 1 - eps]."""
    if _is_uncalibrated(pairs):
        return _unavailable(pairs, "log_loss", "Log loss", "log_loss")
    _check_probs(pairs)
    problems = class_count_problems(pairs, min_counts)
    value = None
    if not problems:
        p = np.clip(pairs.scores, eps, 1.0 - eps)
        value = float(-np.mean(np.where(pairs.labels, np.log(p), np.log1p(-p))))
    return make_record(
        pairs,
        metric_id="log_loss",
        human_title="Log loss",
        direction="lower_is_better",
        defined_at="calibration.log_loss",
        value=value,
        problems=problems,
        warnings=[f"probabilities clipped to [{eps:g}, 1-{eps:g}]"],
    )


@dataclass(frozen=True)
class CalibrationBin:
    lower: float
    upper: float
    n_pairs: int
    n_authors: int
    mean_predicted: float | None  # None for empty bins
    fraction_positive: float | None
    low_n: bool


@dataclass(frozen=True)
class CalibrationResult:
    record: MetricRecord
    bins: tuple[CalibrationBin, ...]  # reliability-diagram data, from the same pairs


def _bins_and_ece(
    pairs: PairSet, bin_index: NDArray[np.intp], edges: NDArray[np.float64], mc: MinCounts
) -> tuple[float, tuple[CalibrationBin, ...]]:
    n = pairs.n_pairs
    ece = 0.0
    bins = []
    for b in range(edges.size - 1):
        mask = bin_index == b
        nb = int(mask.sum())
        conf: float | None = None
        acc: float | None = None
        if nb:
            conf = float(pairs.scores[mask].mean())
            acc = float(pairs.labels[mask].mean())
            ece += nb / n * abs(acc - conf)
        bins.append(
            CalibrationBin(
                lower=float(edges[b]),
                upper=float(edges[b + 1]),
                n_pairs=nb,
                n_authors=pairs.authors_in(mask),
                mean_predicted=conf,
                fraction_positive=acc,
                low_n=nb < mc.min_bin_pairs,
            )
        )
    return ece, tuple(bins)


def _ece_common(pairs: PairSet, n_bins: int, adaptive: bool, mc: MinCounts) -> CalibrationResult:
    metric_id = "adaptive_ece" if adaptive else "ece"
    title = (
        f"Adaptive ECE ({n_bins} equal-mass bins)"
        if adaptive
        else f"ECE ({n_bins} equal-width bins)"
    )
    if _is_uncalibrated(pairs):
        return CalibrationResult(_unavailable(pairs, metric_id, title, metric_id), ())
    _check_probs(pairs)
    if n_bins < 1:
        raise ValueError("n_bins must be >= 1")
    problems = class_count_problems(pairs, mc)
    if problems:
        rec = make_record(
            pairs,
            metric_id=metric_id,
            human_title=title,
            direction="lower_is_better",
            defined_at=f"calibration.{metric_id}",
            problems=problems,
        )
        return CalibrationResult(rec, ())
    if adaptive:
        # Equal-mass: sort by score and split into n_bins chunks whose sizes differ by <= 1.
        order = np.argsort(pairs.scores, kind="mergesort")
        bin_index = np.empty(pairs.n_pairs, dtype=np.intp)
        chunks = np.array_split(order, n_bins)
        for b, chunk in enumerate(chunks):
            bin_index[chunk] = b
        s_sorted = pairs.scores[order]
        sizes = np.cumsum([c.size for c in chunks])
        edges = np.r_[0.0, [s_sorted[min(k, s_sorted.size - 1)] for k in sizes[:-1]], 1.0]
    else:
        edges = np.linspace(0.0, 1.0, n_bins + 1)
        # Same rule as sklearn.calibration.calibration_curve (>=1.5): bins are (lo, hi],
        # an edge value goes to the LOWER bin, and 0.0 is in the first bin.
        bin_index = np.searchsorted(edges[1:-1], pairs.scores, side="left")
    ece, bins = _bins_and_ece(pairs, bin_index, edges, mc)
    n_low = sum(1 for b in bins if b.low_n and b.n_pairs > 0)
    warnings = []
    if n_low:
        warnings.append(
            f"{n_low} non-empty bins have < {mc.min_bin_pairs} pairs (weak visual evidence)"
        )
    rec = make_record(
        pairs,
        metric_id=metric_id,
        human_title=title,
        direction="lower_is_better",
        defined_at=f"calibration.{metric_id}",
        value=ece,
        warnings=warnings,
    )
    return CalibrationResult(rec, bins)


def ece(
    pairs: PairSet, n_bins: int = 10, *, min_counts: MinCounts = DEFAULT_MIN_COUNTS
) -> CalibrationResult:
    """Expected calibration error with equal-width bins: sum_b (n_b/N) |acc_b - conf_b|."""
    return _ece_common(pairs, n_bins, adaptive=False, mc=min_counts)


def adaptive_ece(
    pairs: PairSet, n_bins: int = 10, *, min_counts: MinCounts = DEFAULT_MIN_COUNTS
) -> CalibrationResult:
    """ECE with equal-mass bins (bins hold N/n_bins pairs, +-1).

    Tied scores at a chunk boundary may land in adjacent bins; bin edges are the
    boundary scores, so adjacent bins can share an edge value.
    """
    return _ece_common(pairs, n_bins, adaptive=True, mc=min_counts)
