"""Score calibration and likelihood ratios (W3-A; outline 08.5, docs/backlog/forensic-scope.md).

A calibrator maps a raw score to log10 likelihood ratio:
    LR = P(score | same author) / P(score | different authors, calibration population).
It is fit on a held-out calibration set that is never the test split (CLAUDE.md rule 2),
and it always carries the name of that population (rule 5). Posterior probabilities depend
on a prior, so they are only reported "under benchmark assumptions" (outline 08.5).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Literal

import numpy as np
import numpy.typing as npt
from sklearn.isotonic import IsotonicRegression  # type: ignore[import-untyped]
from sklearn.linear_model import LogisticRegression  # type: ignore[import-untyped]

Method = Literal["platt", "isotonic"]
_LN10 = math.log(10.0)
# Isotonic posteriors of exactly 0/1 would give infinite LRs, so the ISOTONIC branch clips them
# to keep log10 LR finite. This is a numerical guard only: it does not bound the LR by what the
# data support, and the Platt branch (every deployed route) is never clipped. The data-supported
# range is `elub` below, which is reported next to the LR and never applied to its value (R1).
_EPS_FLOOR = 1e-4
ELUB_STEP = 0.01
ELUB_MAX_LOG10 = 12.0


@dataclass
class ScoreCalibrator:
    method: Method
    population: str
    """Who the LR's denominator describes, e.g. "enron_email val-calibration authors (n=21)"."""
    n_same: int = 0
    n_diff: int = 0
    _a: float = 0.0
    _b: float = 0.0
    _iso: IsotonicRegression | None = field(default=None, repr=False)
    fitted: bool = False

    def fit(self, scores: npt.ArrayLike, labels: npt.ArrayLike) -> ScoreCalibrator:
        s = np.asarray(scores, dtype=np.float64)
        y = np.asarray(labels, dtype=np.int64)
        if s.shape != y.shape or s.ndim != 1:
            raise ValueError("scores and labels must be equal-length 1-D arrays")
        if not np.isfinite(s).all():
            raise ValueError("calibration scores must be finite (drop unscored pairs first)")
        self.n_same, self.n_diff = int((y == 1).sum()), int((y == 0).sum())
        if self.n_same < 2 or self.n_diff < 2:
            raise ValueError("calibration needs at least 2 same-author and 2 different pairs")
        if self.method == "platt":
            lr = LogisticRegression(C=1e6, max_iter=1000)
            lr.fit(s.reshape(-1, 1), y)
            self._a, self._b = float(lr.coef_[0, 0]), float(lr.intercept_[0])
        else:
            iso = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip")
            iso.fit(s, y)
            self._iso = iso
        self.fitted = True
        return self

    @property
    def prior_log_odds(self) -> float:
        """Log-odds of same-author in the calibration set (removed to obtain an LR)."""
        return math.log(self.n_same / self.n_diff)

    def log10_lr(self, scores: npt.ArrayLike) -> npt.NDArray[np.float64]:
        if not self.fitted:
            raise RuntimeError("calibrator is not fitted")
        s = np.asarray(scores, dtype=np.float64)
        if self.method == "platt":
            post_log_odds = self._a * s + self._b
        else:
            assert self._iso is not None
            eps = max(_EPS_FLOOR, 1.0 / (2 * (self.n_same + self.n_diff)))
            p = np.clip(self._iso.predict(s), eps, 1.0 - eps)
            post_log_odds = np.log(p / (1.0 - p))
        return np.asarray((post_log_odds - self.prior_log_odds) / _LN10, dtype=np.float64)

    def posterior(self, scores: npt.ArrayLike, prior: float) -> npt.NDArray[np.float64]:
        """P(same author) for a stated prior. Only meaningful under that stated assumption."""
        if not 0.0 < prior < 1.0:
            raise ValueError("prior must be in (0, 1)")
        lo = self.log10_lr(scores) * _LN10 + math.log(prior / (1.0 - prior))
        return np.asarray(1.0 / (1.0 + np.exp(-lo)), dtype=np.float64)


def cllr(log10_lrs: npt.ArrayLike, labels: npt.ArrayLike) -> float:
    """Log-likelihood-ratio cost (Brümmer & du Preez 2006), in bits.

    0 = perfect, 1 = an uninformative system that always says LR=1; above 1 means misleading.
    """
    llr = np.asarray(log10_lrs, dtype=np.float64) * _LN10
    y = np.asarray(labels, dtype=np.int64)
    same, diff = llr[y == 1], llr[y == 0]
    if same.size == 0 or diff.size == 0:
        raise ValueError("Cllr needs both same-author and different-author pairs")
    c_same = float(np.mean(np.logaddexp(0.0, -same))) / math.log(2.0)
    c_diff = float(np.mean(np.logaddexp(0.0, diff))) / math.log(2.0)
    return 0.5 * (c_same + c_diff)


def cllr_min(scores: npt.ArrayLike, labels: npt.ArrayLike) -> float:
    """Cllr after the best monotone recalibration (PAV) on the SAME data: discrimination-only
    cost. Cllr - Cllr_min is the calibration loss."""
    cal = ScoreCalibrator("isotonic", population="oracle-PAV").fit(scores, labels)
    return cllr(cal.log10_lr(scores), labels)


def cllr_min_exact(scores: npt.ArrayLike, labels: npt.ArrayLike) -> float:
    """Cllr after the optimal monotone (PAV) map on the same data, without an eps clip.

    Discrimination-only cost; Cllr - Cllr_min_exact is the calibration loss (Cllr_cal). A PAV
    block holding a same-author pair has posterior > 0 and one holding a different-author pair
    has posterior < 1, so every cost term is finite. Ties are pooled by IsotonicRegression.
    """
    s = np.asarray(scores, dtype=np.float64)
    y = np.asarray(labels).astype(int)
    ns, nd = int(y.sum()), int((1 - y).sum())
    if ns == 0 or nd == 0:
        raise ValueError("Cllr_min needs both classes")
    iso = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip").fit(s, y)
    p = np.asarray(iso.predict(s), dtype=np.float64)
    ps, pd_ = p[y == 1], p[y == 0]
    c_same = float(np.mean(np.log2(1.0 + (1.0 - ps) / ps * (ns / nd))))
    c_diff = float(np.mean(np.log2(1.0 + pd_ / (1.0 - pd_) * (nd / ns))))
    return 0.5 * (c_same + c_diff)


def elub(
    log10_lrs: npt.ArrayLike, labels: npt.ArrayLike, *, add_misleading: int = 1
) -> tuple[float, float]:
    """(lower, upper) log10 LR bounds that these validation LRs empirically support.

    ELUB (Vergeer, Bolck, Peschier, Berger & Hendrikse 2016, Science & Justice 56:482-491).
    At a threshold t > 1 (prior odds 1/t) a system beats the neutral system (LR = 1 always) iff
    P(LR > t | Hs) > t * P(LR > t | Hd); at t < 1 iff P(LR <= t | Hs) < t * P(LR <= t | Hd). One
    misleading dummy is added per class, so the bounds are finite and shrink with less data.
    The upper bound is the last grid point (step 0.01 log10) before the condition first fails,
    scanning up from 0; the lower bound mirrors it. Pairs are counted, not authors, so with
    several pairs per author the bounds are if anything too generous.
    """
    llr = np.asarray(log10_lrs, dtype=np.float64)
    y = np.asarray(labels).astype(bool)
    same, diff = llr[y], llr[~y]
    if same.size == 0 or diff.size == 0:
        raise ValueError("ELUB needs both classes")
    ns, nd = same.size + add_misleading, diff.size + add_misleading
    grid = np.arange(0.0, ELUB_MAX_LOG10 + ELUB_STEP / 2, ELUB_STEP)
    # upper: the dummy Hd comparison lies above every t, so it adds to the Hd count only
    p_s_up = (same[None, :] > grid[:, None]).sum(1) / ns
    p_d_up = ((diff[None, :] > grid[:, None]).sum(1) + add_misleading) / nd
    upper = _last_ok(grid, p_s_up > (10.0**grid) * p_d_up)
    # lower: t = 10^-g; the dummy Hs comparison lies below every t
    t = -grid
    p_s_lo = ((same[None, :] <= t[:, None]).sum(1) + add_misleading) / ns
    p_d_lo = (diff[None, :] <= t[:, None]).sum(1) / nd
    lower = -_last_ok(grid, p_s_lo < (10.0**t) * p_d_lo)
    return float(lower) + 0.0, float(upper)


def _last_ok(grid: npt.NDArray[np.float64], ok: npt.NDArray[np.bool_]) -> float:
    """Grid value just before the first failure (0 when it fails at once)."""
    if ok.all():
        return float(grid[-1])
    first_fail = int(np.argmin(ok))
    return float(grid[first_fail - 1]) if first_fail > 0 else 0.0


__all__ = ["Method", "ScoreCalibrator", "cllr", "cllr_min", "cllr_min_exact", "elub"]
