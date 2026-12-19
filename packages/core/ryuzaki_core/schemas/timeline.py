"""Case timeline contracts (roadmap Phase 02, handoff 1): bucket counts and their drilldowns.

A timeline is an `AnalysisResult` (feature `timeline_counts`, class `derived_measurement`)
whose payload is a `TimelinePayload`. `TimelineResult` is that envelope with the payload typed;
it serializes exactly like the generic envelope and has the same `result_id`.

Semantics (descriptive counts only, no inference):
- Each admitted parsed record is counted once per `MessageRef`. A copied message in two
  exhibits is two observations (the foundation establishes no shared event identity).
- Buckets are half-open UTC instant ranges `[start_utc, end_utc)` whose edges are local
  calendar boundaries in one IANA zone. A repeated local hour (DST fall-back) is two buckets
  with the same `local_label` and distinct UTC bounds and offsets; a skipped local hour has no
  bucket. The first and last bucket are clipped to the requested range (`clipped`).
- Explicit times are counted. Assumed times (a zoneless time read as UTC) are counted only
  when `time_policy.include_assumed` is set, and are reported per bucket either way. Unknown
  times are never placed in a bucket: they are the undated list, split into missing and
  invalid.
- A drilldown (`TimelineSelection`) lists exactly the records behind a count: a bucket's
  records are the `dated` selection over that bucket's UTC bounds with the same policy and
  scope, in the same snapshot.
"""

from __future__ import annotations

import itertools
from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .evidence import AnalysisResult, _aware_utc, _Frozen

TIMELINE_PAYLOAD_VERSION: Literal["timeline-v1"] = "timeline-v1"
TIMELINE_FEATURE = "timeline_counts"
TIMELINE_BUCKETS_MAX = 400
"""Most buckets one timeline returns; a larger request is refused with a narrower-scope hint."""

TimelineGranularity = Literal["hour", "day", "week", "month"]
"""Local calendar units. A week starts on Monday at local midnight."""
TimelineTimeLabel = Literal["explicit_only", "explicit_and_assumed"]
TimelineSelectionKind = Literal["dated", "undated"]


class TimelineTimePolicy(_Frozen):
    """Which dated records are counted. Shown beside every histogram, table and export."""

    include_assumed: bool = False
    label: TimelineTimeLabel = "explicit_only"

    @model_validator(mode="after")
    def _check(self) -> TimelineTimePolicy:
        expected = "explicit_and_assumed" if self.include_assumed else "explicit_only"
        if self.label != expected:
            raise ValueError("the policy label must match include_assumed")
        return self

    @classmethod
    def of(cls, include_assumed: bool) -> TimelineTimePolicy:
        return cls(
            include_assumed=include_assumed,
            label="explicit_and_assumed" if include_assumed else "explicit_only",
        )


class LocalCell(_Frozen):
    """A weekday x local wall-hour cell in one IANA zone (Monday = 0). A repeated hour (DST
    fall-back) holds the records of both of its instances; a skipped hour holds none."""

    timezone: str = Field(min_length=1, max_length=64)
    weekday: int = Field(ge=0, le=6)
    hour: int = Field(ge=0, le=23)


class TimelineSelection(_Frozen):
    """The records behind one count, inside the result's scope and snapshot. `dated`: records
    whose time is in `[start_utc, end_utc)` (None = unbounded) and admitted by the time policy.
    `undated`: records with an unknown time, whatever the range."""

    kind: TimelineSelectionKind
    start_utc: datetime | None = None
    end_utc: datetime | None = None
    include_assumed: bool = False
    local_cell: LocalCell | None = None
    """Handoff 3: a dated selection narrowed to one weekday x local hour heatmap cell."""

    _utc = field_validator("start_utc", "end_utc")(_aware_utc)

    @model_validator(mode="after")
    def _check(self) -> TimelineSelection:
        if self.kind == "undated" and (
            self.start_utc is not None
            or self.end_utc is not None
            or self.include_assumed
            or self.local_cell is not None
        ):
            raise ValueError("the undated list has no range, time policy or local cell")
        if (
            self.start_utc is not None
            and self.end_utc is not None
            and self.start_utc >= self.end_utc
        ):
            raise ValueError("start must be before end")
        return self


class TimelineBucket(_Frozen):
    """One local calendar bucket as a half-open UTC instant range."""

    index: int = Field(ge=0)
    start_utc: datetime
    end_utc: datetime
    local_label: str = Field(min_length=1, max_length=20)
    """The local unit: `2025-11-02T01:00` (hour), `2025-11-02` (day), the Monday date (week),
    `2025-11` (month). Two buckets can share a label (a repeated hour); their bounds differ."""
    utc_offset_start: str = Field(pattern=r"^[+-]\d{2}:\d{2}(:\d{2})?$")
    utc_offset_end: str = Field(pattern=r"^[+-]\d{2}:\d{2}(:\d{2})?$")
    """The zone's offset at the first and the last instant of the bucket."""
    zone_abbrev_start: str = Field(max_length=10)
    zone_abbrev_end: str = Field(max_length=10)
    duration_seconds: int = Field(gt=0)
    """Elapsed length of the bucket (a 23- or 25-hour day is reported as such). It is not a
    coverage claim: no source declares when it was recording."""
    clipped: bool
    """The local unit extends beyond the requested range, so only part of it is counted."""
    count: int = Field(ge=0)
    """Records counted under the active time policy: `n_explicit` plus `n_assumed` when assumed
    times are included."""
    n_explicit: int = Field(ge=0)
    n_assumed: int = Field(ge=0)
    """Records with an assumed time in the bucket, counted or not."""

    _utc = field_validator("start_utc", "end_utc")(_aware_utc)

    @model_validator(mode="after")
    def _check(self) -> TimelineBucket:
        if self.start_utc >= self.end_utc:
            raise ValueError("a bucket starts before it ends")
        if self.duration_seconds != int((self.end_utc - self.start_utc).total_seconds()):
            raise ValueError("duration does not match the bounds")
        if self.count not in (self.n_explicit, self.n_explicit + self.n_assumed):
            raise ValueError("count is the explicit records, plus the assumed ones if included")
        return self


class TimelineStatusCounts(_Frozen):
    """Every record in the source/account scope, by time status, once. The undated counts do
    not depend on the date range."""

    n_records: int = Field(ge=0)
    n_explicit_in_range: int = Field(ge=0)
    n_assumed_in_range: int = Field(ge=0)
    n_dated_outside_range: int = Field(ge=0)
    """Explicit or assumed records outside the range (or outside every bucket)."""
    n_undated_missing: int = Field(ge=0)
    """The source has no time for the record (`absent`)."""
    n_undated_invalid: int = Field(ge=0)
    """The source has a time that could not be read (`unreadable`)."""
    n_counted: int = Field(ge=0)
    """Sum of bucket counts under the active policy."""

    @model_validator(mode="after")
    def _check(self) -> TimelineStatusCounts:
        parts = (
            self.n_explicit_in_range
            + self.n_assumed_in_range
            + self.n_dated_outside_range
            + self.n_undated_missing
            + self.n_undated_invalid
        )
        if parts != self.n_records:
            raise ValueError("status counts must partition the records in scope")
        if self.n_counted not in (
            self.n_explicit_in_range,
            self.n_explicit_in_range + self.n_assumed_in_range,
        ):
            raise ValueError("counted records do not match the in-range status counts")
        return self


class TimelinePayload(_Frozen):
    """The timeline feature's payload inside `AnalysisResult`."""

    payload_version: Literal["timeline-v1"] = TIMELINE_PAYLOAD_VERSION
    timezone: str = Field(min_length=1, max_length=64)
    """The IANA zone the local calendar boundaries are taken in."""
    tz_database_version: str | None = Field(default=None, max_length=20)
    """The tz database release the boundaries were computed with; None = not discoverable."""
    granularity: TimelineGranularity
    range_start_utc: datetime | None
    range_end_utc: datetime | None
    """The counted range. None when no dated record is admitted and no range was requested."""
    range_source: Literal["requested", "data_extent", "mixed", "none"]
    """`data_extent`: a missing bound was taken from the first or last admitted record's
    bucket; `mixed`: one bound requested, one from the data."""
    time_policy: TimelineTimePolicy
    count_unit: Literal["parsed_record"] = "parsed_record"
    duplicate_policy: Literal["each_ref_counted"] = "each_ref_counted"
    """Each record ref counts once; repeated content in two exhibits stays two records."""
    buckets: tuple[TimelineBucket, ...] = Field(max_length=TIMELINE_BUCKETS_MAX)
    status_counts: TimelineStatusCounts
    range_selection: TimelineSelection | None
    """The records behind `n_counted` (None when there is no range)."""
    undated_selection: TimelineSelection
    """The undated list (`n_undated_missing + n_undated_invalid` records)."""

    _utc = field_validator("range_start_utc", "range_end_utc")(_aware_utc)

    @model_validator(mode="after")
    def _check(self) -> TimelinePayload:
        if (self.range_start_utc is None) != (self.range_end_utc is None):
            raise ValueError("a range has both bounds or none")
        if (self.range_start_utc is None) != (self.range_selection is None):
            raise ValueError("a range has a selection and no range has none")
        if self.buckets:
            if [b.index for b in self.buckets] != list(range(len(self.buckets))):
                raise ValueError("buckets are indexed in order")
            if self.buckets[0].start_utc != self.range_start_utc or (
                self.buckets[-1].end_utc != self.range_end_utc
            ):
                raise ValueError("buckets cover the range exactly")
            for a, b in itertools.pairwise(self.buckets):
                if a.end_utc != b.start_utc:
                    raise ValueError("buckets are contiguous")
        elif self.range_start_utc is not None:
            raise ValueError("a range has buckets")
        if sum(b.count for b in self.buckets) != self.status_counts.n_counted:
            raise ValueError("bucket counts must add up to n_counted")
        return self


class TimelineResult(AnalysisResult):
    """`AnalysisResult` with the timeline payload typed (same JSON and `result_id`)."""

    payload: TimelinePayload  # type: ignore[assignment]
