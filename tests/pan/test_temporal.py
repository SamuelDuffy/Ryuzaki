"""Temporal behaviour features on synthetic timelines."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from textstyle_core.behaviour import temporal_features, within_case_percentile

T0 = datetime(2024, 3, 4, 20, 0, tzinfo=UTC)


def test_alternating_accounts_have_low_coactivity_and_fast_switches() -> None:
    # One operator: account A posts, then account B, never at the same time.
    a = [T0 + timedelta(days=d, minutes=m) for d in range(10) for m in (0, 2, 4)]
    b = [T0 + timedelta(days=d, minutes=m) for d in range(10) for m in (30, 32, 34)]
    f = temporal_features(a, b)
    assert f["hour_cos"] > 0.99 and f["day_jaccard"] == 1.0
    assert f["coactive_rate"] == 0.0
    assert f["switch_gap_log"] < 3.5  # ~26 minutes


def test_different_schedules_score_low() -> None:
    a = [T0 + timedelta(days=d) for d in range(10)]
    b = [T0 + timedelta(days=d + 30, hours=11) for d in range(10)]
    f = temporal_features(a, b)
    assert f["hour_cos"] < 0.1 and f["day_jaccard"] == 0.0 and f["span_overlap"] == 0.0


def test_within_case_percentile_and_validation() -> None:
    assert within_case_percentile(0.9, [0.1, 0.5, 0.95]) == pytest.approx(2 / 3)
    assert within_case_percentile(0.5, []) is None
    with pytest.raises(ValueError):
        temporal_features([], [T0])
