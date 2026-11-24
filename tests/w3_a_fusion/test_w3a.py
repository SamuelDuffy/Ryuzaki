"""W3-A core: calibration to LRs, Cllr, fusion, decision policy. Synthetic data with known truth."""

from __future__ import annotations

import math

import numpy as np
import pytest
from textstyle_core.calibration import ScoreCalibrator, cllr, cllr_min
from textstyle_core.decision import DecisionPolicy, choose_thresholds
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
