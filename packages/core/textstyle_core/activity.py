"""Case activity measurements (roadmap Phase 02, handoff 3): weekday x local-hour heatmap,
before/after event windows and within-conversation turn latency.

Like `timeline`, these read `EvidenceEvent` metadata only (never text) and never guess a time.
Coverage is only what the request declares (`CoverageInterval`); without it, covered durations
and rates stay None. See `schemas/activity.py` for the semantics each payload states.
"""

from __future__ import annotations

import bisect
import itertools
import statistics
from collections import defaultdict
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from .schemas.activity import (
    LATENCY_CONVERSATIONS_MAX,
    LATENCY_TRANSITIONS_MAX,
    ConversationLatency,
    CoverageBasis,
    CoverageInterval,
    EventSourceComparison,
    EventWindow,
    EventWindowsPayload,
    HeatmapCell,
    HeatmapCoverageStatus,
    HeatmapPayload,
    LatencySkip,
    LatencySkipReason,
    LatencyTransition,
    LatencyWithheldReason,
    RateStatus,
    TurnLatencyPayload,
)
from .schemas.evidence import EvidenceEvent
from .schemas.timeline import (
    LocalCell,
    TimelineSelection,
    TimelineStatusCounts,
    TimelineTimePolicy,
)
from .timeline import _range, bins, tz_database_version, zone

ACTIVITY_REVISION = "1"
"""Bump when heatmap cells, window bounds, coverage or latency rules change."""

HEATMAP_HOURS_MAX = 3 * 366 * 24 + 48
"""Longest heatmap range, in local hours (about three years); a longer one is refused."""

# -- coverage -----------------------------------------------------------------------------------


def merge_coverage(intervals: Iterable[CoverageInterval]) -> tuple[CoverageInterval, ...]:
    """Declarations merged per exhibit (overlapping or touching intervals joined), sorted by
    exhibit id then start."""
    by_file: dict[str, list[tuple[datetime, datetime]]] = defaultdict(list)
    for c in intervals:
        by_file[c.file_id].append((c.start_utc, c.end_utc))
    out: list[CoverageInterval] = []
    for file_id in sorted(by_file):
        spans = sorted(by_file[file_id])
        merged: list[list[datetime]] = []
        for a, b in spans:
            if merged and a <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        out += [CoverageInterval(file_id=file_id, start_utc=a, end_utc=b) for a, b in merged]
    return tuple(out)


def declared_map(merged: Sequence[CoverageInterval]) -> dict[str, list[tuple[datetime, datetime]]]:
    out: dict[str, list[tuple[datetime, datetime]]] = defaultdict(list)
    for c in merged:
        out[c.file_id].append((c.start_utc, c.end_utc))
    return dict(out)


def covered_seconds(spans: Sequence[tuple[datetime, datetime]], a: datetime, b: datetime) -> int:
    """Seconds of `[a, b)` inside the merged spans."""
    total = timedelta(0)
    i = max(bisect.bisect_right(spans, (a, a)) - 1, 0)
    for s, e in spans[i:]:
        if s >= b:
            break
        lo, hi = max(s, a), min(e, b)
        if lo < hi:
            total += hi - lo
    return int(total.total_seconds())


def _within(spans: Sequence[tuple[datetime, datetime]], a: datetime, b: datetime) -> bool:
    """Whether one declared span covers every instant from `a` to `b` inclusive."""
    return any(s <= a and b < e for s, e in spans)


def _basis(merged: Sequence[CoverageInterval]) -> CoverageBasis:
    return "request_declared" if merged else "none_declared"


# -- helpers ------------------------------------------------------------------------------------


def _admitted(e: EvidenceEvent, include_assumed: bool) -> bool:
    status = e.timestamp.status
    return e.timestamp.utc is not None and (
        status == "explicit" or (include_assumed and status == "assumed")
    )


def _status_counts(
    events: Sequence[EvidenceEvent], lo: datetime | None, hi: datetime | None, include: bool
) -> TimelineStatusCounts:
    def inside(e: EvidenceEvent) -> bool:
        t = e.timestamp.utc
        return t is not None and lo is not None and hi is not None and lo <= t < hi

    n_exp = sum(e.timestamp.status == "explicit" and inside(e) for e in events)
    n_ass = sum(e.timestamp.status == "assumed" and inside(e) for e in events)
    n_dated = sum(e.timestamp.status != "unknown" for e in events)
    return TimelineStatusCounts(
        n_records=len(events),
        n_explicit_in_range=n_exp,
        n_assumed_in_range=n_ass,
        n_dated_outside_range=n_dated - n_exp - n_ass,
        n_undated_missing=sum(e.timestamp.reason == "absent" for e in events),
        n_undated_invalid=sum(e.timestamp.reason == "unreadable" for e in events),
        n_counted=n_exp + (n_ass if include else 0),
    )


def _local(t: datetime, tz_name: str) -> str:
    return t.astimezone(zone(tz_name)).isoformat()


# -- heatmap ------------------------------------------------------------------------------------


def heatmap(
    events: Sequence[EvidenceEvent],
    *,
    timezone: str,
    include_assumed: bool,
    source_ids: Collection[str],
    coverage: Sequence[CoverageInterval] = (),
    start: datetime | None = None,
    end: datetime | None = None,
) -> HeatmapPayload:
    """Weekday x local-hour counts for events already limited to the scope. `source_ids` are the
    exhibits in scope; covered time is given only when each has the same declaration. Raises
    TimezoneError, or TooManyBuckets past HEATMAP_HOURS_MAX hours."""
    tz = zone(timezone)
    merged = merge_coverage(coverage)
    spans = declared_map(merged)
    admitted = sorted(
        e.timestamp.utc for e in events if _admitted(e, include_assumed) and e.timestamp.utc
    )
    lo, hi, source = _range(admitted, start, end, tz, "hour")
    status: HeatmapCoverageStatus
    if not merged:
        status = "not_declared"
    elif (
        source_ids
        and all(f in spans for f in source_ids)
        and (len({tuple(spans[f]) for f in source_ids}) == 1)
    ):
        status = "declared_common"
    else:
        status = "differs_across_sources"
    common = spans[next(iter(source_ids))] if status == "declared_common" else None

    policy = TimelineTimePolicy.of(include_assumed)
    cells: list[HeatmapCell] = []
    if lo is not None and hi is not None:
        elapsed = [[0] * 24 for _ in range(7)]
        covered = [[0] * 24 for _ in range(7)]
        for b in bins(lo, hi, tz, "hour", limit=HEATMAP_HOURS_MAX):
            wall = b.key[0]
            assert isinstance(wall, datetime)
            d, h = wall.weekday(), wall.hour
            elapsed[d][h] += int((b.end - b.start).total_seconds())
            if common is not None:
                covered[d][h] += covered_seconds(common, b.start, b.end)
        n_exp = [[0] * 24 for _ in range(7)]
        n_ass = [[0] * 24 for _ in range(7)]
        for e in events:
            t = e.timestamp.utc
            if t is None or e.timestamp.status == "unknown" or not lo <= t < hi:
                continue
            local = t.astimezone(tz)
            grid = n_exp if e.timestamp.status == "explicit" else n_ass
            grid[local.weekday()][local.hour] += 1
        for d in range(7):
            for h in range(24):
                cells.append(
                    HeatmapCell(
                        weekday=d,
                        hour=h,
                        count=n_exp[d][h] + (n_ass[d][h] if include_assumed else 0),
                        n_explicit=n_exp[d][h],
                        n_assumed=n_ass[d][h],
                        elapsed_seconds=elapsed[d][h],
                        covered_seconds=covered[d][h] if common is not None else None,
                        selection=TimelineSelection(
                            kind="dated",
                            start_utc=lo,
                            end_utc=hi,
                            include_assumed=include_assumed,
                            local_cell=LocalCell(timezone=timezone, weekday=d, hour=h),
                        ),
                    )
                )
    return HeatmapPayload(
        timezone=timezone,
        tz_database_version=tz_database_version(),
        range_start_utc=lo,
        range_end_utc=hi,
        range_source=source,
        time_policy=policy,
        cells=tuple(cells),
        status_counts=_status_counts(events, lo, hi, include_assumed),
        coverage_basis=_basis(merged),
        coverage_status=status,
        declared_coverage=merged,
    )


# -- event windows ------------------------------------------------------------------------------


def event_windows(
    events: Sequence[EvidenceEvent],
    *,
    event: datetime,
    duration: timedelta,
    timezone: str,
    include_assumed: bool,
    source_ids: Sequence[str],
    coverage: Sequence[CoverageInterval] = (),
) -> EventWindowsPayload:
    """Counts in `[event - duration, event)` and `[event, event + duration)` for events already
    limited to the source and account scope, with a per-source rate comparison where both
    windows are fully covered by that source's declaration. Raises TimezoneError."""
    zone(timezone)
    merged = merge_coverage(coverage)
    spans = declared_map(merged)
    span_s = int(duration.total_seconds())
    bounds = {"before": (event - duration, event), "after": (event, event + duration)}

    def window_counts(side: str, file_id: str | None) -> tuple[int, int]:
        a, b = bounds[side]
        exp = ass = 0
        for e in events:
            t = e.timestamp.utc
            if t is None or not a <= t < b or (file_id is not None and e.ref.file_id != file_id):
                continue
            if e.timestamp.status == "explicit":
                exp += 1
            elif e.timestamp.status == "assumed":
                ass += 1
        return exp, ass

    windows: list[EventWindow] = []
    for side in ("before", "after"):
        a, b = bounds[side]
        exp, ass = window_counts(side, None)
        windows.append(
            EventWindow(
                side=side,
                start_utc=a,
                end_utc=b,
                start_local=_local(a, timezone),
                end_local=_local(b, timezone),
                count=exp + (ass if include_assumed else 0),
                n_explicit=exp,
                n_assumed=ass,
                selection=TimelineSelection(
                    kind="dated", start_utc=a, end_utc=b, include_assumed=include_assumed
                ),
            )
        )
    hours = span_s / 3600
    per_source: list[EventSourceComparison] = []
    for file_id in source_ids:
        counts = []
        for side in ("before", "after"):
            exp, ass = window_counts(side, file_id)
            counts.append(exp + (ass if include_assumed else 0))
        decl = spans.get(file_id)
        cov = (
            None
            if decl is None
            else [covered_seconds(decl, *bounds["before"]), covered_seconds(decl, *bounds["after"])]
        )
        rate: RateStatus
        if cov is None:
            rate = "coverage_not_declared"
        elif cov == [span_s, span_s]:
            rate = "compared"
        else:
            rate = "incomplete_coverage"
        before_r = counts[0] / hours if rate == "compared" else None
        after_r = counts[1] / hours if rate == "compared" else None
        per_source.append(
            EventSourceComparison(
                file_id=file_id,
                before_count=counts[0],
                after_count=counts[1],
                before_covered_seconds=None if cov is None else cov[0],
                after_covered_seconds=None if cov is None else cov[1],
                rate_status=rate,
                before_per_covered_hour=before_r,
                after_per_covered_hour=after_r,
                rate_difference_per_covered_hour=None
                if before_r is None or after_r is None
                else after_r - before_r,
            )
        )
    return EventWindowsPayload(
        event_utc=event,
        event_local=_local(event, timezone),
        timezone=timezone,
        tz_database_version=tz_database_version(),
        duration_seconds=span_s,
        time_policy=TimelineTimePolicy.of(include_assumed),
        windows=(windows[0], windows[1]),
        count_difference=windows[1].count - windows[0].count,
        sources=tuple(per_source),
        coverage_basis=_basis(merged),
        declared_coverage=merged,
    )


# -- turn latency -------------------------------------------------------------------------------


@dataclass(frozen=True)
class _LatencyRules:
    include_assumed: bool
    account_refs: Collection[str]
    start: datetime | None
    end: datetime | None

    def in_range(self, t: datetime) -> bool:
        return (self.start is None or t >= self.start) and (self.end is None or t < self.end)


def _withheld(rows: Sequence[EvidenceEvent], include_assumed: bool) -> LatencyWithheldReason | None:
    if any(e.timestamp.status == "unknown" for e in rows):
        return "undated_row"
    if not include_assumed and any(e.timestamp.status == "assumed" for e in rows):
        return "assumed_time_excluded"
    return None


def _conversation_latency(
    file_id: str,
    conv: str,
    rows: Sequence[EvidenceEvent],
    rules: _LatencyRules,
    decl: Sequence[tuple[datetime, datetime]] | None,
) -> ConversationLatency:
    withheld = _withheld(rows, rules.include_assumed)
    if withheld is not None:
        return ConversationLatency(
            conversation_ref=conv,
            file_id=file_id,
            n_records=len(rows),
            status="withheld",
            withheld_reason=withheld,
            n_transitions=0,
        )
    timed = [(e.timestamp.utc, e) for e in rows if e.timestamp.utc is not None]
    ordered = [e for _, e in sorted(timed, key=lambda p: (p[0], p[1].ref.row_index))]
    speakers_at: dict[datetime, set[str]] = defaultdict(set)
    for t, e in timed:
        speakers_at[t].add(e.account.account_ref)
    tied = {t for t, s in speakers_at.items() if len(s) > 1}
    measured: list[LatencyTransition] = []
    skipped: dict[LatencySkipReason, int] = defaultdict(int)
    others = 0
    for prev, nxt in itertools.pairwise(ordered):
        a, b = prev.timestamp.utc, nxt.timestamp.utc
        if prev.account.account_ref == nxt.account.account_ref or a is None or b is None:
            continue
        if a in tied or b in tied:
            skipped["timestamp_tie"] += 1
        elif not (rules.in_range(a) and rules.in_range(b)):
            skipped["outside_range"] += 1
        elif decl is not None and not _within(decl, a, b):
            skipped["coverage_gap"] += 1
        elif rules.account_refs and nxt.account.account_ref not in rules.account_refs:
            others += 1
        else:
            measured.append(
                LatencyTransition(
                    preceding=prev.ref,
                    opening=nxt.ref,
                    preceding_account_ref=prev.account.account_ref,
                    opening_account_ref=nxt.account.account_ref,
                    seconds=(b - a).total_seconds(),
                )
            )
    secs = [t.seconds for t in measured]
    return ConversationLatency(
        conversation_ref=conv,
        file_id=file_id,
        n_records=len(rows),
        status="measured",
        n_transitions=len(measured),
        median_seconds=statistics.median(secs) if secs else None,
        min_seconds=min(secs) if secs else None,
        max_seconds=max(secs) if secs else None,
        transitions=tuple(measured[:LATENCY_TRANSITIONS_MAX]),
        skipped=tuple(LatencySkip(reason=r, count=n) for r, n in sorted(skipped.items())),
        n_other_responders=others,
    )


def turn_latency(
    events: Sequence[EvidenceEvent],
    *,
    include_assumed: bool,
    account_refs: Collection[str] = (),
    coverage: Sequence[CoverageInterval] = (),
    start: datetime | None = None,
    end: datetime | None = None,
) -> TurnLatencyPayload:
    """Within-conversation change-of-speaker latency. `events` are every record of the
    exhibits in scope (NOT narrowed by account: runs are formed on all records); `account_refs`
    selects transitions by their opening account. A conversation is listed when it has a dated
    record in the range (any, without one) and a selected account (any, without a filter)."""
    merged = merge_coverage(coverage)
    spans = declared_map(merged)
    rules = _LatencyRules(include_assumed, account_refs, start, end)
    groups: dict[tuple[str, str], list[EvidenceEvent]] = defaultdict(list)
    n_without = 0
    for e in events:
        if e.conversation is None:
            n_without += 1
        else:
            groups[(e.ref.file_id, e.conversation.conversation_ref)].append(e)
    ranged = start is not None or end is not None
    out = [
        _conversation_latency(file_id, conv, rows, rules, spans.get(file_id))
        for (file_id, conv), rows in sorted(groups.items())
        if (
            not ranged
            or any(e.timestamp.utc is not None and rules.in_range(e.timestamp.utc) for e in rows)
        )
        and (not account_refs or any(e.account.account_ref in account_refs for e in rows))
    ]
    return TurnLatencyPayload(
        time_policy=TimelineTimePolicy.of(include_assumed),
        range_start_utc=start,
        range_end_utc=end,
        conversations=tuple(out[:LATENCY_CONVERSATIONS_MAX]),
        n_conversations=len(out),
        n_records_without_conversation=n_without,
        coverage_basis=_basis(merged),
        declared_coverage=merged,
    )
