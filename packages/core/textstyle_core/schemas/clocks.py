"""Device-record evidence and cross-device clock reconciliation contracts (BT01, experimental).

A device record is one row of a table or stream exported by a device (a CCTV recorder's event
log, an alarm recorder's audio-event log, a door controller's access log). It extends the
Phase 01 ref pattern without touching messages or authorship: a `DeviceRecordRef` names one
record of one exact exhibit revision by its source row and its native clock reading exactly as
written. Nothing here is a message, and no record carries message text.

Future locators (documented, not implemented): a video frame would be a stream index plus a
presentation timestamp in its time base (BT02); an audio span would be a stream index plus a
half-open sample range (BT03). Both would be further ref kinds beside `DeviceRecordRef`.

Clock reconciliation (`clock_reconciliation`, class `derived_measurement`) maps each stream
segment's native clock onto one declared reference clock (a segment of one exhibit, read as
written; it is not UTC and is not verified). The examiner declares every anchor (matched
records of one shared event with a declared uncertainty) and every reset; nothing is matched or
detected automatically. Intervals cover every offset-only clock map compatible with the
anchors, and an order is stated only when it holds for every such map.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .evidence import (
    DIGEST_ID_PATTERN,
    EVIDENCE_CASE_ID_PATTERN,
    EVIDENCE_FILE_ID_PATTERN,
    SHA256_PATTERN,
    AnalysisResult,
    _Frozen,
)

CLOCKS_PAYLOAD_VERSION: Literal["clocks-v1"] = "clocks-v1"
CLOCKS_FEATURE = "clock_reconciliation"
DEVICE_LOG_IMPORTER = "device_log_csv"
ANCHOR_ID_PATTERN = r"^[A-Za-z0-9_.-]{1,40}$"
"""Examiner anchor names; never ':' so they cannot collide with internal target keys."""
NATIVE_TIME_MAX = 64
CLOCK_TARGETS_MAX = 20
CLOCK_ANCHORS_MAX = 50
CLOCK_RESETS_MAX = 20

DeviceKind = Literal["video_event_log", "audio_event_log", "access_control_log", "other_device_log"]
NativeTimeFormat = Literal["iso_local", "dmy_local", "seconds"]
"""How the native time column is written: `iso_local` `YYYY-MM-DD HH:MM:SS[.f]` (or `T`),
`dmy_local` `DD/MM/YYYY HH:MM:SS[.f]`, `seconds` a decimal seconds counter. Local and counter
readings are the device's own clock as written: no zone is assumed or applied."""
Rounding = Literal["nearest", "floor"]
"""How the device quantizes its clock: `nearest` (a reading is within half the resolution of
the clock value) or `floor` (truncated: the clock value is in `[reading, reading + res)`)."""
NativeTimeStatus = Literal["read", "unreadable", "absent"]


class DeviceLogDeclaration(_Frozen):
    """The examiner's reading of one device-log CSV: which header columns hold the native time,
    the optional native record id and event label, how the time is written and quantized."""

    device_kind: DeviceKind
    time_column: str = Field(min_length=1, max_length=200)
    record_id_column: str | None = Field(default=None, min_length=1, max_length=200)
    label_column: str | None = Field(default=None, min_length=1, max_length=200)
    time_format: NativeTimeFormat
    resolution_s: float = Field(gt=0, le=3600)
    rounding: Rounding

    @model_validator(mode="after")
    def _distinct(self) -> DeviceLogDeclaration:
        named = [c for c in (self.time_column, self.record_id_column, self.label_column) if c]
        if len(named) != len(set(named)):
            raise ValueError("each declared column is a different column")
        return self


class DeviceRecordRef(_Frozen):
    """One record of one exact device-log revision: its source row (the 1-based line of the
    original file where the record starts; the header is line 1), its native record id when
    the log has one, and its native clock reading exactly as written (the CSV cell, unquoted,
    otherwise unchanged). Resolves only in its own case, against those bytes and that
    declaration (`parse_revision`).

    Kept deliberately small (exhibit, content revision, row or native id, native value) so a
    later generic typed source locator can absorb it as its "record" kind."""

    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    file_sha256: str = Field(pattern=SHA256_PATTERN)
    parse_revision: str = Field(pattern=DIGEST_ID_PATTERN)
    record_index: int = Field(ge=0, le=10_000_000)
    """The reader's 0-based record ordinal in this revision (blank lines are not records)."""
    source_row: int = Field(ge=2, le=10_000_000)
    native_record_id: str | None = Field(default=None, max_length=300)
    native_time: str = Field(max_length=NATIVE_TIME_MAX)


class DeviceRecord(_Frozen):
    """A device record as metadata. `native_seconds` is the written reading on the device's own
    scale (seconds since 2000-01-01 00:00 as written for local formats, the counter value for
    `seconds`); it is never converted to UTC. The label is case data, never logged."""

    ref: DeviceRecordRef
    label: str | None = Field(default=None, max_length=300)
    native_time_status: NativeTimeStatus
    native_seconds: float | None = None

    @model_validator(mode="after")
    def _check(self) -> DeviceRecord:
        if (self.native_time_status == "read") != (self.native_seconds is not None):
            raise ValueError("only a read native time has a value")
        return self


# -- examiner declarations --------------------------------------------------------------------


class ClockAnchorDeclaration(_Frozen):
    """One shared event the examiner matched by hand: its records (exactly one on the reference
    clock, the others on the clocks it constrains) and how far apart, in seconds, the matched
    records' true times may be. `held_out` anchors are never fitted; they are placed from the
    fitted anchors and checked against their reference record."""

    anchor_id: str = Field(pattern=ANCHOR_ID_PATTERN)
    records: tuple[DeviceRecordRef, ...] = Field(min_length=2, max_length=10)
    uncertainty_s: float = Field(ge=0, le=3600)
    role: Literal["fit", "held_out"] = "fit"


class ClockResetDeclaration(_Frozen):
    """The examiner's statement that a stream's clock restarted: the record at
    `first_source_row` and every later record are on a new clock segment."""

    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    first_source_row: int = Field(ge=2, le=10_000_000)


# -- result payload ---------------------------------------------------------------------------

FitStatus = Literal[
    "bounded",
    "insufficient_anchors",
    "inconsistent_anchors",
    "ambiguous_anchors",
    "solver_unavailable",
]
"""Port of the research proof's statuses: `insufficient_anchors` (fewer than two anchors on the
segment), `inconsistent_anchors` (no clock map fits every anchor), `ambiguous_anchors` (one
anchor id names two readings on the segment: duplicate ids or two matched records)."""
SegmentStatus = Literal[
    "reference",
    "bounded",
    "insufficient_anchors",
    "inconsistent_anchors",
    "ambiguous_anchors",
    "solver_unavailable",
]
PlacementStatus = Literal[
    "reference",
    "bounded",
    "insufficient_anchors",
    "inconsistent_anchors",
    "ambiguous_anchors",
    "solver_unavailable",
    "time_unreadable",
]
OrderRelation = Literal["before", "after", "ambiguous", "unavailable"]
HeldOutStatus = Literal["consistent", "inconsistent", "unavailable"]


class ClockInterval(_Frozen):
    """A closed interval on the reference clock, in its seconds and as text in the reference
    stream's own format. The text is rounded outward to the millisecond (or kept exact), so it
    always contains the numeric bounds."""

    lower_s: float
    upper_s: float
    lower_text: str = Field(max_length=NATIVE_TIME_MAX)
    upper_text: str = Field(max_length=NATIVE_TIME_MAX)

    @model_validator(mode="after")
    def _check(self) -> ClockInterval:
        if self.lower_s > self.upper_s:
            raise ValueError("lower bound above upper bound")
        return self


class ClockSegment(_Frozen):
    """One clock segment of one exhibit (segment 0 before any declared reset) and its fit
    with every `fit` anchor on it. `offset_s` is reference seconds minus native seconds."""

    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    segment: int = Field(ge=0)
    first_source_row: int = Field(ge=2)
    last_source_row: int = Field(ge=2)
    n_records: int = Field(ge=0)
    status: SegmentStatus
    anchor_ids: tuple[str, ...] = ()
    offset_s: tuple[float, float] | None = None


class ClockPlacement(_Frozen):
    """One record placed on the reference clock. `anchor_ids` are the anchors the fit used;
    `excluded_anchor_ids` were left out because they contain this record or are held out."""

    ref: DeviceRecordRef
    role: Literal["target", "held_out"]
    segment: int = Field(ge=0)
    status: PlacementStatus
    interval: ClockInterval | None = None
    anchor_ids: tuple[str, ...] = ()
    excluded_anchor_ids: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> ClockPlacement:
        placed = self.status in ("reference", "bounded")
        if placed != (self.interval is not None):
            raise ValueError("only a placed record has an interval")
        return self


class HeldOutCheck(_Frozen):
    """A held-out anchor record placed from the fitted anchors, against the interval its
    reference record and declared uncertainty allow. `consistent` = the intervals overlap."""

    anchor_id: str = Field(pattern=ANCHOR_ID_PATTERN)
    placed: DeviceRecordRef
    reference: DeviceRecordRef
    reference_interval: ClockInterval
    status: HeldOutStatus


class ClockOrder(_Frozen):
    """The order of two placed targets. `before`/`after` only when the intervals are strictly
    separated, so it holds for every feasible clock map; otherwise `ambiguous` (overlap) or
    `unavailable` (one is not placed)."""

    left: DeviceRecordRef
    right: DeviceRecordRef
    relation: OrderRelation


class ClockReference(_Frozen):
    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    segment: int = Field(ge=0)
    time_format: NativeTimeFormat
    basis: Literal["reference_clock_as_written"] = "reference_clock_as_written"


class ClocksPayload(_Frozen):
    schema_version: Literal["clocks-v1"] = CLOCKS_PAYLOAD_VERSION
    status: Literal["experimental"] = "experimental"
    model: Literal["offset"] = "offset"
    reference: ClockReference
    anchors: tuple[ClockAnchorDeclaration, ...]
    resets: tuple[ClockResetDeclaration, ...]
    segments: tuple[ClockSegment, ...]
    placements: tuple[ClockPlacement, ...]
    held_out_checks: tuple[HeldOutCheck, ...]
    order: tuple[ClockOrder, ...]
    limits: tuple[str, ...]
    """Fixed codes for what this result does not establish (see the BT01 note)."""


class ClocksResult(AnalysisResult):
    """`AnalysisResult` with the clocks payload typed (same JSON and `result_id`)."""

    payload: ClocksPayload  # type: ignore[assignment]
