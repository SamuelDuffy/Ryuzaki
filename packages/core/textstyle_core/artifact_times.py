"""Where a non-message artifact sits on the UTC clock, if anywhere (review platform RP11).

The rules follow the Phase 01 basis of a message time, by the evidence the artifact carries:

- **Explicit.** An image's EXIF capture time with its matching offset tag (a PNG `eXIf` chunk,
  read by `ingest.image_metadata`: `DateTimeOriginal` + `OffsetTimeOriginal`, or, when there is
  no `DateTimeOriginal`, `DateTime` + `OffsetTime`) is an explicit instant: the written local
  time minus the written offset.
- **Assumed.** A zoneless wall time is read as UTC and marked `assumed`
  (`zoneless_read_as_utc`), exactly as a zoneless message time is: a device-log time written as
  a local date and time (`iso_local`, `dmy_local`), and an EXIF time without an offset. It is
  counted only when the time policy includes assumed times.
- **Native only.** A device counter (`seconds`) has no calendar basis. It keeps its written
  value and is never placed (BT01 can place it on a reference clock, as an experimental
  interval).
- **Unknown.** An empty cell is `absent`; a cell or EXIF value that does not read is
  `unreadable`.

Nothing here converts with a guessed zone or a clock correction, and nothing read is logged or
put in an error. `ARTIFACT_TIME_REVISION` is bound into every result that uses these times.

The image time is read by the `image_png` reader itself (version 2, `ingest.image_metadata`), so
the manifest's `time` capability and the row's time come from the same reading.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, timedelta

from .ingest.device_records import NATIVE_EPOCH, native_seconds
from .ingest.image_metadata import TimeReading
from .schemas.clocks import NativeTimeFormat, NativeTimeStatus
from .schemas.evidence import Timestamp

ARTIFACT_TIME_REVISION = "2"
"""Bump when where an artifact is placed changes (formats read, bases, statuses). 2: an image
with no `DateTimeOriginal` is placed by its `DateTime` (one reading with the gallery, RP07)."""

_EPOCH_AS_UTC = NATIVE_EPOCH.replace(tzinfo=UTC)


@dataclass(frozen=True)
class PlacedTime:
    """An artifact's time: `timestamp` is None for a native-only time (no calendar basis);
    `written` is the value exactly as the source wrote it (None when it wrote none)."""

    timestamp: Timestamp | None
    written: str | None


def _unknown(reason: str) -> Timestamp:
    return Timestamp.model_validate({"utc": None, "status": "unknown", "reason": reason})


def record_time(
    native_time: str, status: NativeTimeStatus, fmt: NativeTimeFormat | None
) -> PlacedTime:
    """A device-log record's time from its native cell as written (BT01 reading rules). With no
    declared format (a location CSV, RP08) a read time is kept as written and never placed."""
    if status == "absent":
        return PlacedTime(_unknown("absent"), native_time)
    if status == "unreadable":
        return PlacedTime(_unknown("unreadable"), native_time)
    if fmt is None:
        return PlacedTime(None, native_time)
    seconds = native_seconds(native_time, fmt)
    if seconds is None:  # the reader said "read"; a disagreement is never placed
        return PlacedTime(_unknown("unreadable"), native_time)
    if fmt == "seconds":
        return PlacedTime(None, native_time)
    utc = _EPOCH_AS_UTC + timedelta(seconds=seconds)
    return PlacedTime(
        Timestamp(utc=utc, status="assumed", reason="zoneless_read_as_utc"), native_time
    )


# -- image capture time -----------------------------------------------------------------------


def image_time(reading: TimeReading) -> PlacedTime:
    """An image's EXIF capture time (`ingest.image_metadata`): explicit with its written
    offset, assumed (read as UTC) without one, `absent` when the image has no capture time,
    `unreadable` when the EXIF or its value does not read."""
    t = reading.time
    if reading.status == "absent":
        return PlacedTime(_unknown("absent"), None)
    if t is None:
        return PlacedTime(_unknown("unreadable"), reading.written)
    if t.utc is None:
        return PlacedTime(
            Timestamp(
                utc=t.wall.replace(tzinfo=UTC), status="assumed", reason="zoneless_read_as_utc"
            ),
            t.written,
        )
    return PlacedTime(Timestamp(utc=t.utc, status="explicit"), t.written)
