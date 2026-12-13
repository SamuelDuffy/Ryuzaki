"""R1 ELUB / exact Cllr_min checks on synthetic numbers only."""

import numpy as np
from textstyle_core.calibration import cllr
from textstyle_eval.r1_elub import cllr_min_exact, elub, eps_floor_bounds


def test_elub_bounded_by_sample_size() -> None:
    rng = np.random.default_rng(0)
    same, diff = rng.normal(2, 1, 50), rng.normal(-2, 1, 80)
    lo, hi = elub(np.r_[same, diff], np.r_[np.ones(50), np.zeros(80)])
    # upper bound cannot exceed ~N_diff+1, lower cannot go below ~1/(N_same+1)
    assert 0 < hi <= np.log10(81) + 0.01
    assert -np.log10(51) - 0.01 <= lo < 0


def test_elub_uninformative_is_zero() -> None:
    s = np.zeros(40)
    assert elub(s, np.r_[np.ones(20), np.zeros(20)]) == (0.0, 0.0)


def test_cllr_min_exact_perfect_separation_is_zero() -> None:
    assert cllr_min_exact([0.1, 0.2, 0.8, 0.9], [0, 0, 1, 1]) == 0.0


def test_cllr_min_exact_le_cllr() -> None:
    rng = np.random.default_rng(1)
    s = np.r_[rng.normal(1, 1, 30), rng.normal(-1, 1, 30)]
    y = np.r_[np.ones(30), np.zeros(30)].astype(int)
    assert cllr_min_exact(s, y) <= cllr(s / 2, y) + 1e-12


def test_eps_floor_bounds_symmetric_at_equal_classes() -> None:
    lo, hi = eps_floor_bounds(100_000, 100_000)
    assert np.isclose(lo, -hi) and np.isclose(hi, np.log10(0.9999 / 0.0001))
