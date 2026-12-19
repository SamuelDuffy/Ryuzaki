"""Clock fits with an optional linear drift, and saved per-device clock declarations (BT01
follow-ups, experimental).

`schemas.clocks` (`clocks-v1`) stays the offset-only result of `/clocks/reconcile`, unchanged.
This module adds:

- `ClockFitPayload` (`clocks-v2`): the same declarations, placements, held-out checks and
  order, under a declared model (`offset`, or `drift` with a declared bound in ppm), plus one
  `DriftEstimate` per non-reference clock segment. A drift estimate is a least-squares rate
  through the anchor midpoints and the range of rates every affine clock map consistent with
  the anchors allows. It is withheld (`inconclusive`, with a fixed reason) when the segment has
  fewer than two fit anchors, their native span is below the declared minimum, the anchors
  contradict or repeat, or the anchors leave the rate unconstrained.
- `ClockDeclarationBody` / `SavedClockDeclaration`: the examiner's declaration for one device
  log (reference log, model, anchors, resets, records to place), saved with the case as
  numbered, content-hashed versions. A saved version is never edited; saving again adds the
  next version. Saved declarations change nothing by themselves: the combined timeline draws
  them only when the examiner asks for the `latest_saved` policy.

Every result is on one reference log's clock as written; nothing is UTC-verified, matched or
detected automatically, and no record label or message text is carried.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from .clocks import (
    CLOCK_ANCHORS_MAX,
    CLOCK_RESETS_MAX,
    CLOCK_TARGETS_MAX,
    ClockAnchorDeclaration,
    ClockOrder,
    ClockPlacement,
    ClockReference,
    ClockResetDeclaration,
    ClockSegment,
    DeviceRecordRef,
    HeldOutCheck,
)
from .evidence import EVIDENCE_FILE_ID_PATTERN, SHA256_PATTERN, AnalysisResult, _Frozen

CLOCK_FIT_PAYLOAD_VERSION: Literal["clocks-v2"] = "clocks-v2"
DRIFT_PPM_MAX = 10_000.0
"""The largest declarable drift bound, and the rate range a drift estimate searches: a rate the
anchors only bound beyond it is reported as unconstrained."""
MINIMUM_SPAN_DEFAULT_S = 30.0

ClockModel = Literal["offset", "drift"]
"""`offset`: every clock runs at the reference rate (slope exactly 1). `drift`: a constant rate
difference up to the declared bound in ppm is allowed (an affine map per segment)."""
DriftStatus = Literal["estimated", "inconclusive"]
DriftReason = Literal[
    "too_few_anchors",
    "anchor_span_too_short",
    "inconsistent_anchors",
    "ambiguous_anchors",
    "rate_unconstrained",
    "solver_unavailable",
]


class DriftEstimate(_Frozen):
    """The rate of one clock segment against the reference clock, in ppm (positive = the
    device clock runs slow, so reference time advances faster than native time).

    `rate_ppm` is the least-squares slope through the fit anchors' midpoints; `rate_ppm_range`
    is the closed range of slopes over every affine map consistent with every fit anchor and
    its declared uncertainty. Both are withheld (`inconclusive`) with a `reason` otherwise."""

    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    segment: int = Field(ge=0)
    status: DriftStatus
    reason: DriftReason | None = None
    anchor_ids: tuple[str, ...] = ()
    anchor_span_s: float | None = Field(default=None, ge=0)
    """Native seconds between the earliest and latest fit anchor on the segment."""
    rate_ppm: float | None = None
    rate_ppm_range: tuple[float, float] | None = None

    @model_validator(mode="after")
    def _check(self) -> DriftEstimate:
        estimated = self.status == "estimated"
        if estimated != (self.rate_ppm is not None and self.rate_ppm_range is not None):
            raise ValueError("only an estimated drift has a rate and a range")
        if estimated == (self.reason is not None):
            raise ValueError("an inconclusive drift has a reason, an estimated one none")
        if self.rate_ppm_range is not None and self.rate_ppm_range[0] > self.rate_ppm_range[1]:
            raise ValueError("lower rate above upper rate")
        return self


class ClockFitPayload(_Frozen):
    """A clock fit under a declared model. Fields shared with `clocks-v1` mean the same; under
    `drift`, a segment's `offset_s` is the offset at its earliest fit anchor."""

    schema_version: Literal["clocks-v2"] = CLOCK_FIT_PAYLOAD_VERSION
    status: Literal["experimental"] = "experimental"
    model: ClockModel
    drift_ppm_max: float | None = None
    minimum_span_s: float = Field(gt=0)
    reference: ClockReference
    anchors: tuple[ClockAnchorDeclaration, ...]
    resets: tuple[ClockResetDeclaration, ...]
    segments: tuple[ClockSegment, ...]
    drift: tuple[DriftEstimate, ...]
    placements: tuple[ClockPlacement, ...]
    held_out_checks: tuple[HeldOutCheck, ...]
    order: tuple[ClockOrder, ...]
    limits: tuple[str, ...]

    @model_validator(mode="after")
    def _check(self) -> ClockFitPayload:
        if (self.model == "drift") != (self.drift_ppm_max is not None):
            raise ValueError("a drift bound goes with the drift model only")
        return self


class ClockFitResult(AnalysisResult):
    """`AnalysisResult` with the `clocks-v2` payload typed (same JSON and `result_id`)."""

    payload: ClockFitPayload  # type: ignore[assignment]


# -- saved declarations -----------------------------------------------------------------------


class ClockFitSettings(_Frozen):
    """What the examiner declares for one fit: the reference log, the model and its bounds, the
    anchors, resets and the records to place."""

    reference_file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    model: ClockModel = "offset"
    drift_ppm_max: float | None = Field(default=None, gt=0, le=DRIFT_PPM_MAX)
    """Required with `drift`: the largest rate difference allowed, frozen by the examiner."""
    minimum_span_s: float = Field(default=MINIMUM_SPAN_DEFAULT_S, gt=0, le=10_000_000)
    """Under `drift`, a segment's fit anchors must span at least this many native seconds."""
    anchors: tuple[ClockAnchorDeclaration, ...] = Field(max_length=CLOCK_ANCHORS_MAX)
    resets: tuple[ClockResetDeclaration, ...] = Field(default=(), max_length=CLOCK_RESETS_MAX)
    targets: tuple[DeviceRecordRef, ...] = Field(min_length=1, max_length=CLOCK_TARGETS_MAX)

    @model_validator(mode="after")
    def _model(self) -> ClockFitSettings:
        if (self.model == "drift") != (self.drift_ppm_max is not None):
            raise ValueError("drift_ppm_max is required with the drift model, and only with it")
        return self


class ClockDeclarationBody(ClockFitSettings):
    """The clock declaration of one device log (`device_file_id`, not the reference): every
    target and reset is on that log, and every anchor has a record on it."""

    device_file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)

    @model_validator(mode="after")
    def _device(self) -> ClockDeclarationBody:
        dev = self.device_file_id
        if dev == self.reference_file_id:
            raise ValueError("a device's declaration names another log as the reference")
        if any(t.file_id != dev for t in self.targets):
            raise ValueError("every record to place is on the declared device")
        if any(r.file_id != dev for r in self.resets):
            raise ValueError("every reset is on the declared device")
        if any(all(r.file_id != dev for r in a.records) for a in self.anchors):
            raise ValueError("every anchor has a record on the declared device")
        return self


class SavedClockDeclaration(_Frozen):
    """One saved version of a device's clock declaration. `declaration_sha256` is the SHA-256
    of the canonical JSON of `body`; versions count from 1 per device and are never edited."""

    device_file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    version: int = Field(ge=1)
    declaration_sha256: str = Field(pattern=SHA256_PATTERN)
    saved_at: datetime
    body: ClockDeclarationBody

    @model_validator(mode="after")
    def _check(self) -> SavedClockDeclaration:
        if self.body.device_file_id != self.device_file_id:
            raise ValueError("a saved declaration belongs to its body's device")
        return self
