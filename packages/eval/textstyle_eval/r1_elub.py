"""R1: ELUB bounds, exact PAV Cllr_min and Tippett curves for calibrated log10 LRs.

Research code (docs/notes/R1.md). `elub` and `cllr_min_exact` now live in
textstyle_core.calibration (I1) and are re-exported here for the R1 scripts.

ELUB (empirical lower and upper bound; Vergeer, Bolck, Peschier, Berger & Hendrikse 2016,
Science & Justice 56:482-491). At a threshold t > 1 (prior odds 1/t), a system beats the
neutral system (LR = 1 always) iff P(LR > t | Hs) > t * P(LR > t | Hd); at t < 1 iff
P(LR <= t | Hs) < t * P(LR <= t | Hd). One misleading dummy is added per class, so the bounds
are finite and shrink with less data (upper bound of order N_diff, lower of order 1/N_same).
The upper bound is the last grid point before the condition first fails, scanning up from
log10 t = 0; the lower bound mirrors it.
"""

from __future__ import annotations

import math

import numpy as np
import numpy.typing as npt
from textstyle_core.calibration import cllr_min_exact, elub

__all__ = ["cllr_min_exact", "elub", "eps_floor_bounds", "tippett"]


def tippett(
    log10_lrs: npt.ArrayLike, labels: npt.ArrayLike, grid: npt.NDArray[np.float64]
) -> dict[str, list[float]]:
    """Fraction of same-author and different-author LRs >= each grid value."""
    llr = np.asarray(log10_lrs, dtype=np.float64)
    y = np.asarray(labels).astype(bool)
    same, diff = llr[y], llr[~y]
    return {
        "log10_lr": [float(g) for g in grid],
        "same_author_ge": [float((same >= g).mean()) for g in grid],
        "different_author_ge": [float((diff >= g).mean()) for g in grid],
    }


def eps_floor_bounds(n_same: int, n_diff: int, eps_floor: float = 1e-4) -> tuple[float, float]:
    """The log10 LR range ScoreCalibrator's isotonic branch clips to (it never clips Platt)."""
    eps = max(eps_floor, 1.0 / (2 * (n_same + n_diff)))
    prior = math.log10(n_same / n_diff)
    span = math.log10((1.0 - eps) / eps)
    return -span - prior, span - prior
