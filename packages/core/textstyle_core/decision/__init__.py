"""Decision policy (W3-A; outline 08.6): SUPPORTS / INCONSISTENT / INCONCLUSIVE from a
calibrated log10 LR plus quality gates.

Thresholds are chosen on a VALIDATION calibration set for stated error targets, never on test
(CLAUDE.md rule 2):
  - support threshold: the smallest log10 LR whose different-author rate (FPR) <= max_fpr
  - inconsistent threshold: the largest log10 LR whose same-author rate (FNR) <= max_fnr
Scores between the two thresholds, and any pair that fails the quality gates, are INCONCLUSIVE
(rule 6). "SUPPORTS" means the writing is consistent with a common author, not proof.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from ..schemas import Decision


@dataclass(frozen=True)
class DecisionPolicy:
    support_log10_lr: float
    inconsistent_log10_lr: float
    min_questioned_messages: int
    min_known_messages: int
    max_fpr: float
    max_fnr: float
    population: str

    def __post_init__(self) -> None:
        if self.inconsistent_log10_lr > self.support_log10_lr:
            raise ValueError("inconsistent threshold must not exceed the support threshold")

    def decide(
        self, log10_lr: float | None, n_questioned: int, n_known: int
    ) -> tuple[Decision, str | None]:
        if n_questioned < self.min_questioned_messages:
            return "INCONCLUSIVE", "insufficient_questioned_text"
        if n_known < self.min_known_messages:
            return "INCONCLUSIVE", "insufficient_known_text"
        if log10_lr is None or not np.isfinite(log10_lr):
            return "INCONCLUSIVE", "no_score"
        if log10_lr >= self.support_log10_lr:
            return "SUPPORTS", None
        if log10_lr <= self.inconsistent_log10_lr:
            return "INCONSISTENT", None
        return "INCONCLUSIVE", "evidence_between_thresholds"


def choose_thresholds(
    log10_lrs: npt.ArrayLike, labels: npt.ArrayLike, *, max_fpr: float, max_fnr: float
) -> tuple[float, float]:
    """(support, inconsistent) thresholds meeting the error targets on this calibration set.

    If the targets cannot both be met without crossing, the band collapses to the support
    threshold, so the inconsistent side never contradicts the FPR target.
    """
    s = np.asarray(log10_lrs, dtype=np.float64)
    y = np.asarray(labels, dtype=np.int64)
    same, diff = np.sort(s[y == 1]), np.sort(s[y == 0])
    if same.size == 0 or diff.size == 0:
        raise ValueError("threshold selection needs both classes")
    allowed_fp = int(np.floor(max_fpr * diff.size))
    # support threshold: strictly above all but `allowed_fp` different-author scores
    support = float(np.nextafter(diff[diff.size - allowed_fp - 1], np.inf))
    allowed_fn = int(np.floor(max_fnr * same.size))
    # inconsistent threshold: at or below at most `allowed_fn` same-author scores
    inconsistent = (
        float(np.nextafter(same[allowed_fn], -np.inf))
        if allowed_fn < same.size
        else float(same[-1])
    )
    return support, min(inconsistent, support)


__all__ = ["DecisionPolicy", "choose_thresholds"]
