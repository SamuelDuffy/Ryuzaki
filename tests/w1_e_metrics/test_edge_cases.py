"""W1-E: zero / too-small denominators give status "insufficient" with value None."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
import pytest
from textstyle_core.schemas.provenance import MetricRecord
from textstyle_eval.metrics import (
    MinCounts,
    PairSet,
    adaptive_ece,
    base_rate,
    brier,
    confusion_at_threshold,
    ece,
    eer,
    log_loss,
    pr_auc,
    roc_auc,
    roc_curve,
    select_threshold_at_fpr,
    selective_metrics,
    tpr_at_fpr,
)

LOOSE = MinCounts(1, 1, 1, 1, 1, 1, 1, 1, 1)


def make(
    n_pos: int,
    n_neg: int,
    *,
    n_authors: int = 50,
    seed: int = 0,
    probs: bool = True,
    abstain: list[bool] | None = None,
) -> PairSet:
    rng = np.random.default_rng(seed)
    pa = [f"u{i % n_authors}" for i in range(n_pos)]
    na = [f"u{i % n_authors}" for i in range(n_neg)]
    nb = [f"u{(i + 1) % n_authors}" for i in range(n_neg)]
    scores = np.r_[rng.uniform(0.3, 1.0, n_pos), rng.uniform(0.0, 0.7, n_neg)]
    return PairSet.from_arrays(
        scores,
        [1] * n_pos + [0] * n_neg,
        pa + na,
        pa + nb,
        score_semantics="calibrated probability (fixture)" if probs else "uncalibrated similarity",
        abstain=abstain,
    )


def assert_insufficient(rec: MetricRecord) -> None:
    assert rec.result_status == "insufficient"
    assert rec.value is None
    assert any(w.startswith("insufficient") for w in rec.warnings)


BOTH_CLASS_METRICS: list[Callable[..., MetricRecord]] = [
    roc_auc,
    pr_auc,
    eer,
    brier,
    log_loss,
    lambda p, **kw: tpr_at_fpr(p, 0.05, **kw),
    lambda p, **kw: ece(p, **kw).record,
    lambda p, **kw: adaptive_ece(p, **kw).record,
]


@pytest.mark.parametrize("fn", BOTH_CLASS_METRICS)
@pytest.mark.parametrize(("n_pos", "n_neg"), [(0, 50), (50, 0), (0, 0)])
def test_missing_class_is_insufficient(
    fn: Callable[..., MetricRecord], n_pos: int, n_neg: int
) -> None:
    p = make(n_pos, n_neg)
    rec = fn(p, min_counts=LOOSE)
    assert_insufficient(rec)
    assert rec.n_pairs == n_pos + n_neg


@pytest.mark.parametrize("fn", BOTH_CLASS_METRICS)
def test_below_min_pairs_is_insufficient(fn: Callable[..., MetricRecord]) -> None:
    p = make(9, 100)
    assert_insufficient(fn(p))  # default min_positive_pairs=10
    assert fn(p, min_counts=MinCounts(min_positive_pairs=9)).result_status == "ok"


def test_too_few_negative_authors_is_insufficient() -> None:
    p = make(50, 50, n_authors=50)
    # All 50 negatives use authors u0..u49 -> plenty; now restrict to 2 authors.
    few = make(50, 50, n_authors=2)
    assert roc_auc(p).result_status == "ok"
    rec = roc_auc(few, min_counts=MinCounts(min_negative_authors=3, min_positive_authors=1))
    assert_insufficient(rec)
    assert rec.n_authors == 2


def test_tpr_at_1pct_needs_100_negatives() -> None:
    p = make(50, 99)
    assert_insufficient(tpr_at_fpr(p, 0.01))
    assert tpr_at_fpr(p, 0.05).result_status == "ok"
    assert tpr_at_fpr(make(50, 100), 0.01).result_status == "ok"
    assert select_threshold_at_fpr(p, 0.01) is None


def test_confusion_zero_denominators() -> None:
    p = make(0, 30)
    res = confusion_at_threshold(p, 2.0, threshold_source="validation", min_counts=LOOSE)
    assert_insufficient(res.tpr)
    assert_insufficient(res.fnr)
    assert_insufficient(res.precision)  # threshold above all scores -> no predicted positives
    assert res.fpr.result_status == "ok" and res.fpr.value == 0.0
    assert res.fpr.denominator == 30 and res.fpr.numerator == 0


def test_confusion_requires_threshold_source() -> None:
    with pytest.raises(ValueError):
        confusion_at_threshold(make(20, 20), 0.5, threshold_source="")


def test_selective_all_abstained() -> None:
    p = make(10, 10, abstain=[True] * 20)
    res = selective_metrics(p, 0.5, threshold_source="validation")
    assert res.coverage.value == 0.0 and res.coverage.result_status == "ok"
    assert res.abstention.value == 1.0
    assert_insufficient(res.selective_risk)


def test_selective_values() -> None:
    p = make(20, 20, abstain=[i % 4 == 0 for i in range(40)])
    res = selective_metrics(p, 0.5, threshold_source="validation")
    cls = ~p.abstain  # type: ignore[operator]
    errors = ((p.scores >= 0.5) != p.labels)[cls].sum()
    assert res.coverage.value == pytest.approx(30 / 40)
    assert res.abstention.value == pytest.approx(10 / 40)
    assert res.selective_risk.value == pytest.approx(errors / 30)
    assert res.selective_risk.denominator == 30


def test_selective_empty() -> None:
    res = selective_metrics(make(0, 0), 0.5, threshold_source="validation", min_counts=LOOSE)
    for rec in res.records():
        assert_insufficient(rec)


def test_base_rate_and_empty_curve() -> None:
    assert_insufficient(base_rate(make(0, 0), min_counts=LOOSE))
    rec = base_rate(make(10, 30))
    assert rec.value == pytest.approx(0.25) and rec.numerator == 10 and rec.denominator == 40
    c = roc_curve(make(10, 0))
    assert c.status == "insufficient" and c.x.size == 0


@pytest.mark.parametrize("fn", [brier, log_loss])
def test_uncalibrated_scores_refused(fn: Callable[..., MetricRecord]) -> None:
    rec = fn(make(30, 30, probs=False))
    assert rec.result_status == "unavailable" and rec.value is None
    assert ece(make(30, 30, probs=False)).record.result_status == "unavailable"


def test_calibration_rejects_out_of_range() -> None:
    p = PairSet.from_arrays([1.5, 0.2], [1, 0], ["a", "a"], ["a", "b"], score_semantics="prob")
    with pytest.raises(ValueError):
        brier(p, min_counts=LOOSE)


def test_low_n_bins_flagged() -> None:
    res = ece(make(15, 15), 10)
    assert res.record.result_status == "ok"
    assert any(b.low_n for b in res.bins)
    assert any("non-empty bins" in w for w in res.record.warnings)


def test_pairset_validation() -> None:
    with pytest.raises(ValueError, match="author"):
        PairSet.from_arrays([0.1], [1], ["a"], ["b"], score_semantics="s")
    with pytest.raises(ValueError, match="author"):
        PairSet.from_arrays([0.1], [0], ["a"], ["a"], score_semantics="s")
    with pytest.raises(ValueError, match="finite"):
        PairSet.from_arrays([np.nan], [0], ["a"], ["b"], score_semantics="s")
    with pytest.raises(ValueError, match="labels"):
        PairSet.from_arrays([0.1], [2], ["a"], ["b"], score_semantics="s")
    with pytest.raises(ValueError):
        MinCounts(min_negative_pairs=0)


def test_every_record_counts_authors_and_pairs() -> None:
    p = make(40, 60, n_authors=25)
    recs = [
        roc_auc(p),
        pr_auc(p),
        eer(p),
        brier(p),
        log_loss(p),
        tpr_at_fpr(p, 0.05),
        ece(p).record,
        base_rate(p),
        *confusion_at_threshold(p, 0.5, threshold_source="validation").records(),
    ]
    for r in recs:
        assert r.n_authors == 25 and r.n_pairs == 100
        assert r.result_status == "ok"
        assert r.value is not None and np.isfinite(r.value)
