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

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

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
        self,
        log10_lr: float | None,
        n_questioned: int,
        n_known: int,
        *,
        register_mismatch: bool = False,
        ai_assisted: bool = False,
    ) -> tuple[Decision, str | None]:
        """Gates (rule 6) run before the score is looked at:
        - register_mismatch: known and questioned are different kinds of writing
          (textstyle_core.quality.register.RegisterGate; X7/X9/X13);
        - ai_assisted: either side flagged as possibly AI-assisted (X10b/X13). Scores calibrated
          on human text are invalid there (both-AI pairs produce false matches).
        Both default to False, which leaves the original behaviour unchanged."""
        if n_questioned < self.min_questioned_messages:
            return "INCONCLUSIVE", "insufficient_questioned_text"
        if n_known < self.min_known_messages:
            return "INCONCLUSIVE", "insufficient_known_text"
        if register_mismatch:
            return "INCONCLUSIVE", "register_mismatch"
        if ai_assisted:
            return "INCONCLUSIVE", "possible_ai_assisted_text"
        if log10_lr is None or not np.isfinite(log10_lr):
            return "INCONCLUSIVE", "no_score"
        if log10_lr >= self.support_log10_lr:
            return "SUPPORTS", None
        if log10_lr <= self.inconsistent_log10_lr:
            return "INCONSISTENT", None
        return "INCONCLUSIVE", "evidence_between_thresholds"


RankRule = Literal["empirical", "conformal", "conformal_authors"]


def _allowed_errors(rate: float, n: int, rank: RankRule) -> int:
    """How many calibration errors the threshold may leave on its wrong side.

    empirical: floor(rate * n), so the calibration-set error rate is <= rate. A new pair from
    the same population then exceeds the threshold with expected probability (a + 1) / (n + 1),
    which can be above ``rate`` (e.g. 3/52 = 5.8% for n = 51 at 5%).
    conformal: the largest a with (a + 1) / (n + 1) <= rate, so the EXPECTED error rate on new
    exchangeable pairs is <= rate (split-conformal order statistic). Clamped at 0 (the most
    conservative threshold the data allow); for n + 1 < 1 / rate the guarantee is not reachable.
    """
    if rank == "empirical":
        return int(np.floor(rate * n))
    if rank == "conformal":
        return max(int(np.floor(rate * (n + 1))) - 1, 0)
    raise ValueError(f"unknown rank rule {rank!r}")


def _allowed(rate: float, n_pairs: int, n_authors: int | None, rank: RankRule) -> int:
    """conformal_authors: pairs sharing an author are not independent (CLAUDE.md rule 7), so
    the conformal count is taken over distinct AUTHORS and scaled back to pairs:
    floor(a_authors * n_pairs / n_authors). With n_authors + 1 < 1 / rate this is 0 (the
    threshold sits above every calibration error); with many authors it matches `conformal`."""
    if rank != "conformal_authors":
        return _allowed_errors(rate, n_pairs, rank)
    if not n_authors:
        raise ValueError("conformal_authors needs author ids")
    a = _allowed_errors(rate, n_authors, "conformal")
    return int(np.floor(a * n_pairs / n_authors))


def _n_authors(*ids: npt.NDArray[np.str_]) -> int:
    return int(np.unique(np.concatenate(ids)).size) if ids and ids[0].size else 0


def _support(
    diff_sorted: npt.NDArray[np.float64],
    max_fpr: float,
    rank: RankRule,
    n_authors: int | None = None,
) -> float:
    allowed_fp = _allowed(max_fpr, diff_sorted.size, n_authors, rank)
    # strictly above all but `allowed_fp` different-author scores
    return float(np.nextafter(diff_sorted[diff_sorted.size - allowed_fp - 1], np.inf))


def _inconsistent(
    same_sorted: npt.NDArray[np.float64],
    max_fnr: float,
    rank: RankRule,
    n_authors: int | None = None,
) -> float:
    allowed_fn = _allowed(max_fnr, same_sorted.size, n_authors, rank)
    # at or below at most `allowed_fn` same-author scores
    if allowed_fn < same_sorted.size:
        return float(np.nextafter(same_sorted[allowed_fn], -np.inf))
    return float(same_sorted[-1])


def choose_thresholds(
    log10_lrs: npt.ArrayLike,
    labels: npt.ArrayLike,
    *,
    max_fpr: float,
    max_fnr: float,
    rank: RankRule = "empirical",
    authors: tuple[npt.ArrayLike, npt.ArrayLike] | None = None,
) -> tuple[float, float]:
    """(support, inconsistent) thresholds meeting the error targets on this calibration set.

    If the targets cannot both be met without crossing, the band collapses to the support
    threshold, so the inconsistent side never contradicts the FPR target.
    authors: (author_a, author_b) per pair; required by rank="conformal_authors".
    """
    s = np.asarray(log10_lrs, dtype=np.float64)
    y = np.asarray(labels, dtype=np.int64)
    same, diff = np.sort(s[y == 1]), np.sort(s[y == 0])
    if same.size == 0 or diff.size == 0:
        raise ValueError("threshold selection needs both classes")
    na_pos = na_neg = None
    if authors is not None:
        aa, ab = (np.asarray(x, dtype=str) for x in authors)
        na_pos, na_neg = _n_authors(aa[y == 1]), _n_authors(aa[y == 0], ab[y == 0])
    support = _support(diff, max_fpr, rank, na_neg)
    return support, min(_inconsistent(same, max_fnr, rank, na_pos), support)


SliceReport = dict[str, float | int | bool | None]


def choose_thresholds_by_slice(
    log10_lrs: npt.ArrayLike,
    labels: npt.ArrayLike,
    slices: Sequence[str],
    *,
    max_fpr: float,
    max_fnr: float,
    min_slice_neg: int,
    min_slice_pos: int,
    rank: RankRule = "conformal",
    floor: tuple[float, float] | None = None,
    authors: tuple[npt.ArrayLike, npt.ArrayLike] | None = None,
) -> tuple[float, float, dict[str, SliceReport]]:
    """ONE (support, inconsistent) pair chosen to meet the targets in EVERY calibration slice.

    Slices are evidence-quantity cells (e.g. known x questioned size). Different-author LRs grow
    with text quantity, so a threshold pooled across slices can meet the target overall while
    violating it on long-text slices. Here:
      support      = max(pooled support, support of each slice with >= min_slice_neg negatives)
      inconsistent = min(pooled inconsistent, inconsistent of each slice with >= min_slice_pos
                         positives), and never above support
    Slices below the minimum counts get no threshold of their own and are covered by the pooled
    one. Taking the extreme over slices is deliberately conservative: it never relaxes the
    pooled thresholds, and trades same-author SUPPORTS (more INCONCLUSIVE) for a per-slice error
    target. Per-slice thresholds LOWER than pooled are never used: with tens of negatives per
    slice they are too noisy to relax a forensic error target.

    floor: optional (support, inconsistent) from another rule (e.g. the default pooled
    thresholds); the result is never less conservative than it.

    Returns (support, inconsistent, per-slice report incl. calibration-set error counts at the
    final support threshold and at the pooled one (diagnostic: is a slice violation visible on
    the calibration set?)).
    """
    s = np.asarray(log10_lrs, dtype=np.float64)
    y = np.asarray(labels, dtype=np.int64)
    keys = np.asarray(list(slices), dtype=str)
    if keys.size != s.size or y.size != s.size:
        raise ValueError("log10_lrs, labels and slices must have the same length")
    aa = ab = None
    if authors is not None:
        aa, ab = (np.asarray(x, dtype=str) for x in authors)
    support, inconsistent = choose_thresholds(
        s, y, max_fpr=max_fpr, max_fnr=max_fnr, rank=rank, authors=authors
    )
    if floor is not None:
        support, inconsistent = max(support, floor[0]), min(inconsistent, floor[1])
    pooled_support = support
    report: dict[str, SliceReport] = {}
    for key in sorted(set(keys.tolist())):
        m = keys == key
        neg, pos = np.sort(s[m & (y == 0)]), np.sort(s[m & (y == 1)])
        na_neg = na_pos = None
        if aa is not None and ab is not None:
            na_neg = _n_authors(aa[m & (y == 0)], ab[m & (y == 0)])
            na_pos = _n_authors(aa[m & (y == 1)])
        sup_k = _support(neg, max_fpr, rank, na_neg) if neg.size >= max(min_slice_neg, 1) else None
        inc_k = (
            _inconsistent(pos, max_fnr, rank, na_pos) if pos.size >= max(min_slice_pos, 1) else None
        )
        if sup_k is not None:
            support = max(support, sup_k)
        if inc_k is not None:
            inconsistent = min(inconsistent, inc_k)
        report[key] = {
            "n_neg": int(neg.size),
            "n_pos": int(pos.size),
            "n_neg_authors": na_neg,
            "n_pos_authors": na_pos,
            "support_log10_lr": sup_k,
            "inconsistent_log10_lr": inc_k,
        }
    inconsistent = min(inconsistent, support)
    for key, r in report.items():
        m = keys == key
        r["cal_false_supports_at_pooled"] = int(np.sum(s[m & (y == 0)] >= pooled_support))
        r["cal_false_supports"] = int(np.sum(s[m & (y == 0)] >= support))
        r["cal_false_inconsistent"] = int(np.sum(s[m & (y == 1)] <= inconsistent))
        r["binding"] = r["support_log10_lr"] == support
    return support, inconsistent, report


__all__ = ["DecisionPolicy", "choose_thresholds", "choose_thresholds_by_slice"]
