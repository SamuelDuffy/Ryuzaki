"""Combined timeline aggregation (review platform RP11): the Phase 02 timeline over records of
every evidence type, with per-type lanes.

Each record brings one kind and one time: a `Timestamp` (explicit, assumed or unknown), or None
with a status saying why it has no calendar time (`native_only`, `not_read`). The buckets are
`timeline.aggregate_times` over the timestamps, unchanged; lanes split each bucket by kind
with the same half-open bounds and the same time policy, so they add up to it.
`tests/w1_g_api/test_timeline_mixed.py` checks every count and selection against a brute-force
scan.
"""

from __future__ import annotations

import bisect
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import get_args

from .artifact_times import ARTIFACT_TIME_REVISION
from .schemas.artifacts import ArtifactKind
from .schemas.evidence import Timestamp
from .schemas.timeline import TimelineGranularity, TimelinePayload
from .schemas.timeline_mixed import (
    MixedStatusCounts,
    MixedTimelinePayload,
    MixedTimeStatus,
    TimelineKindLane,
)
from .timeline import aggregate_times

_KINDS: tuple[ArtifactKind, ...] = get_args(ArtifactKind)


@dataclass(frozen=True)
class TimedRecord:
    """One record's kind and time. `timestamp` is None exactly when `status` is `native_only`
    or `not_read`."""

    kind: ArtifactKind
    timestamp: Timestamp | None
    status: MixedTimeStatus

    def __post_init__(self) -> None:
        if (self.timestamp is None) != (self.status in ("native_only", "not_read")):
            raise ValueError("only a native-only or not-read record has no timestamp")


def _between(sorted_times: Sequence[datetime], a: datetime, b: datetime) -> int:
    return bisect.bisect_left(sorted_times, b) - bisect.bisect_left(sorted_times, a)


def _counts(
    records: Sequence[TimedRecord], inner: TimelinePayload, include_assumed: bool
) -> tuple[MixedStatusCounts, tuple[int, ...], tuple[int, ...]]:
    explicit = sorted(
        r.timestamp.utc
        for r in records
        if r.timestamp is not None and r.timestamp.status == "explicit" and r.timestamp.utc
    )
    assumed = sorted(
        r.timestamp.utc
        for r in records
        if r.timestamp is not None and r.timestamp.status == "assumed" and r.timestamp.utc
    )
    per_e = [_between(explicit, b.start_utc, b.end_utc) for b in inner.buckets]
    per_a = [_between(assumed, b.start_utc, b.end_utc) for b in inner.buckets]
    lo, hi = inner.range_start_utc, inner.range_end_utc
    ne = 0 if lo is None or hi is None else _between(explicit, lo, hi)
    na = 0 if lo is None or hi is None else _between(assumed, lo, hi)
    reasons = [
        r.timestamp.reason for r in records if r.timestamp and r.timestamp.status == "unknown"
    ]
    counts = MixedStatusCounts(
        n_records=len(records),
        n_explicit_in_range=ne,
        n_assumed_in_range=na,
        n_dated_outside_range=len(explicit) + len(assumed) - ne - na,
        n_undated_missing=sum(x == "absent" for x in reasons),
        n_undated_invalid=sum(x == "unreadable" for x in reasons),
        n_native_only=sum(r.status == "native_only" for r in records),
        n_not_read=sum(r.status == "not_read" for r in records),
        n_counted=ne + (na if include_assumed else 0),
    )
    counted = tuple(e + (a if include_assumed else 0) for e, a in zip(per_e, per_a, strict=True))
    return counts, counted, tuple(per_a)


def aggregate_mixed(
    records: Sequence[TimedRecord],
    *,
    kinds: Sequence[ArtifactKind],
    timezone: str,
    granularity: TimelineGranularity,
    include_assumed: bool,
    start: datetime | None = None,
    end: datetime | None = None,
) -> MixedTimelinePayload:
    """Buckets, status counts and per-type lanes for records already limited to the scope
    (exhibits, accounts, evidence types). Raises TimezoneError or TooManyBuckets."""
    inner = aggregate_times(
        [r.timestamp for r in records if r.timestamp is not None],
        timezone=timezone,
        granularity=granularity,
        include_assumed=include_assumed,
        start=start,
        end=end,
    )
    total, _, _ = _counts(records, inner, include_assumed)
    lanes = []
    for k in _KINDS:
        mine = [r for r in records if r.kind == k]
        if not mine:
            continue
        sc, counted, assumed = _counts(mine, inner, include_assumed)
        lanes.append(TimelineKindLane(kind=k, counts=counted, n_assumed=assumed, status_counts=sc))
    return MixedTimelinePayload(
        kinds=tuple(sorted(set(kinds))),
        artifact_time_revision=ARTIFACT_TIME_REVISION,
        timeline=inner,
        status_counts=total,
        lanes=tuple(lanes),
    )
