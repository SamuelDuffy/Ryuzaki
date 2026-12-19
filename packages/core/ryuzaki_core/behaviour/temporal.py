"""Temporal behaviour features for a pair of accounts (P1 of the behavioural-evidence plan).

Only timestamps are used, so this works for any export with times (chat, email, forum). One
operator has one clock and one schedule, and usually cannot type in two accounts at once:
- hour_cos, weekday_cos: cosine similarity of hour-of-day / day-of-week activity profiles (UTC);
- day_jaccard: overlap of active calendar days;
- span_overlap: overlap of the two accounts' active periods (first..last message);
- coactive_rate: share of 10-minute bins in which BOTH accounts post, relative to the quieter
  account (sockpuppets and nick variants tend to alternate, giving low values);
- switch_gap_log: log1p of the median minutes between consecutive messages of the two accounts
  in their merged timeline, on days both are active (a quick hand-over gives low values).
These are uncalibrated features. Evidence weight comes from validation-fitted models and the
within-case background (`within_case_percentile`), never from a single feature.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import datetime
from itertools import pairwise

import numpy as np

TEMPORAL_VERSION = "temporal-1"
TEMPORAL_FEATURES = (
    "hour_cos",
    "weekday_cos",
    "day_jaccard",
    "span_overlap",
    "coactive_rate",
    "switch_gap_log",
)


def _cos(a: np.ndarray, b: np.ndarray) -> float:
    na, nb = float(np.linalg.norm(a)), float(np.linalg.norm(b))
    return float(a @ b / (na * nb)) if na > 0 and nb > 0 else 0.0


def temporal_features(
    ts_a: Sequence[datetime], ts_b: Sequence[datetime], *, bin_minutes: int = 10
) -> dict[str, float]:
    if not ts_a or not ts_b:
        raise ValueError("both accounts need at least one timestamp")
    a, b = sorted(ts_a), sorted(ts_b)
    hours_a = np.bincount([t.hour for t in a], minlength=24).astype(float)
    hours_b = np.bincount([t.hour for t in b], minlength=24).astype(float)
    wd_a = np.bincount([t.weekday() for t in a], minlength=7).astype(float)
    wd_b = np.bincount([t.weekday() for t in b], minlength=7).astype(float)
    days_a, days_b = {t.date() for t in a}, {t.date() for t in b}
    day_j = len(days_a & days_b) / len(days_a | days_b)
    start, end = max(a[0], b[0]), min(a[-1], b[-1])
    union = (max(a[-1], b[-1]) - min(a[0], b[0])).total_seconds()
    span = max(0.0, (end - start).total_seconds()) / union if union > 0 else 1.0
    step = bin_minutes * 60
    bins_a = {int(t.timestamp()) // step for t in a}
    bins_b = {int(t.timestamp()) // step for t in b}
    coactive = len(bins_a & bins_b) / min(len(bins_a), len(bins_b))
    shared = days_a & days_b
    merged = sorted(
        [(t, 0) for t in a if t.date() in shared] + [(t, 1) for t in b if t.date() in shared]
    )
    gaps = [(t2 - t1).total_seconds() / 60.0 for (t1, s1), (t2, s2) in pairwise(merged) if s1 != s2]
    switch = math.log1p(float(np.median(gaps))) if gaps else math.log1p(24 * 60.0)
    return {
        "hour_cos": _cos(hours_a, hours_b),
        "weekday_cos": _cos(wd_a, wd_b),
        "day_jaccard": day_j,
        "span_overlap": span,
        "coactive_rate": coactive,
        "switch_gap_log": switch,
    }


def within_case_percentile(value: float, background: Sequence[float]) -> float | None:
    """Share of background pairs (other account pairs in the SAME case) with a value <= this
    pair's. None when the background is empty. Used to report how unusual a pair is inside its
    own community; the background pairs themselves are never reported (forensic-scope.md)."""
    if not background:
        return None
    bg = np.asarray(background, dtype=float)
    return float((bg <= value).mean())
