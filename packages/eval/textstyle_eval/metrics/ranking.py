"""Threshold-free ranking metrics: ROC/PR curves, ROC-AUC, PR-AUC, base rate, TPR@FPR, EER.

Conventions (match scikit-learn):
- A pair is predicted positive when ``score >= threshold``.
- Curves have one operating point per distinct score, plus the "predict nothing" point
  (threshold = +inf, TPR = FPR = 0) at the start of the ROC curve.
- PR-AUC is average precision (step-wise sum, no interpolation), and is always to be
  shown next to the base rate (positive prevalence) of the same pairs.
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
    fmt_rate,
    make_record,
)

ORACLE_THRESHOLD_SOURCE = (
    "oracle: operating point read off this pair set's own ROC curve (not a deployable "
    "threshold; use select_threshold_at_fpr on validation + confusion_at_threshold on test)"
)


@dataclass(frozen=True)
class Curve:
    """Points of a ROC or PR curve, with the population they were computed on.

    For ROC: x = FPR, y = TPR. For PR: x = recall, y = precision.
    ``status`` is "insufficient" (and arrays empty) when a class is missing.
    """

    kind: str
    x: NDArray[np.float64]
    y: NDArray[np.float64]
    thresholds: NDArray[np.float64]
    n_authors: int
    n_pairs: int
    status: str
    warnings: tuple[str, ...] = ()


def _cumulative_counts(
    pairs: PairSet,
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    """TP and FP counts at each distinct threshold, thresholds descending."""
    order = np.argsort(-pairs.scores, kind="mergesort")
    s = pairs.scores[order]
    y = pairs.labels[order].astype(np.float64)
    # Last index of each run of equal scores.
    last = np.r_[np.flatnonzero(np.diff(s) != 0), s.size - 1]
    tp = np.cumsum(y)[last]
    fp = (last + 1) - tp
    return tp, fp, s[last]


def _empty_curve(kind: str, pairs: PairSet, problems: list[str]) -> Curve:
    empty = np.empty(0, dtype=np.float64)
    return Curve(
        kind, empty, empty, empty, pairs.n_authors, pairs.n_pairs, "insufficient", tuple(problems)
    )


def roc_curve(pairs: PairSet) -> Curve:
    """Full ROC curve (equivalent to sklearn ``roc_curve(..., drop_intermediate=False)``)."""
    if pairs.n_pos == 0 or pairs.n_neg == 0:
        return _empty_curve("roc", pairs, ["need at least one positive and one negative pair"])
    tp, fp, thr = _cumulative_counts(pairs)
    tpr = np.r_[0.0, tp / pairs.n_pos]
    fpr = np.r_[0.0, fp / pairs.n_neg]
    return Curve("roc", fpr, tpr, np.r_[np.inf, thr], pairs.n_authors, pairs.n_pairs, "ok")


def pr_curve(pairs: PairSet) -> Curve:
    """Precision/recall at each distinct threshold, recall ascending (no artificial end point)."""
    if pairs.n_pos == 0:
        return _empty_curve("pr", pairs, ["need at least one positive pair"])
    tp, fp, thr = _cumulative_counts(pairs)
    return Curve("pr", tp / pairs.n_pos, tp / (tp + fp), thr, pairs.n_authors, pairs.n_pairs, "ok")


def roc_auc(pairs: PairSet, *, min_counts: MinCounts = DEFAULT_MIN_COUNTS) -> MetricRecord:
    """ROC-AUC = P(score_pos > score_neg) + 0.5 P(tie) (Mann-Whitney form)."""
    problems = class_count_problems(pairs, min_counts)
    value = None
    if not problems:
        # Trapezoid area under the full ROC curve; a tie block is a diagonal segment,
        # which is exactly the 0.5 * P(tie) term.
        c = roc_curve(pairs)
        value = float(np.sum(np.diff(c.x) * (c.y[1:] + c.y[:-1]) / 2.0))
    return make_record(
        pairs,
        metric_id="roc_auc",
        human_title="ROC-AUC",
        direction="higher_is_better",
        defined_at="ranking.roc_auc",
        value=value,
        problems=problems,
    )


def pr_auc(pairs: PairSet, *, min_counts: MinCounts = DEFAULT_MIN_COUNTS) -> MetricRecord:
    """Average precision. Always report together with ``base_rate`` of the same pairs."""
    problems = class_count_problems(pairs, min_counts)
    value = None
    if not problems:
        tp, fp, _ = _cumulative_counts(pairs)
        recall = tp / pairs.n_pos
        precision = tp / (tp + fp)
        value = float(np.sum(np.diff(np.r_[0.0, recall]) * precision))
    return make_record(
        pairs,
        metric_id="pr_auc",
        human_title="PR-AUC (average precision)",
        direction="higher_is_better",
        defined_at="ranking.pr_auc",
        value=value,
        problems=problems,
        warnings=["PR-AUC depends on positive prevalence; show it with base_rate"],
    )


def base_rate(pairs: PairSet, *, min_counts: MinCounts = DEFAULT_MIN_COUNTS) -> MetricRecord:
    """Positive (same-author) prevalence among the pairs: the no-skill PR-AUC level."""
    problems = []
    if pairs.n_pairs < min_counts.min_eligible_pairs:
        problems.append(
            f"pairs {pairs.n_pairs} < min_eligible_pairs {min_counts.min_eligible_pairs}"
        )
    return make_record(
        pairs,
        metric_id="base_rate",
        human_title="Positive pair base rate",
        direction="higher_is_better",  # descriptive; direction is not meaningful here
        defined_at="ranking.base_rate",
        value=pairs.n_pos / pairs.n_pairs if pairs.n_pairs else None,
        problems=problems,
        numerator=pairs.n_pos,
        denominator=pairs.n_pairs,
        warnings=["descriptive statistic; direction not meaningful"],
    )


def _fpr_budget_problems(pairs: PairSet, max_fpr: float, mc: MinCounts) -> list[str]:
    problems = class_count_problems(pairs, mc)
    allowed = int(np.floor(max_fpr * pairs.n_neg + 1e-9))
    if allowed < mc.min_allowed_false_positives:
        problems.append(
            f"FPR budget allows {allowed} false positives out of {pairs.n_neg} negatives "
            f"< min_allowed_false_positives {mc.min_allowed_false_positives}"
        )
    return problems


def _best_point_at_fpr(pairs: PairSet, max_fpr: float) -> tuple[float, float, float]:
    """(tp, fp, threshold) of the max-TPR ROC point with FP <= floor(max_fpr * n_neg)."""
    tp, fp, thr = _cumulative_counts(pairs)
    tp, fp, thr = np.r_[0.0, tp], np.r_[0.0, fp], np.r_[np.inf, thr]
    allowed = np.floor(max_fpr * pairs.n_neg + 1e-9)
    ok = np.flatnonzero(fp <= allowed)
    # tp is non-decreasing along the curve, so the last admissible point has max TPR.
    i = ok[-1]
    return float(tp[i]), float(fp[i]), float(thr[i])


def tpr_at_fpr(
    pairs: PairSet, max_fpr: float = 0.05, *, min_counts: MinCounts = DEFAULT_MIN_COUNTS
) -> MetricRecord:
    """TPR at FPR <= ``max_fpr`` on this pair set's own ROC curve (oracle threshold).

    Interpolation rule: NONE. The value is the highest TPR among actual operating points
    (distinct-score thresholds) whose empirical FPR = FP / n_neg is <= max_fpr. Linear
    interpolation between ROC points would describe a randomized classifier that cannot
    be deployed, so it is not used. This is the conservative step rule.
    """
    if not 0.0 < max_fpr < 1.0:
        raise ValueError("max_fpr must be in (0, 1)")
    problems = _fpr_budget_problems(pairs, max_fpr, min_counts)
    value = num = None
    warnings = []
    if not problems:
        tp, fp, _ = _best_point_at_fpr(pairs, max_fpr)
        num, value = tp, tp / pairs.n_pos
        warnings.append(f"achieved_fpr={fp / pairs.n_neg:.6g} (fp={fp:g}, n_neg={pairs.n_neg})")
    return make_record(
        pairs,
        metric_id=f"tpr_at_fpr_{fmt_rate(max_fpr)}",
        human_title=f"TPR at FPR <= {max_fpr:g}",
        direction="higher_is_better",
        defined_at="ranking.tpr_at_fpr",
        value=value,
        problems=problems,
        numerator=num,
        denominator=pairs.n_pos,
        threshold_source=ORACLE_THRESHOLD_SOURCE,
        warnings=warnings,
    )


@dataclass(frozen=True)
class ThresholdSelection:
    """A threshold chosen on one pair set (validation) for reuse on another (test)."""

    threshold: float  # predict positive iff score >= threshold; +inf = predict nothing
    max_fpr: float
    achieved_fpr: float
    achieved_tpr: float
    n_authors: int
    n_pairs: int
    selection_slice: str


def select_threshold_at_fpr(
    validation: PairSet, max_fpr: float = 0.05, *, min_counts: MinCounts = DEFAULT_MIN_COUNTS
) -> ThresholdSelection | None:
    """Most permissive threshold with validation FPR <= max_fpr (same step rule as tpr_at_fpr).

    Returns None when the validation set fails the minimum-count rules. Pass ONLY
    validation pairs here (CLAUDE.md rule 2).
    """
    if _fpr_budget_problems(validation, max_fpr, min_counts):
        return None
    tp, fp, thr = _best_point_at_fpr(validation, max_fpr)
    return ThresholdSelection(
        threshold=thr,
        max_fpr=max_fpr,
        achieved_fpr=fp / validation.n_neg,
        achieved_tpr=tp / validation.n_pos,
        n_authors=validation.n_authors,
        n_pairs=validation.n_pairs,
        selection_slice=validation.slice,
    )


def eer(pairs: PairSet, *, min_counts: MinCounts = DEFAULT_MIN_COUNTS) -> MetricRecord:
    """Equal error rate: where FPR = FNR on the ROC curve.

    Rule: find the first ROC point k with FPR_k - FNR_k >= 0 and linearly interpolate
    between points k-1 and k (the only metric here that interpolates, as is standard
    for EER; it is supplemental, not an operating point).
    """
    problems = class_count_problems(pairs, min_counts)
    value = None
    if not problems:
        c = roc_curve(pairs)
        d = c.x - (1.0 - c.y)  # FPR - FNR: starts at -1, ends at +1, non-decreasing
        k = int(np.argmax(d >= 0))
        if d[k] == 0:
            value = float(c.x[k])
        else:
            t = -d[k - 1] / (d[k] - d[k - 1])
            value = float(c.x[k - 1] + t * (c.x[k] - c.x[k - 1]))
    return make_record(
        pairs,
        metric_id="eer",
        human_title="Equal error rate",
        direction="lower_is_better",
        defined_at="ranking.eer",
        value=value,
        problems=problems,
        threshold_source=ORACLE_THRESHOLD_SOURCE,
    )
