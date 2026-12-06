"""W3-A core: calibration to LRs, Cllr, fusion, decision policy. Synthetic data with known truth."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
from textstyle_core.calibration import ScoreCalibrator, cllr, cllr_min
from textstyle_core.decision import (
    DecisionPolicy,
    _allowed_errors,
    choose_thresholds,
    choose_thresholds_by_slice,
)
from textstyle_core.fusion import LogisticFusion


def _gauss(n: int = 4000, seed: int = 0) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    y = np.r_[np.ones(n), np.zeros(n)].astype(int)
    s = np.r_[rng.normal(1, 1, n), rng.normal(-1, 1, n)]
    return s, y


def test_platt_recovers_true_lr() -> None:
    # Same ~ N(1,1), diff ~ N(-1,1): ln LR(s) = 2s exactly -> log10 LR = 2s / ln 10.
    s, y = _gauss()
    cal = ScoreCalibrator("platt", population="synthetic").fit(s, y)
    grid = np.array([-2.0, -1.0, 0.0, 1.0, 2.0])
    np.testing.assert_allclose(cal.log10_lr(grid), 2 * grid / math.log(10), atol=0.06)


def test_lr_removes_calibration_prior() -> None:
    # Same score distributions, 1:4 class ratio: the LR must not change (prior removed).
    s, y = _gauss()
    keep = np.r_[np.arange(1000), np.arange(4000, 8000)]
    cal = ScoreCalibrator("platt", population="imbalanced").fit(s[keep], y[keep])
    np.testing.assert_allclose(cal.log10_lr([0.0, 1.0]), [0.0, 2 / math.log(10)], atol=0.08)
    assert cal.posterior([0.0], prior=0.5)[0] == pytest.approx(0.5, abs=0.03)


def test_cllr_reference_values() -> None:
    s, y = _gauss()
    assert cllr(np.zeros_like(s), y) == pytest.approx(1.0)  # uninformative system
    true_llr10 = 2 * s / math.log(10)
    c = cllr(true_llr10, y)
    assert 0.0 < c < 1.0
    assert cllr(-true_llr10, y) > 1.0  # misleading system
    assert cllr_min(s, y) <= c + 1e-9  # PAV on the same data is a lower bound
    iso = ScoreCalibrator("isotonic", population="x").fit(s, y)
    assert np.isfinite(iso.log10_lr(np.array([-10.0, 10.0]))).all()


def test_calibrator_guards() -> None:
    with pytest.raises(ValueError):
        ScoreCalibrator("platt", population="x").fit([0.1, 0.2, 0.3], [1, 0, 0])
    with pytest.raises(ValueError):
        ScoreCalibrator("platt", population="x").fit([0.1, np.nan, 0.3, 0.4], [1, 1, 0, 0])
    with pytest.raises(RuntimeError):
        ScoreCalibrator("platt", population="x").log10_lr([0.0])


def test_fusion_uses_informative_features_and_handles_missing() -> None:
    rng = np.random.default_rng(1)
    n = 3000
    y = rng.integers(0, 2, n)
    strong = y * 2.0 + rng.normal(0, 1, n)
    weak = y * 0.5 + rng.normal(0, 1, n)
    noise = rng.normal(0, 1, n)
    x = np.c_[strong, weak, noise]
    x[rng.random(n) < 0.1, 1] = np.nan  # 10% missing
    fus = LogisticFusion(("strong", "weak", "noise")).fit(x, y)
    coef = fus.coefficients()
    assert coef["strong"] > coef["weak"] > abs(coef["noise"])
    fused = fus.score(x)
    assert np.isfinite(fused).all()
    from sklearn.metrics import roc_auc_score  # type: ignore[import-untyped]

    assert roc_auc_score(y, fused) > roc_auc_score(y, strong)  # fusion adds the weak signal


def test_thresholds_meet_targets_on_calibration_set() -> None:
    s, y = _gauss()
    llr = 2 * s / math.log(10)
    sup, inc = choose_thresholds(llr, y, max_fpr=0.05, max_fnr=0.05)
    assert inc <= sup
    assert np.mean(llr[y == 0] >= sup) <= 0.05
    assert np.mean(llr[y == 1] <= inc) <= 0.05
    pol = DecisionPolicy(sup, inc, 3, 10, 0.05, 0.05, "synthetic")
    assert pol.decide(sup + 1, 5, 25) == ("SUPPORTS", None)
    assert pol.decide(inc - 1, 5, 25) == ("INCONSISTENT", None)
    assert pol.decide(sup + 1, 1, 25) == ("INCONCLUSIVE", "insufficient_questioned_text")
    assert pol.decide(sup + 1, 5, 2) == ("INCONCLUSIVE", "insufficient_known_text")
    assert pol.decide(None, 5, 25)[0] == "INCONCLUSIVE"
    if inc < sup:
        assert pol.decide((inc + sup) / 2, 5, 25) == ("INCONCLUSIVE", "evidence_between_thresholds")


def test_overlapping_classes_collapse_band_safely() -> None:
    rng = np.random.default_rng(3)
    s = rng.normal(0, 1, 400)
    y = np.r_[np.ones(200), np.zeros(200)].astype(int)  # no signal
    sup, inc = choose_thresholds(s, y, max_fpr=0.05, max_fnr=0.05)
    assert inc <= sup
    with pytest.raises(ValueError):
        DecisionPolicy(0.0, 1.0, 1, 1, 0.05, 0.05, "x")


def test_fusion_run_end_to_end(tmp_path: Path) -> None:
    import json

    from textstyle_eval.artifacts import verify_run
    from textstyle_eval.fusion_run import run_fusion
    from textstyle_eval.runner import RunConfig, run_benchmark

    root = Path(__file__).resolve().parents[2]
    base = {
        "run_category": "DEMO_FIXTURE",
        "dataset_config": "packages/eval/textstyle_eval/datasets/configs/synthetic_fixture.yaml",
        "comparators": [
            {"id": "E0", "kind": "char_ngram", "params": {"ngram_range": [2, 3]}},
            {"id": "E1", "kind": "stylometry"},
        ],
        "bootstrap": {"n_resamples": 20, "seed": 0},
    }
    runs = {}
    for split in ("train", "val"):
        cfg = RunConfig.model_validate({**base, "run_name": f"f_{split}", "eval_split": split})
        runs[split] = run_benchmark(
            cfg, base_dir=root, artifacts_root=tmp_path, cache_dir=tmp_path
        ).run_dir
    out = run_fusion(
        runs["train"],
        runs["val"],
        ["E0", "E1"],
        tmp_path,
        name="fuse",
        population="synthetic val-cal authors",
        n_resamples=20,
        salt_override="test-fixed-salt",  # CPU-independent split of the tiny fixture
    )
    assert verify_run(out) == []
    body = json.loads((out / "fusion.json").read_text())
    thr = body["thresholds"]
    assert thr["inconsistent_log10_lr"] <= thr["support_log10_lr"]
    ev = body["evaluation_half"]["all"]
    assert ev["n_pairs"] == sum(
        ev[f"{c}_{d}"] for c in ("pos", "neg") for d in ("SUPPORTS", "INCONSISTENT", "INCONCLUSIVE")
    )
    m = json.loads((out / "manifest.json").read_text())
    assert m["calibration_population"] == "synthetic val-cal authors"
    assert m["thresholds_and_selection_split"]["selection_split"] == "val"
    import pandas as pd

    preds = pd.read_parquet(out / "predictions.parquet")
    assert set(preds["split"]) == {"val"} and set(preds["comparator"]) == {"F"}
    with pytest.raises(ValueError, match="train_run"):
        run_fusion(runs["val"], runs["val"], ["E0"], tmp_path, name="bad", population="x")
    assert "threshold_mode" not in body["spec"]  # default spec unchanged (run ids stable)
    out2 = run_fusion(
        runs["train"],
        runs["val"],
        ["E0", "E1"],
        tmp_path,
        name="fuse_slice",
        population="synthetic val-cal authors",
        n_resamples=20,
        salt_override="test-fixed-salt",
        threshold_mode="slice_max",
        threshold_rank="conformal",
        min_slice_neg=5,
        min_slice_pos=5,
    )
    assert verify_run(out2) == []
    b2 = json.loads((out2 / "fusion.json").read_text())
    assert b2["spec"]["threshold_mode"] == "slice_max"
    assert b2["spec"]["threshold_rank"] == "conformal"
    t2 = b2["thresholds"]
    assert t2["inconsistent_log10_lr"] <= t2["support_log10_lr"]
    assert t2["calibration_half_slices"]
    with pytest.raises(ValueError, match="threshold_mode"):
        run_fusion(
            runs["train"],
            runs["val"],
            ["E0"],
            tmp_path,
            name="b",
            population="x",
            threshold_mode="nope",
        )
    # size band (W5): only that known size is fitted and evaluated, and the author halves are
    # the same as the unfiltered fit's (the salt comes from the full val predictions)
    from textstyle_eval.fusion_run import fit_policy

    vpred = pd.read_parquet(runs["val"] / "predictions.parquet")
    k = int(vpred["messages_per_side"].astype(int).mode()[0])  # the best-populated size
    full = fit_policy(
        runs["train"], runs["val"], ["E0", "E1"], population="x", salt_override="test-fixed-salt"
    )
    band = fit_policy(
        runs["train"],
        runs["val"],
        ["E0", "E1"],
        known_sizes=[k],
        population="x",
        salt_override="test-fixed-salt",
    )
    assert set(band.eval_half["messages_per_side"].astype(int)) == {k}
    full_eval = set(full.eval_half.author_a) | set(full.eval_half.author_b)
    assert set(band.eval_half.author_a) | set(band.eval_half.author_b) <= full_eval
    assert not (set(band.cal_half.author_a) | set(band.cal_half.author_b)) & full_eval
    out3 = run_fusion(
        runs["train"],
        runs["val"],
        ["E0", "E1"],
        tmp_path,
        name="band",
        n_resamples=20,
        known_sizes=[k],
        population="x",
        salt_override="test-fixed-salt",
    )
    assert json.loads((out3 / "fusion.json").read_text())["spec"]["known_sizes"] == [k]


def test_allowed_errors_rank_rules() -> None:
    assert _allowed_errors(0.05, 51, "empirical") == 2  # expected new-pair FPR 3/52 > 5%
    assert _allowed_errors(0.05, 51, "conformal") == 1  # 2/52 <= 5%
    assert _allowed_errors(0.05, 453, "conformal") == 21  # 22/454 <= 5% < 23/454
    assert _allowed_errors(0.05, 18, "conformal") == 0  # clamped: guarantee unreachable
    with pytest.raises(ValueError):
        _allowed_errors(0.05, 10, "bogus")  # type: ignore[arg-type]
    for n in range(19, 400):
        a = _allowed_errors(0.05, n, "conformal")
        assert (a + 1) / (n + 1) <= 0.05 < (a + 2) / (n + 1)


def _sized_scores(seed: int = 0) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """Short slice: diff ~ N(-1,1). Long slice: diff ~ N(0.5,1) (LRs grow with text).
    Tiny slice: only 5 pairs per class. Same-author ~ N(2,1) everywhere."""
    rng = np.random.default_rng(seed)
    s, y, k = [], [], []
    for key, mu_diff, n in (("short", -1.0, 600), ("long", 0.5, 100), ("tiny", 3.0, 5)):
        s += [*rng.normal(2, 1, n), *rng.normal(mu_diff, 1, n)]
        y += [1] * n + [0] * n
        k += [key] * (2 * n)
    return np.array(s), np.array(y), k


def test_slice_max_meets_target_in_every_eligible_slice() -> None:
    s, y, k = _sized_scores()
    keys = np.array(k)
    pooled_sup, pooled_inc = choose_thresholds(s, y, max_fpr=0.05, max_fnr=0.05)
    long_neg = s[(keys == "long") & (y == 0)]
    assert np.mean(long_neg >= pooled_sup) > 0.05  # the run-4 failure mode
    sup, inc, rep = choose_thresholds_by_slice(
        s, y, k, max_fpr=0.05, max_fnr=0.05, min_slice_neg=20, min_slice_pos=20
    )
    assert sup >= pooled_sup and inc <= pooled_inc and inc <= sup
    for key in ("short", "long"):
        r = rep[key]
        assert r["support_log10_lr"] is not None
        assert float(r["cal_false_supports"] or 0) / float(r["n_neg"] or 1) <= 0.05
        assert float(r["cal_false_inconsistent"] or 0) / float(r["n_pos"] or 1) <= 0.05
    assert rep["long"]["binding"] is True and rep["short"]["binding"] is False
    # below the minimum count: no own threshold, covered by pooled; never lowers support
    assert rep["tiny"]["support_log10_lr"] is None
    assert rep["tiny"]["inconsistent_log10_lr"] is None
    # identical scores in a single slice: slice_max == pooled (conformal rank)
    one = ["all"] * s.size
    sup1, inc1, _ = choose_thresholds_by_slice(
        s, y, one, max_fpr=0.05, max_fnr=0.05, min_slice_neg=20, min_slice_pos=20
    )
    assert (sup1, inc1) == choose_thresholds(s, y, max_fpr=0.05, max_fnr=0.05, rank="conformal")
    # a floor from another rule is respected (never less conservative)
    sup2, inc2, _ = choose_thresholds_by_slice(
        s,
        y,
        k,
        max_fpr=0.05,
        max_fnr=0.05,
        min_slice_neg=20,
        min_slice_pos=20,
        floor=(sup + 1.0, inc - 1.0),
    )
    assert (sup2, inc2) == (sup + 1.0, inc - 1.0)
    with pytest.raises(ValueError):
        choose_thresholds_by_slice(
            s, y, one[:-1], max_fpr=0.05, max_fnr=0.05, min_slice_neg=20, min_slice_pos=20
        )


def test_conformal_rank_is_never_less_conservative() -> None:
    s, y = _gauss(n=300, seed=4)
    se, ie = choose_thresholds(s, y, max_fpr=0.05, max_fnr=0.05)
    sc, ic = choose_thresholds(s, y, max_fpr=0.05, max_fnr=0.05, rank="conformal")
    assert sc >= se and ic <= ie


def test_conformal_authors_counts_authors_not_pairs() -> None:
    import numpy as np
    from textstyle_core.decision import choose_thresholds

    rng = np.random.default_rng(0)
    # 18 different-author "authors" contributing 40 negative pairs, 30 positives
    neg_a = np.array([f"a{i % 18}" for i in range(40)])
    neg_b = np.array([f"a{(i + 5) % 18}" for i in range(40)])
    pos_a = np.array([f"p{i % 15}" for i in range(30)])
    s = np.r_[rng.normal(-1, 1, 40), rng.normal(1.5, 1, 30)]
    y = np.r_[np.zeros(40, int), np.ones(30, int)]
    aa, ab = np.r_[neg_a, pos_a], np.r_[neg_b, pos_a]
    sup_pairs, _ = choose_thresholds(s, y, max_fpr=0.05, max_fnr=0.05, rank="conformal")
    sup_auth, _ = choose_thresholds(
        s, y, max_fpr=0.05, max_fnr=0.05, rank="conformal_authors", authors=(aa, ab)
    )
    # 40 pairs allow 1 calibration error; 18 authors allow none: above every negative
    assert (s[:40] >= sup_pairs).sum() == 1
    assert (s[:40] >= sup_auth).sum() == 0 and sup_auth > sup_pairs
    # with many independent authors the rule matches pair-counted conformal
    many_a = np.array([f"x{i}" for i in range(200)])
    many_b = np.array([f"y{i}" for i in range(200)])
    s2 = np.r_[rng.normal(-1, 1, 200), rng.normal(1.5, 1, 200)]
    y2 = np.r_[np.zeros(200, int), np.ones(200, int)]
    a2 = np.r_[many_a, np.array([f"q{i}" for i in range(200)])]
    b2 = np.r_[many_b, np.array([f"q{i}" for i in range(200)])]
    r1 = choose_thresholds(s2, y2, max_fpr=0.05, max_fnr=0.05, rank="conformal")
    r2 = choose_thresholds(
        s2, y2, max_fpr=0.05, max_fnr=0.05, rank="conformal_authors", authors=(a2, b2)
    )
    assert (s2[:200] >= r2[0]).sum() <= (s2[:200] >= r1[0]).sum()
