"""Case timeline aggregation (roadmap Phase 02, handoff 1): local calendar buckets in an IANA
zone as half-open UTC instant ranges, and descriptive counts of evidence events in them.

A bucket is a maximal run of instants with the same local key: the local wall hour and its UTC
offset (hour), the local date (day), the local Monday (week) or the local year and month
(month). So a repeated hour at a DST fall-back gives two buckets with the same label and
different offsets, and a skipped hour gives none. Boundaries are found from the local unit
starts (both folds where a wall time repeats) and the zone's offset transitions, then adjacent
runs with equal keys are merged; `tests/w1_g_api/test_timeline.py` checks this against a
brute-force scan of every quarter hour.

Counting reads `EvidenceEvent.timestamp` only (no text) and never guesses a time: explicit
times are counted, assumed ones only on request, unknown ones go to the undated list.
"""

from __future__ import annotations

import bisect
import importlib
import itertools
import zoneinfo
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Literal, TypeVar

from .schemas.evidence import EvidenceEvent, Timestamp
from .schemas.timeline import (
    TIMELINE_BUCKETS_MAX,
    TimelineBucket,
    TimelineGranularity,
    TimelinePayload,
    TimelineSelection,
    TimelineStatusCounts,
    TimelineTimePolicy,
)

_T = TypeVar("_T")

TIMELINE_REVISION = "1"
"""Bump when bucket boundaries, labels or counting rules change."""

_NOMINAL = {
    "hour": timedelta(hours=1),
    "day": timedelta(days=1),
    "week": timedelta(days=7),
    "month": timedelta(days=30),
}
_MARGIN = timedelta(days=2)
"""Local times near the range ends can differ from UTC by more than a day (offsets up to
+-14 h, and a few zones have skipped a calendar day); candidates are taken with this margin."""
_SECOND = timedelta(seconds=1)


class TimezoneError(ValueError):
    """Not a usable IANA zone name."""


class TooManyBuckets(ValueError):
    """The range would need more than TIMELINE_BUCKETS_MAX buckets."""


def zone(name: str) -> zoneinfo.ZoneInfo:
    """The IANA zone `name`, or TimezoneError (no fixed-offset or local-file fallbacks)."""
    if not name or len(name) > 64 or name.startswith("/") or ".." in name:
        raise TimezoneError(name)
    try:
        return zoneinfo.ZoneInfo(name)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError, OSError):
        raise TimezoneError(name) from None


def tz_database_version() -> str | None:
    """The tz database release in use, when the installation records it."""
    try:  # the tzdata package, when installed, takes precedence over system files
        return str(importlib.import_module("tzdata").IANA_VERSION)
    except (ImportError, AttributeError):
        pass
    for root in zoneinfo.TZPATH:
        for name, prefix in (("+VERSION", ""), ("tzdata.zi", "# version ")):
            try:
                with (Path(root) / name).open(encoding="ascii") as fh:
                    line = fh.readline().strip()
            except (OSError, UnicodeDecodeError):
                continue
            if line.startswith(prefix) and line[len(prefix) :]:
                return line[len(prefix) :][:20]
    return None


# -- keys and labels ---------------------------------------------------------------------------

Key = tuple[object, ...]


def bucket_key(t: datetime, tz: zoneinfo.ZoneInfo, granularity: TimelineGranularity) -> Key:
    """The local unit an instant belongs to (with the offset for hours, so a repeated wall hour
    is two units)."""
    local = t.astimezone(tz)
    if granularity == "hour":
        return (
            local.replace(minute=0, second=0, microsecond=0, tzinfo=None, fold=0),
            local.utcoffset(),
        )
    d = local.date()
    if granularity == "day":
        return (d,)
    if granularity == "week":
        return (d - timedelta(days=d.weekday()),)
    return (d.year, d.month)


def _label(key: Key, granularity: TimelineGranularity) -> str:
    if granularity == "hour":
        wall = key[0]
        assert isinstance(wall, datetime)
        return wall.strftime("%Y-%m-%dT%H:00")
    if granularity in ("day", "week"):
        d = key[0]
        assert isinstance(d, date)
        return d.isoformat()
    return f"{key[0]:04d}-{key[1]:02d}"


def _offset_label(t: datetime, tz: zoneinfo.ZoneInfo) -> tuple[str, str]:
    local = t.astimezone(tz)
    off = local.utcoffset() or timedelta(0)
    total = int(off.total_seconds())
    sign = "-" if total < 0 else "+"
    h, rem = divmod(abs(total), 3600)
    m, s = divmod(rem, 60)
    text = f"{sign}{h:02d}:{m:02d}" + (f":{s:02d}" if s else "")
    return text, (local.tzname() or "")[:10]


# -- boundaries --------------------------------------------------------------------------------


def _unit_start(naive: datetime, granularity: TimelineGranularity) -> datetime:
    if granularity == "hour":
        return naive.replace(minute=0, second=0, microsecond=0)
    day = naive.replace(hour=0, minute=0, second=0, microsecond=0)
    if granularity == "day":
        return day
    if granularity == "week":
        return day - timedelta(days=day.weekday())
    return day.replace(day=1)


def _next_unit(naive: datetime, granularity: TimelineGranularity) -> datetime:
    if granularity == "month":
        return naive.replace(year=naive.year + naive.month // 12, month=naive.month % 12 + 1)
    return naive + _NOMINAL[granularity]


def _instants(naive: datetime, tz: zoneinfo.ZoneInfo) -> set[datetime]:
    """The instants at which local wall time reads `naive`: one, two (a repeated time), or
    none (a skipped time). For a skipped time the instant the clock jumps over it is used; it
    is also an offset transition, so it is a boundary in any case."""
    found: set[datetime] = set()
    for fold in (0, 1):
        t = naive.replace(tzinfo=tz, fold=fold).astimezone(UTC)
        if t.astimezone(tz).replace(tzinfo=None) == naive:
            found.add(t)
    if not found:
        found.add(naive.replace(tzinfo=tz, fold=0).astimezone(UTC))
    return found


def _transition(lo: datetime, hi: datetime, tz: zoneinfo.ZoneInfo) -> datetime:
    """First second in (lo, hi] whose offset differs from lo's (offset(hi) must differ)."""
    base = lo.astimezone(tz).utcoffset()
    while hi - lo > _SECOND:
        mid = lo + timedelta(seconds=((hi - lo) // _SECOND) // 2)
        if mid.astimezone(tz).utcoffset() == base:
            lo = mid
        else:
            hi = mid
    return hi


def _split_transitions(
    a: datetime, b: datetime, tz: zoneinfo.ZoneInfo, out: list[datetime]
) -> None:
    """Append every offset transition in (a, b) found by bisection on offset changes."""
    if b - a <= _SECOND:
        return
    last = b - _SECOND
    if a.astimezone(tz).utcoffset() == last.astimezone(tz).utcoffset():
        return
    t = _transition(a, last, tz)
    _split_transitions(a, t, tz, out)
    out.append(t)
    _split_transitions(t, b, tz, out)


@dataclass(frozen=True)
class Bin:
    start: datetime
    end: datetime
    key: Key
    clipped: bool


def bins(
    start: datetime,
    end: datetime,
    tz: zoneinfo.ZoneInfo,
    granularity: TimelineGranularity,
    limit: int = TIMELINE_BUCKETS_MAX,
) -> list[Bin]:
    """The local buckets covering `[start, end)` in order, clipped to the range. Raises
    TooManyBuckets past `limit` (checked before any large enumeration)."""
    start, end = start.astimezone(UTC), end.astimezone(UTC)
    if start >= end:
        return []
    if (end - start) / _NOMINAL[granularity] > 2 * limit + 4:
        raise TooManyBuckets
    lo = _unit_start(start.astimezone(tz).replace(tzinfo=None) - _MARGIN, granularity)
    hi = end.astimezone(tz).replace(tzinfo=None) + _MARGIN
    cuts: set[datetime] = {start, end}
    naive = lo
    while naive <= hi:
        cuts.update(t for t in _instants(naive, tz) if start < t < end)
        naive = _next_unit(naive, granularity)
    edges = sorted(cuts)
    full: list[datetime] = [edges[0]]
    for a, b in itertools.pairwise(edges):
        _split_transitions(a, b, tz, full)
        full.append(b)
    # Merge adjacent runs with the same key (a transition inside a day, or a skipped unit
    # start that fell inside a run).
    out: list[Bin] = []
    for a, b in itertools.pairwise(full):
        key = bucket_key(a, tz, granularity)
        if out and out[-1].key == key:
            out[-1] = Bin(out[-1].start, b, key, False)
        else:
            out.append(Bin(a, b, key, False))
        if len(out) > limit:
            raise TooManyBuckets
    tick = timedelta(microseconds=1)
    first = out[0]
    out[0] = Bin(
        first.start,
        first.end,
        first.key,
        bucket_key(start - tick, tz, granularity) == first.key,
    )
    last = out[-1]
    out[-1] = Bin(
        last.start,
        last.end,
        last.key,
        last.clipped or bucket_key(end, tz, granularity) == last.key,
    )
    return out


def unit_containing(t: datetime, tz: zoneinfo.ZoneInfo, granularity: TimelineGranularity) -> Bin:
    """The whole local bucket that contains instant `t`."""
    span = 3 * _NOMINAL[granularity] + _MARGIN
    found = bins(t - span, t + span, tz, granularity, limit=10_000)
    return next(b for b in found if b.start <= t < b.end)


# -- counting ----------------------------------------------------------------------------------


def _range(
    dated: Sequence[datetime],
    start: datetime | None,
    end: datetime | None,
    tz: zoneinfo.ZoneInfo,
    granularity: TimelineGranularity,
) -> tuple[datetime | None, datetime | None, Literal["requested", "data_extent", "mixed", "none"]]:
    """The counted range: the requested bounds, with a missing bound taken from the bucket of
    the first or last admitted record inside the other bound."""
    if start is not None and end is not None:
        return start, end, "requested"
    inside = [t for t in dated if (start is None or t >= start) and (end is None or t < end)]
    if not inside:
        return None, None, "none"
    lo = start if start is not None else unit_containing(min(inside), tz, granularity).start
    hi = end if end is not None else unit_containing(max(inside), tz, granularity).end
    return lo, hi, "mixed" if (start is not None or end is not None) else "data_extent"


def _between(sorted_times: Sequence[datetime], a: datetime, b: datetime) -> int:
    return bisect.bisect_left(sorted_times, b) - bisect.bisect_left(sorted_times, a)


def aggregate(
    events: Sequence[EvidenceEvent],
    *,
    timezone: str,
    granularity: TimelineGranularity,
    include_assumed: bool,
    start: datetime | None = None,
    end: datetime | None = None,
) -> TimelinePayload:
    """Bucket counts and time-status counts for events already limited to the source and
    account scope. `start`/`end` are aware instants (half-open); a missing bound is taken from
    the data. Raises TimezoneError or TooManyBuckets."""
    return aggregate_times(
        [e.timestamp for e in events],
        timezone=timezone,
        granularity=granularity,
        include_assumed=include_assumed,
        start=start,
        end=end,
    )


def aggregate_times(
    times: Sequence[Timestamp],
    *,
    timezone: str,
    granularity: TimelineGranularity,
    include_assumed: bool,
    start: datetime | None = None,
    end: datetime | None = None,
) -> TimelinePayload:
    """`aggregate` over the times of any records (RP11: messages and non-message artifacts
    alike, one time each)."""
    tz = zone(timezone)
    explicit = sorted(t.utc for t in times if t.status == "explicit" and t.utc is not None)
    assumed = sorted(t.utc for t in times if t.status == "assumed" and t.utc is not None)
    reasons = [t.reason for t in times if t.status == "unknown"]
    admitted = sorted(explicit + assumed) if include_assumed else explicit
    lo, hi, source = _range(admitted, start, end, tz, granularity)
    policy = TimelineTimePolicy.of(include_assumed)

    buckets: list[TimelineBucket] = []
    n_explicit_in = n_assumed_in = 0
    if lo is not None and hi is not None:
        for i, b in enumerate(bins(lo, hi, tz, granularity)):
            ne = _between(explicit, b.start, b.end)
            na = _between(assumed, b.start, b.end)
            off_start, abbr_start = _offset_label(b.start, tz)
            off_end, abbr_end = _offset_label(b.end - _SECOND, tz)
            buckets.append(
                TimelineBucket(
                    index=i,
                    start_utc=b.start,
                    end_utc=b.end,
                    local_label=_label(b.key, granularity),
                    utc_offset_start=off_start,
                    utc_offset_end=off_end,
                    zone_abbrev_start=abbr_start,
                    zone_abbrev_end=abbr_end,
                    duration_seconds=int((b.end - b.start).total_seconds()),
                    clipped=b.clipped,
                    count=ne + na if include_assumed else ne,
                    n_explicit=ne,
                    n_assumed=na,
                )
            )
        n_explicit_in = _between(explicit, lo, hi)
        n_assumed_in = _between(assumed, lo, hi)
    counts = TimelineStatusCounts(
        n_records=len(times),
        n_explicit_in_range=n_explicit_in,
        n_assumed_in_range=n_assumed_in,
        n_dated_outside_range=len(explicit) + len(assumed) - n_explicit_in - n_assumed_in,
        n_undated_missing=sum(r == "absent" for r in reasons),
        n_undated_invalid=sum(r == "unreadable" for r in reasons),
        n_counted=n_explicit_in + (n_assumed_in if include_assumed else 0),
    )
    return TimelinePayload(
        timezone=timezone,
        tz_database_version=tz_database_version(),
        granularity=granularity,
        range_start_utc=lo,
        range_end_utc=hi,
        range_source=source,
        time_policy=policy,
        buckets=tuple(buckets),
        status_counts=counts,
        range_selection=None
        if lo is None
        else TimelineSelection(
            kind="dated", start_utc=lo, end_utc=hi, include_assumed=include_assumed
        ),
        undated_selection=TimelineSelection(kind="undated"),
    )


def select(events: Sequence[EvidenceEvent], selection: TimelineSelection) -> list[EvidenceEvent]:
    """The records behind a selection (events already limited to the scope), in no particular
    order: callers sort them."""
    return select_by(events, selection, lambda e: e.timestamp)


def select_by(
    items: Sequence[_T], selection: TimelineSelection, time: Callable[[_T], Timestamp | None]
) -> list[_T]:
    """`select` over any records by their time (RP11). A record with no time at all (`None`: a
    native-only time with no calendar basis, or a time no reader reads) is undated."""
    if selection.kind == "undated":
        return [e for e in items if (t := time(e)) is None or t.status == "unknown"]
    lo, hi = selection.start_utc, selection.end_utc
    statuses = ("explicit", "assumed") if selection.include_assumed else ("explicit",)
    cell = selection.local_cell
    tz = None if cell is None else zone(cell.timezone)

    def in_cell(t: datetime) -> bool:
        if cell is None or tz is None:
            return True
        local = t.astimezone(tz)
        return (local.weekday(), local.hour) == (cell.weekday, cell.hour)

    out = []
    for e in items:
        t = time(e)
        if (
            t is not None
            and t.status in statuses
            and t.utc is not None
            and (lo is None or t.utc >= lo)
            and (hi is None or t.utc < hi)
            and in_cell(t.utc)
        ):
            out.append(e)
    return out
