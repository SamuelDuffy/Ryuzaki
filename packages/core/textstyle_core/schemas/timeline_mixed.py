"""Combined timeline contracts (review platform RP11): one timeline over every evidence type.

A combined timeline is an `AnalysisResult` (feature `timeline_counts_mixed`, class
`derived_measurement`) whose payload is a `MixedTimelinePayload`. It wraps the Phase 02
`TimelinePayload` unchanged, so every Phase 02 guarantee holds as is: half-open local buckets
in one IANA zone (a repeated DST hour is two buckets, a skipped one none), explicit times
counted, assumed times counted only under the time policy, a drilldown that lists exactly the
records behind a count.

What the wrapper adds:
- `kinds`: the evidence-type filter the counts were taken under (empty = every type).
- Records with no calendar basis: a device counter time (`native_only`) and an artifact whose
  reader reads no time (`not_read`). They are never in a bucket; with the `absent` and
  `unreadable` ones they make the undated list (`TimelineSelection(kind="undated")`).
- `lanes`: the same counts per evidence type, bucket by bucket (they add up to the buckets).

How a non-message artifact gets its time (explicit EXIF offset, assumed zoneless wall time,
native-only counter) is `textstyle_core.artifact_times`; its revision is in the payload.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .artifacts import ArtifactKind
from .evidence import AnalysisResult, _Frozen
from .timeline import TimelinePayload

MIXED_TIMELINE_PAYLOAD_VERSION: Literal["timeline-mixed-v1"] = "timeline-mixed-v1"
MIXED_TIMELINE_FEATURE = "timeline_counts_mixed"

MixedTimeStatus = Literal["explicit", "assumed", "native_only", "absent", "unreadable", "not_read"]
"""How one record's time is known (the artifact table's time status)."""


class MixedStatusCounts(_Frozen):
    """Every record in the scope (one evidence type, or all), by time status, once."""

    n_records: int = Field(ge=0)
    n_explicit_in_range: int = Field(ge=0)
    n_assumed_in_range: int = Field(ge=0)
    n_dated_outside_range: int = Field(ge=0)
    n_undated_missing: int = Field(ge=0)
    n_undated_invalid: int = Field(ge=0)
    n_native_only: int = Field(ge=0)
    """A device time as written with no calendar basis (a counter): never placed."""
    n_not_read: int = Field(ge=0)
    """The exhibit's reader reads no time for this kind (an unsupported file)."""
    n_counted: int = Field(ge=0)

    @model_validator(mode="after")
    def _check(self) -> MixedStatusCounts:
        parts = (
            self.n_explicit_in_range
            + self.n_assumed_in_range
            + self.n_dated_outside_range
            + self.n_undated_missing
            + self.n_undated_invalid
            + self.n_native_only
            + self.n_not_read
        )
        if parts != self.n_records:
            raise ValueError("status counts must partition the records in scope")
        if self.n_counted not in (
            self.n_explicit_in_range,
            self.n_explicit_in_range + self.n_assumed_in_range,
        ):
            raise ValueError("counted records do not match the in-range status counts")
        return self

    @property
    def n_undated(self) -> int:
        """The undated list: no UTC time, whatever the range."""
        return (
            self.n_undated_missing + self.n_undated_invalid + self.n_native_only + self.n_not_read
        )


class TimelineKindLane(_Frozen):
    """One evidence type's counts, bucket by bucket (`counts[i]` belongs to bucket `i`)."""

    kind: ArtifactKind
    counts: tuple[int, ...]
    """Records counted under the active time policy."""
    n_assumed: tuple[int, ...]
    """Records with an assumed time in the bucket, counted or not."""
    status_counts: MixedStatusCounts

    @model_validator(mode="after")
    def _check(self) -> TimelineKindLane:
        if len(self.counts) != len(self.n_assumed):
            raise ValueError("one count per bucket")
        if sum(self.counts) != self.status_counts.n_counted:
            raise ValueError("lane counts must add up to its counted records")
        return self


class MixedTimelinePayload(_Frozen):
    """The combined timeline feature's payload inside `AnalysisResult`."""

    payload_version: Literal["timeline-mixed-v1"] = MIXED_TIMELINE_PAYLOAD_VERSION
    kinds: tuple[ArtifactKind, ...]
    """The evidence-type filter (sorted); empty = every type."""
    artifact_time_revision: str = Field(min_length=1, max_length=20)
    timeline: TimelinePayload
    """The Phase 02 timeline over every record with a calendar time or an unknown one (the
    native-only and not-read records are counted below, not here)."""
    status_counts: MixedStatusCounts
    lanes: tuple[TimelineKindLane, ...]
    """One per evidence type with a record in scope, in the `ArtifactKind` order."""

    @model_validator(mode="after")
    def _check(self) -> MixedTimelinePayload:
        inner = self.timeline.status_counts
        total = self.status_counts
        if (
            inner.n_records + total.n_native_only + total.n_not_read != total.n_records
            or inner.n_explicit_in_range != total.n_explicit_in_range
            or inner.n_assumed_in_range != total.n_assumed_in_range
            or inner.n_dated_outside_range != total.n_dated_outside_range
            or inner.n_undated_missing != total.n_undated_missing
            or inner.n_undated_invalid != total.n_undated_invalid
            or inner.n_counted != total.n_counted
        ):
            raise ValueError("the combined counts must extend the timeline's counts")
        if list(self.kinds) != sorted(set(self.kinds)):
            raise ValueError("kinds are sorted and unique")
        n = len(self.timeline.buckets)
        if any(len(lane.counts) != n for lane in self.lanes):
            raise ValueError("every lane has one count per bucket")
        if len({lane.kind for lane in self.lanes}) != len(self.lanes):
            raise ValueError("one lane per kind")
        for i, b in enumerate(self.timeline.buckets):
            if sum(lane.counts[i] for lane in self.lanes) != b.count:
                raise ValueError("lanes must add up to each bucket")
            if sum(lane.n_assumed[i] for lane in self.lanes) != b.n_assumed:
                raise ValueError("lane assumed counts must add up to each bucket")
        if sum(lane.status_counts.n_records for lane in self.lanes) != total.n_records:
            raise ValueError("lanes must partition the records")
        return self


class MixedTimelineResult(AnalysisResult):
    """`AnalysisResult` with the combined timeline payload typed (same JSON and `result_id`)."""

    payload: MixedTimelinePayload  # type: ignore[assignment]
