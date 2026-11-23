"""W1-E: author-grouped bootstrap widens the CI on clustered data; paired bootstrap."""

from __future__ import annotations

import numpy as np
import pytest
from textstyle_eval.metrics import (
    MinCounts,
    PairSet,
    author_grouped_bootstrap,
    iid_pair_bootstrap,
    paired_bootstrap,
    roc_auc,
    tpr_at_fpr,
)


def clustered_pairs(
    seed: int, n_authors: int = 40, pairs_per_author: int = 30, author_sd: float = 1.0
) -> PairSet:
    """Few authors, each reused in many pairs, with strong per-author score effects.

    Each author has a "self-consistency" effect (shifts their positive pairs) and a
    "genericness" effect (shifts negative pairs they take part in). Every pair touching
    an author moves together, which i.i.d. pair resampling cannot see.
    """
    rng = np.random.default_rng(seed)
    eff_pos = rng.normal(0.0, author_sd, n_authors)
    eff_neg = rng.normal(0.0, author_sd, n_authors)
    a_idx, b_idx, labels = [], [], []
    for a in range(n_authors):
        for k in range(pairs_per_author):
            if k % 3 == 0:
                a_idx.append(a)
                b_idx.append(a)
                labels.append(1)
            else:
                b = (a + 1 + rng.integers(0, n_authors - 1)) % n_authors
                a_idx.append(a)
                b_idx.append(int(b))
                labels.append(0)
    ia, ib, y = np.array(a_idx), np.array(b_idx), np.array(labels)
    noise = rng.normal(0.0, 1.0, y.size)
    scores = 1.0 * y + np.where(y == 1, eff_pos[ia], (eff_neg[ia] + eff_neg[ib]) / 2) + noise
    pairs = PairSet.from_arrays(
        scores,
        y,
        [f"u{i}" for i in ia],
        [f"u{i}" for i in ib],
        score_semantics="uncalibrated similarity",
    )
    return pairs


def width(lo: float | None, hi: float | None) -> float:
    assert lo is not None and hi is not None
    return hi - lo


def test_grouping_by_author_widens_ci_on_clustered_fixture() -> None:
    pairs = clustered_pairs(seed=7)
    grouped = author_grouped_bootstrap(pairs, roc_auc, n_resamples=500, seed=1)
    iid = iid_pair_bootstrap(pairs, roc_auc, n_resamples=500, seed=1)
    assert grouped.value == iid.value == roc_auc(pairs).value
    w_grouped = width(grouped.ci_lower, grouped.ci_upper)
    w_iid = width(iid.ci_lower, iid.ci_upper)
    assert w_grouped > 2.0 * w_iid, (w_grouped, w_iid)
    assert grouped.estimation_method is not None
    assert "author-grouped" in grouped.estimation_method
    assert any("not for reporting" in w for w in iid.warnings)
    assert grouped.n_authors == 40 and grouped.n_pairs == 1200


def test_grouped_ci_tracks_true_sampling_spread() -> None:
    """Ground truth: redraw whole datasets (new authors) and measure the real spread."""
    true_values = [roc_auc(clustered_pairs(seed=1000 + i)).value for i in range(100)]
    true_width = 3.92 * float(np.std(np.array(true_values, dtype=float)))
    pairs = clustered_pairs(seed=7)
    g = author_grouped_bootstrap(pairs, roc_auc, n_resamples=400, seed=1)
    i = iid_pair_bootstrap(pairs, roc_auc, n_resamples=400, seed=1)
    assert 0.7 * true_width < width(g.ci_lower, g.ci_upper) < 1.4 * true_width
    assert width(i.ci_lower, i.ci_upper) < 0.5 * true_width  # i.i.d. is overconfident


def test_without_clustering_grouped_is_only_mildly_conservative() -> None:
    pairs = clustered_pairs(seed=7, author_sd=0.0)
    g = author_grouped_bootstrap(pairs, roc_auc, n_resamples=400, seed=1)
    i = iid_pair_bootstrap(pairs, roc_auc, n_resamples=400, seed=1)
    ratio = width(g.ci_lower, g.ci_upper) / width(i.ci_lower, i.ci_upper)
    assert 0.9 < ratio < 1.6, ratio


def test_bootstrap_deterministic_given_seed() -> None:
    pairs = clustered_pairs(seed=3)
    r1 = author_grouped_bootstrap(pairs, roc_auc, n_resamples=100, seed=42)
    r2 = author_grouped_bootstrap(pairs, roc_auc, n_resamples=100, seed=42)
    r3 = author_grouped_bootstrap(pairs, roc_auc, n_resamples=100, seed=43)
    assert r1 == r2
    assert r1.ci_lower != r3.ci_lower


def test_bootstrap_contains_point_and_primary_metric_works() -> None:
    pairs = clustered_pairs(seed=5)
    rec = author_grouped_bootstrap(pairs, lambda p: tpr_at_fpr(p, 0.05), n_resamples=200, seed=0)
    assert rec.result_status == "ok"
    assert rec.ci_lower is not None and rec.ci_upper is not None and rec.value is not None
    assert rec.ci_lower <= rec.value <= rec.ci_upper


def test_insufficient_point_gets_no_ci() -> None:
    pairs = clustered_pairs(seed=0, n_authors=5, pairs_per_author=3)
    rec = author_grouped_bootstrap(pairs, roc_auc, n_resamples=50, seed=0)
    assert rec.result_status == "insufficient" and rec.ci_lower is None


def test_too_few_authors_no_ci() -> None:
    pairs = clustered_pairs(seed=0, n_authors=8, pairs_per_author=12)
    rec = author_grouped_bootstrap(pairs, roc_auc, n_resamples=50, seed=0)
    assert rec.result_status == "ok" and rec.ci_lower is None
    assert any("min_authors" in w for w in rec.warnings)


def test_mostly_invalid_replicates_no_ci() -> None:
    pairs = clustered_pairs(seed=0, n_authors=12, pairs_per_author=6)
    # A strict min-count rule makes most replicates insufficient.

    mc = MinCounts(min_negative_pairs=pairs.n_neg)
    rec = author_grouped_bootstrap(
        pairs, lambda p: roc_auc(p, min_counts=mc), n_resamples=100, seed=0
    )
    assert rec.result_status == "ok" and rec.ci_lower is None
    assert any("replicates estimable" in w for w in rec.warnings)


def test_paired_identical_models_zero_difference() -> None:
    pairs = clustered_pairs(seed=2)
    rec = paired_bootstrap(pairs, pairs, roc_auc, n_resamples=100, seed=0)
    assert rec.value == 0.0 and rec.ci_lower == 0.0 and rec.ci_upper == 0.0
    assert any("inconclusive" in w for w in rec.warnings)
    assert rec.metric_id == "roc_auc__diff_a_minus_b"


def test_paired_detects_better_model_and_is_tighter_than_unpaired() -> None:
    pairs = clustered_pairs(seed=11)
    # Model B = A plus extra noise -> worse ranking on the very same pairs.
    rng = np.random.default_rng(0)
    worse = PairSet.from_arrays(
        pairs.scores + rng.normal(0, 1.5, pairs.n_pairs),
        pairs.labels,
        pairs.author_a,
        pairs.author_b,
        score_semantics="uncalibrated similarity",
    )
    rec = paired_bootstrap(pairs, worse, roc_auc, n_resamples=300, seed=0)
    assert rec.value is not None and rec.value > 0
    assert rec.ci_lower is not None and rec.ci_lower > 0
    assert not any("inconclusive" in w for w in rec.warnings)
    # Pairing removes shared author variance: the difference CI is narrower than A's own CI.
    a_alone = author_grouped_bootstrap(pairs, roc_auc, n_resamples=300, seed=0)
    assert width(rec.ci_lower, rec.ci_upper) < width(a_alone.ci_lower, a_alone.ci_upper)


def test_paired_rejects_misaligned_pairs() -> None:
    pairs = clustered_pairs(seed=2)
    order = np.arange(pairs.n_pairs)[::-1]
    with pytest.raises(ValueError):
        paired_bootstrap(pairs, pairs.take(order), roc_auc, seed=0)


def test_paired_insufficient_propagates() -> None:
    pairs = clustered_pairs(seed=0, n_authors=5, pairs_per_author=3)
    rec = paired_bootstrap(pairs, pairs, roc_auc, n_resamples=10, seed=0)
    assert rec.result_status == "insufficient" and rec.value is None
