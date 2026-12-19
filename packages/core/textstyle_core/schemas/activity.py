"""Case activity contracts (roadmap Phase 02, handoff 3): a weekday x local-hour heatmap, a
before/after event comparison and within-conversation turn latency. Descriptive measurements
only; every result is an `AnalysisResult` with `observation_class="derived_measurement"`.

Coverage (when a source was recording) is never inferred. No importer records it, and first and
last observed messages are bounds, not exposure. The request can declare covered UTC intervals
per exhibit (`coverage_basis="request_declared"`, an examiner statement carried with the
result). Without a declaration, covered durations and rates are None with a stated reason.
Exposure is never pooled across sources whose declared coverage differs.
"""

from __future__ import annotations

import itertools
from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .evidence import EVIDENCE_FILE_ID_PATTERN, AnalysisResult, MessageRef, _aware_utc, _Frozen
from .timeline import TimelineSelection, TimelineStatusCounts, TimelineTimePolicy

HEATMAP_FEATURE = "activity_heatmap"
EVENT_WINDOWS_FEATURE = "event_windows"
TURN_LATENCY_FEATURE = "turn_latency"

LATENCY_TRANSITIONS_MAX = 50
"""Transitions listed per conversation; the summary statistics use all of them."""
LATENCY_CONVERSATIONS_MAX = 500
"""Conversations listed per result; `n_conversations` counts all of them."""

CoverageBasis = Literal["none_declared", "request_declared"]


class CoverageInterval(_Frozen):
    """A half-open UTC interval during which an exhibit is declared to have been recording."""

    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    start_utc: datetime
    end_utc: datetime

    _utc = field_validator("start_utc", "end_utc")(_aware_utc)

    @model_validator(mode="after")
    def _check(self) -> CoverageInterval:
        if self.start_utc >= self.end_utc:
            raise ValueError("a coverage interval starts before it ends")
        return self


def _check_declared(basis: CoverageBasis, declared: tuple[CoverageInterval, ...]) -> None:
    if (basis == "none_declared") != (not declared):
        raise ValueError("declared coverage needs the request_declared basis, and only then")
    for a, b in itertools.pairwise(declared):
        if (a.file_id, a.start_utc) > (b.file_id, b.start_utc) or (
            a.file_id == b.file_id and a.end_utc >= b.start_utc
        ):
            raise ValueError("declared coverage is merged and sorted per exhibit")


# -- heatmap ------------------------------------------------------------------------------------

HeatmapCoverageStatus = Literal["not_declared", "declared_common", "differs_across_sources"]


class HeatmapCell(_Frozen):
    """Records whose local time falls in this weekday and wall hour, over the range."""

    weekday: int = Field(ge=0, le=6)
    """Monday = 0."""
    hour: int = Field(ge=0, le=23)
    count: int = Field(ge=0)
    n_explicit: int = Field(ge=0)
    n_assumed: int = Field(ge=0)
    """Records with an assumed time in the cell, counted or not."""
    elapsed_seconds: int = Field(ge=0)
    """Time in the range that reads as this weekday and hour on the local clock. A repeated hour
    adds both instances, a skipped hour adds nothing. Elapsed time, not coverage."""
    covered_seconds: int | None = Field(default=None, ge=0)
    """Of that time, how much every selected source was declared to be recording. None unless
    all selected sources share one declaration (`coverage_status="declared_common"`)."""
    selection: TimelineSelection
    """The records behind `count`: the range's dated selection narrowed to this cell."""

    @model_validator(mode="after")
    def _check(self) -> HeatmapCell:
        if self.count not in (self.n_explicit, self.n_explicit + self.n_assumed):
            raise ValueError("count is the explicit records, plus the assumed ones if included")
        if self.covered_seconds is not None and self.covered_seconds > self.elapsed_seconds:
            raise ValueError("covered time cannot exceed elapsed time")
        cell = self.selection.local_cell
        if cell is None or (cell.weekday, cell.hour) != (self.weekday, self.hour):
            raise ValueError("a cell's selection names the cell")
        return self


class HeatmapPayload(_Frozen):
    payload_version: Literal["heatmap-v1"] = "heatmap-v1"
    timezone: str = Field(min_length=1, max_length=64)
    tz_database_version: str | None = Field(default=None, max_length=20)
    range_start_utc: datetime | None
    range_end_utc: datetime | None
    range_source: Literal["requested", "data_extent", "mixed", "none"]
    time_policy: TimelineTimePolicy
    count_unit: Literal["parsed_record"] = "parsed_record"
    duplicate_policy: Literal["each_ref_counted"] = "each_ref_counted"
    cells: tuple[HeatmapCell, ...]
    """All 168 cells, Monday 00 first, when there is a range; none otherwise."""
    status_counts: TimelineStatusCounts
    coverage_basis: CoverageBasis
    coverage_status: HeatmapCoverageStatus
    declared_coverage: tuple[CoverageInterval, ...] = ()

    _utc = field_validator("range_start_utc", "range_end_utc")(_aware_utc)

    @model_validator(mode="after")
    def _check(self) -> HeatmapPayload:
        _check_declared(self.coverage_basis, self.declared_coverage)
        if (self.range_start_utc is None) != (self.range_end_utc is None):
            raise ValueError("a range has both bounds or none")
        expected = [(d, h) for d in range(7) for h in range(24)]
        if self.range_start_utc is None:
            if self.cells:
                raise ValueError("no range has no cells")
        elif [(c.weekday, c.hour) for c in self.cells] != expected:
            raise ValueError("a heatmap lists every weekday and hour once, in order")
        if sum(c.count for c in self.cells) != self.status_counts.n_counted:
            raise ValueError("cell counts must add up to n_counted")
        common = self.coverage_status == "declared_common"
        if any((c.covered_seconds is not None) != common for c in self.cells):
            raise ValueError("covered time is given exactly when coverage is common")
        if (self.coverage_status == "not_declared") != (self.coverage_basis == "none_declared"):
            raise ValueError("coverage status must follow the basis")
        return self


class HeatmapResult(AnalysisResult):
    payload: HeatmapPayload  # type: ignore[assignment]


# -- event comparison ---------------------------------------------------------------------------

RateStatus = Literal["compared", "coverage_not_declared", "incomplete_coverage"]


class EventWindow(_Frozen):
    """`[event - duration, event)` (before) or `[event, event + duration)` (after), elapsed."""

    side: Literal["before", "after"]
    start_utc: datetime
    end_utc: datetime
    start_local: str = Field(max_length=40)
    end_local: str = Field(max_length=40)
    """The bounds on the display zone's clock, with their offsets (ISO 8601)."""
    count: int = Field(ge=0)
    n_explicit: int = Field(ge=0)
    n_assumed: int = Field(ge=0)
    selection: TimelineSelection

    _utc = field_validator("start_utc", "end_utc")(_aware_utc)


class EventSourceComparison(_Frozen):
    """One exhibit's counts in both windows, and a rate comparison only where both windows are
    completely covered under the same declaration and time policy."""

    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    before_count: int = Field(ge=0)
    after_count: int = Field(ge=0)
    before_covered_seconds: int | None = Field(default=None, ge=0)
    after_covered_seconds: int | None = Field(default=None, ge=0)
    rate_status: RateStatus
    before_per_covered_hour: float | None = None
    after_per_covered_hour: float | None = None
    rate_difference_per_covered_hour: float | None = None
    """after minus before; None unless `rate_status="compared"`."""

    @model_validator(mode="after")
    def _check(self) -> EventSourceComparison:
        rates = (
            self.before_per_covered_hour,
            self.after_per_covered_hour,
            self.rate_difference_per_covered_hour,
        )
        if (self.rate_status == "compared") != all(r is not None for r in rates):
            raise ValueError("rates are given exactly when compared")
        if any(r is not None for r in rates) and self.rate_status != "compared":
            raise ValueError("rates are given exactly when compared")
        declared = self.before_covered_seconds is not None
        if declared != (self.after_covered_seconds is not None) or declared == (
            self.rate_status == "coverage_not_declared"
        ):
            raise ValueError("covered durations are given exactly when coverage is declared")
        return self


class EventWindowsPayload(_Frozen):
    payload_version: Literal["event-windows-v1"] = "event-windows-v1"
    event_utc: datetime
    event_local: str = Field(max_length=40)
    timezone: str = Field(min_length=1, max_length=64)
    tz_database_version: str | None = Field(default=None, max_length=20)
    duration_seconds: int = Field(gt=0)
    time_policy: TimelineTimePolicy
    count_unit: Literal["parsed_record"] = "parsed_record"
    windows: tuple[EventWindow, EventWindow]
    count_difference: int
    """after count minus before count, over all selected sources."""
    sources: tuple[EventSourceComparison, ...]
    coverage_basis: CoverageBasis
    declared_coverage: tuple[CoverageInterval, ...] = ()
    event_label_is_annotation: Literal[True] = True
    """The event is the examiner's annotation; a difference in counts does not establish that
    the event caused it."""

    _utc = field_validator("event_utc")(_aware_utc)

    @model_validator(mode="after")
    def _check(self) -> EventWindowsPayload:
        _check_declared(self.coverage_basis, self.declared_coverage)
        before, after = self.windows
        if (before.side, after.side) != ("before", "after"):
            raise ValueError("windows are before, then after")
        if before.end_utc != self.event_utc or after.start_utc != self.event_utc:
            raise ValueError("the windows meet at the event")
        span = self.duration_seconds
        if int((before.end_utc - before.start_utc).total_seconds()) != span or (
            int((after.end_utc - after.start_utc).total_seconds()) != span
        ):
            raise ValueError("both windows last the duration")
        if self.count_difference != after.count - before.count:
            raise ValueError("the difference is after minus before")
        if sum(s.before_count for s in self.sources) != before.count or (
            sum(s.after_count for s in self.sources) != after.count
        ):
            raise ValueError("per-source counts add up to the window counts")
        return self


class EventWindowsResult(AnalysisResult):
    payload: EventWindowsPayload  # type: ignore[assignment]


# -- turn latency -------------------------------------------------------------------------------

LatencySkipReason = Literal["timestamp_tie", "outside_range", "coverage_gap"]
LatencyWithheldReason = Literal["undated_row", "assumed_time_excluded"]


class LatencyTransition(_Frozen):
    """The last record of one speaker's run and the first record of the next speaker's run."""

    preceding: MessageRef
    opening: MessageRef
    preceding_account_ref: str
    opening_account_ref: str
    seconds: float = Field(gt=0)


class LatencySkip(_Frozen):
    reason: LatencySkipReason
    count: int = Field(gt=0)


class ConversationLatency(_Frozen):
    conversation_ref: str
    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    n_records: int = Field(ge=0)
    status: Literal["measured", "withheld"]
    withheld_reason: LatencyWithheldReason | None = None
    n_transitions: int = Field(ge=0)
    median_seconds: float | None = None
    min_seconds: float | None = None
    max_seconds: float | None = None
    transitions: tuple[LatencyTransition, ...] = Field(
        default=(), max_length=LATENCY_TRANSITIONS_MAX
    )
    """The first transitions in conversation order (all of them up to the cap)."""
    skipped: tuple[LatencySkip, ...] = ()
    n_other_responders: int = Field(default=0, ge=0)
    """Measurable transitions whose opening account is not in the account filter."""

    @model_validator(mode="after")
    def _check(self) -> ConversationLatency:
        if (self.status == "withheld") != (self.withheld_reason is not None):
            raise ValueError("a withheld conversation says why, and only then")
        stats = (self.median_seconds, self.min_seconds, self.max_seconds)
        if (self.n_transitions > 0) != all(x is not None for x in stats) or (
            self.n_transitions == 0 and any(x is not None for x in stats)
        ):
            raise ValueError("statistics are given exactly when transitions were measured")
        if len(self.transitions) != min(self.n_transitions, LATENCY_TRANSITIONS_MAX):
            raise ValueError("transitions are listed up to the cap")
        if self.status == "withheld" and (self.n_transitions or self.skipped):
            raise ValueError("a withheld conversation measures nothing")
        return self


class TurnLatencyPayload(_Frozen):
    payload_version: Literal["turn-latency-v1"] = "turn-latency-v1"
    time_policy: TimelineTimePolicy
    range_start_utc: datetime | None = None
    range_end_utc: datetime | None = None
    run_rule: Literal["same_account_runs_on_all_admitted_records"] = (
        "same_account_runs_on_all_admitted_records"
    )
    """Runs are formed on every record of the conversation, whatever the account filter."""
    order_rule: Literal["utc_then_source_row"] = "utc_then_source_row"
    tie_rule: Literal["mixed_speaker_tie_is_ambiguous"] = "mixed_speaker_tie_is_ambiguous"
    undated_rule: Literal["withhold_conversation"] = "withhold_conversation"
    """No importer guarantees chronological row order, so a row that cannot be placed in time
    withholds latency for its whole conversation."""
    endpoint_filter: Literal["opening_account"] = "opening_account"
    """The account filter keeps transitions opened by a selected account; it never creates
    adjacency."""
    measures: Literal["change_of_speaker"] = "change_of_speaker"
    """A latency is the time to a change of speaker. In a group it can join unrelated turns."""
    conversations: tuple[ConversationLatency, ...] = Field(max_length=LATENCY_CONVERSATIONS_MAX)
    n_conversations: int = Field(ge=0)
    n_records_without_conversation: int = Field(ge=0)
    coverage_basis: CoverageBasis
    declared_coverage: tuple[CoverageInterval, ...] = ()

    _utc = field_validator("range_start_utc", "range_end_utc")(_aware_utc)

    @model_validator(mode="after")
    def _check(self) -> TurnLatencyPayload:
        _check_declared(self.coverage_basis, self.declared_coverage)
        if len(self.conversations) != min(self.n_conversations, LATENCY_CONVERSATIONS_MAX):
            raise ValueError("conversations are listed up to the cap")
        return self


class TurnLatencyResult(AnalysisResult):
    payload: TurnLatencyPayload  # type: ignore[assignment]
