"""W1-E: metric values agree with scikit-learn on random data (including ties)."""

from __future__ import annotations

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from sklearn import metrics as skm  # type: ignore[import-untyped]
from sklearn.calibration import calibration_curve  # type: ignore[import-untyped]
from textstyle_eval.metrics import (
    MinCounts,
    PairSet,
    adaptive_ece,
    brier,
    confusion_at_threshold,
    ece,
    eer,
    log_loss,
    pr_auc,
    pr_curve,
    roc_auc,
    roc_curve,
    select_threshold_at_fpr,
    tpr_at_fpr,
)


def random_pairs(
    seed: int,
    n_pairs: int = 400,
    n_authors: int = 60,
    pos_rate: float = 0.3,
    *,
    probs: bool = False,
    round_to: int | None = None,
) -> PairSet:
    rng = np.random.default_rng(seed)
    labels = rng.random(n_pairs) < pos_rate
    a = rng.integers(0, n_authors, n_pairs)
    b = (a + rng.integers(1, n_authors, n_pairs)) % n_authors
    b = np.where(labels, a, b)
    scores = rng.normal(labels * 1.0, 1.0)
    if probs:
        scores = 1.0 / (1.0 + np.exp(-scores))
    if round_to is not None:
        scores = np.round(scores, round_to)
    return PairSet.from_arrays(
        scores,
        labels,
        [f"u{i}" for i in a],
        [f"u{i}" for i in b],
        score_semantics="calibrated probability (test fixture)" if probs else "test score",
    )


SEEDS = [0, 1, 2, 3, 4]


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("round_to", [None, 1])
def test_roc_curve_and_auc_match(seed: int, round_to: int | None) -> None:
    p = random_pairs(seed, round_to=round_to)
    fpr, tpr, thr = skm.roc_curve(p.labels, p.scores, drop_intermediate=False)
    c = roc_curve(p)
    np.testing.assert_allclose(c.x, fpr)
    np.testing.assert_allclose(c.y, tpr)
    np.testing.assert_allclose(c.thresholds[1:], thr[1:])
    rec = roc_auc(p)
    assert rec.result_status == "ok"
    assert rec.value == pytest.approx(skm.roc_auc_score(p.labels, p.scores), abs=1e-12)
    assert rec.n_pairs == p.n_pairs and rec.n_authors == p.n_authors


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("round_to", [None, 1])
def test_pr_auc_matches_average_precision(seed: int, round_to: int | None) -> None:
    p = random_pairs(seed, round_to=round_to)
    rec = pr_auc(p)
    assert rec.value == pytest.approx(skm.average_precision_score(p.labels, p.scores), abs=1e-12)
    prec, rec_, _ = skm.precision_recall_curve(p.labels, p.scores, drop_intermediate=False)
    c = pr_curve(p)
    # sklearn returns recall descending with an appended (recall=0, precision=1) point.
    np.testing.assert_allclose(c.x, rec_[:-1][::-1])
    np.testing.assert_allclose(c.y, prec[:-1][::-1])


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("max_fpr", [0.01, 0.05, 0.2])
def test_tpr_at_fpr_step_rule(seed: int, max_fpr: float) -> None:
    p = random_pairs(seed, n_pairs=2000, n_authors=200, round_to=2)
    fpr, tpr, _ = skm.roc_curve(p.labels, p.scores, drop_intermediate=False)
    expected = tpr[fpr <= max_fpr + 1e-12].max()
    rec = tpr_at_fpr(p, max_fpr)
    assert rec.result_status == "ok"
    assert rec.value == pytest.approx(expected)
    assert rec.denominator == p.n_pos
    assert rec.threshold_source is not None and "oracle" in rec.threshold_source


@pytest.mark.parametrize("seed", SEEDS)
def test_validation_threshold_transfers_to_confusion(seed: int) -> None:
    val = random_pairs(seed, n_pairs=1000, n_authors=100)
    test = random_pairs(seed + 100, n_pairs=1000, n_authors=100)
    sel = select_threshold_at_fpr(val, 0.05)
    assert sel is not None
    assert sel.achieved_fpr <= 0.05
    # On validation itself, the selected threshold reproduces tpr_at_fpr exactly.
    on_val = confusion_at_threshold(val, sel.threshold, threshold_source="validation")
    assert on_val.tpr.value == pytest.approx(tpr_at_fpr(val, 0.05).value)
    res = confusion_at_threshold(test, sel.threshold, threshold_source="validation fpr<=0.05")
    tn, fp, fn, tp = skm.confusion_matrix(test.labels, test.scores >= sel.threshold).ravel()
    assert (res.tp, res.fp, res.tn, res.fn) == (tp, fp, tn, fn)
    assert res.tpr.value == pytest.approx(tp / (tp + fn))
    assert res.fpr.value == pytest.approx(fp / (fp + tn))
    assert res.precision.value == pytest.approx(
        skm.precision_score(test.labels, test.scores >= sel.threshold)
    )


@pytest.mark.parametrize("seed", SEEDS)
def test_eer_matches_dense_interpolation(seed: int) -> None:
    p = random_pairs(seed, n_pairs=3000, n_authors=300)
    fpr, tpr, _ = skm.roc_curve(p.labels, p.scores, drop_intermediate=False)
    fnr = 1 - tpr
    i = np.flatnonzero(fpr - fnr >= 0)[0]
    # Brute force: the crossing lies between points i-1 and i; check EER lies in range.
    rec = eer(p)
    assert rec.value is not None
    assert min(fpr[i - 1], fnr[i]) - 1e-12 <= rec.value <= max(fpr[i], fnr[i - 1]) + 1e-12
    # And it is close to where |FPR - FNR| is smallest.
    j = np.argmin(np.abs(fpr - fnr))
    assert rec.value == pytest.approx((fpr[j] + fnr[j]) / 2, abs=2e-3)


@pytest.mark.parametrize("seed", SEEDS)
def test_brier_and_log_loss_match(seed: int) -> None:
    p = random_pairs(seed, probs=True)
    assert brier(p).value == pytest.approx(skm.brier_score_loss(p.labels, p.scores))
    assert log_loss(p).value == pytest.approx(skm.log_loss(p.labels, p.scores))


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("n_bins", [5, 10, 15])
def test_ece_matches_calibration_curve(seed: int, n_bins: int) -> None:
    p = random_pairs(seed, n_pairs=1000, probs=True, round_to=2)
    prob_true, prob_pred = calibration_curve(p.labels, p.scores, n_bins=n_bins)
    edges = np.linspace(0, 1, n_bins + 1)
    idx = np.searchsorted(edges[1:-1], p.scores)
    counts = np.bincount(idx, minlength=n_bins)
    counts = counts[counts > 0]
    expected = float(np.sum(counts / counts.sum() * np.abs(prob_true - prob_pred)))
    res = ece(p, n_bins)
    assert res.record.value == pytest.approx(expected)
    nonempty = [b for b in res.bins if b.n_pairs]
    np.testing.assert_allclose(np.array([b.fraction_positive for b in nonempty], float), prob_true)
    np.testing.assert_allclose(np.array([b.mean_predicted for b in nonempty], float), prob_pred)
    assert sum(b.n_pairs for b in res.bins) == p.n_pairs


@pytest.mark.parametrize("seed", SEEDS)
def test_adaptive_ece_equal_mass_bins(seed: int) -> None:
    p = random_pairs(seed, n_pairs=1003, probs=True)
    res = adaptive_ece(p, 10)
    sizes = [b.n_pairs for b in res.bins]
    assert sum(sizes) == p.n_pairs and max(sizes) - min(sizes) <= 1
    expected = sum(
        b.n_pairs / p.n_pairs * abs(b.fraction_positive - b.mean_predicted)  # type: ignore[operator]
        for b in res.bins
    )
    assert res.record.value == pytest.approx(expected)
    assert all(b.n_authors > 0 for b in res.bins)


@settings(max_examples=60, deadline=None)
@given(
    st.lists(st.tuples(st.integers(0, 5), st.booleans()), min_size=2, max_size=60).filter(
        lambda xs: len({lab for _, lab in xs}) == 2
    )
)
def test_auc_property_matches_sklearn(xs: list[tuple[int, bool]]) -> None:
    scores = [float(s) for s, _ in xs]
    labels = [lab for _, lab in xs]
    a = [f"u{i}" for i in range(len(xs))]
    b = [a[i] if lab else f"v{i}" for i, lab in enumerate(labels)]

    mc = MinCounts(1, 1, 1, 1)
    p = PairSet.from_arrays(scores, labels, a, b, score_semantics="test score")
    assert roc_auc(p, min_counts=mc).value == pytest.approx(skm.roc_auc_score(labels, scores))
    assert pr_auc(p, min_counts=mc).value == pytest.approx(
        skm.average_precision_score(labels, scores)
    )
