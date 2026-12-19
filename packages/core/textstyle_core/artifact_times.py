"""Where a non-message artifact sits on the UTC clock, if anywhere (review platform RP11).

The rules follow the Phase 01 basis of a message time, by the evidence the artifact carries:

- **Explicit.** An image's EXIF `DateTimeOriginal` with its `OffsetTimeOriginal` (a PNG `eXIf`
  chunk) is an explicit instant: the written local time minus the written offset.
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

The image time is read here, beside the IHDR-only `image_png` reader, so the reader's content
revision (and every E7 ref) is unchanged; a later image reader that reads EXIF itself should take
this over.
"""

from __future__ import annotations

import re
import struct
import zlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .ingest.artifact_readers import PNG_SIGNATURE
from .ingest.device_records import NATIVE_EPOCH, native_seconds
from .schemas.clocks import NativeTimeFormat, NativeTimeStatus
from .schemas.evidence import Timestamp

ARTIFACT_TIME_REVISION = "1"
"""Bump when where an artifact is placed changes (formats read, bases, statuses)."""

_EPOCH_AS_UTC = NATIVE_EPOCH.replace(tzinfo=UTC)
_EXIF_POINTER = 0x8769
_DATE_TIME_ORIGINAL = 0x9003
_OFFSET_TIME_ORIGINAL = 0x9011
_ASCII = 2
_EXIF_DATE = re.compile(r"(\d{4}):(\d{2}):(\d{2}) (\d{2}):(\d{2}):(\d{2})")
_EXIF_OFFSET = re.compile(r"([+-])(\d{2}):(\d{2})")
_PNG_CHUNKS_MAX = 10_000


@dataclass(frozen=True)
class PlacedTime:
    """An artifact's time: `timestamp` is None for a native-only time (no calendar basis);
    `written` is the value exactly as the source wrote it (None when it wrote none)."""

    timestamp: Timestamp | None
    written: str | None


def _unknown(reason: str) -> Timestamp:
    return Timestamp.model_validate({"utc": None, "status": "unknown", "reason": reason})


def record_time(native_time: str, status: NativeTimeStatus, fmt: NativeTimeFormat) -> PlacedTime:
    """A device-log record's time from its native cell as written (BT01 reading rules)."""
    if status == "absent":
        return PlacedTime(_unknown("absent"), native_time)
    if status == "unreadable":
        return PlacedTime(_unknown("unreadable"), native_time)
    seconds = native_seconds(native_time, fmt)
    if seconds is None:  # the reader said "read"; a disagreement is never placed
        return PlacedTime(_unknown("unreadable"), native_time)
    if fmt == "seconds":
        return PlacedTime(None, native_time)
    utc = _EPOCH_AS_UTC + timedelta(seconds=seconds)
    return PlacedTime(
        Timestamp(utc=utc, status="assumed", reason="zoneless_read_as_utc"), native_time
    )


# -- PNG eXIf ---------------------------------------------------------------------------------


class _Malformed(ValueError):
    pass


def _exif_chunk(data: bytes) -> bytes | None:
    """The `eXIf` chunk's body (CRC checked), or None when the PNG has none."""
    if not data.startswith(PNG_SIGNATURE):
        raise _Malformed
    at = len(PNG_SIGNATURE)
    for _ in range(_PNG_CHUNKS_MAX):
        if at + 12 > len(data):
            raise _Malformed
        length, ctype = struct.unpack(">I4s", data[at : at + 8])
        end = at + 8 + length
        if end + 4 > len(data):
            raise _Malformed
        body = data[at + 8 : end]
        (crc,) = struct.unpack(">I", data[end : end + 4])
        if zlib.crc32(ctype + body) != crc:
            raise _Malformed
        if ctype == b"eXIf":
            return body
        if ctype == b"IEND":
            return None
        at = end + 4
    raise _Malformed


def _ifd(tiff: bytes, at: int, order: str) -> dict[int, tuple[int, int, bytes]]:
    """Tag -> (type, count, the 4-byte value field) of the IFD at `at`."""
    if at < 8 or at + 2 > len(tiff):
        raise _Malformed
    (n,) = struct.unpack(order + "H", tiff[at : at + 2])
    if at + 2 + 12 * n > len(tiff):
        raise _Malformed
    out: dict[int, tuple[int, int, bytes]] = {}
    for i in range(n):
        e = at + 2 + 12 * i
        tag, typ, count = struct.unpack(order + "HHI", tiff[e : e + 8])
        out[tag] = (typ, count, tiff[e + 8 : e + 12])
    return out


def _ascii(tiff: bytes, entry: tuple[int, int, bytes], order: str) -> str:
    typ, count, value = entry
    if typ != _ASCII or count < 1 or count > 64:
        raise _Malformed
    if count <= 4:
        raw = value[:count]
    else:
        (off,) = struct.unpack(order + "I", value)
        if off + count > len(tiff):
            raise _Malformed
        raw = tiff[off : off + count]
    text = raw.split(b"\x00", 1)[0]
    try:
        return text.decode("ascii")
    except UnicodeDecodeError:
        raise _Malformed from None


def _exif_original(tiff: bytes) -> tuple[str, str | None] | None:
    """(DateTimeOriginal, OffsetTimeOriginal or None), or None when there is no
    DateTimeOriginal."""
    if tiff[:4] == b"II*\x00":
        order = "<"
    elif tiff[:4] == b"MM\x00*":
        order = ">"
    else:
        raise _Malformed
    (ifd0,) = struct.unpack(order + "I", tiff[4:8])
    pointer = _ifd(tiff, ifd0, order).get(_EXIF_POINTER)
    if pointer is None:
        return None
    (exif_at,) = struct.unpack(order + "I", pointer[2])
    exif = _ifd(tiff, exif_at, order)
    if _DATE_TIME_ORIGINAL not in exif:
        return None
    when = _ascii(tiff, exif[_DATE_TIME_ORIGINAL], order)
    offset = exif.get(_OFFSET_TIME_ORIGINAL)
    return when, None if offset is None else _ascii(tiff, offset, order)


def image_time(data: bytes) -> PlacedTime:
    """A PNG's EXIF original time: explicit with its written offset, assumed (read as UTC)
    without one, `absent` when the image has no EXIF original time, `unreadable` when the EXIF
    is malformed or its value does not read."""
    try:
        chunk = _exif_chunk(data)
        found = None if chunk is None else _exif_original(chunk)
    except (_Malformed, struct.error):
        return PlacedTime(_unknown("unreadable"), None)
    if found is None:
        return PlacedTime(_unknown("absent"), None)
    when, offset = found
    written = when if offset is None else f"{when} {offset}"
    m = _EXIF_DATE.fullmatch(when)
    o = None if offset is None else _EXIF_OFFSET.fullmatch(offset)
    if m is None or (offset is not None and o is None):
        return PlacedTime(_unknown("unreadable"), written)
    try:
        y, mo, d, h, mi, se = (int(g) for g in m.groups())
        local = datetime(y, mo, d, h, mi, se)
    except ValueError:
        return PlacedTime(_unknown("unreadable"), written)
    if o is None:
        return PlacedTime(
            Timestamp(
                utc=local.replace(tzinfo=UTC), status="assumed", reason="zoneless_read_as_utc"
            ),
            written,
        )
    sign = -1 if o.group(1) == "-" else 1
    hours, minutes = int(o.group(2)), int(o.group(3))
    if hours > 14 or minutes > 59:
        return PlacedTime(_unknown("unreadable"), written)
    utc = local.replace(tzinfo=UTC) - sign * timedelta(hours=hours, minutes=minutes)
    return PlacedTime(Timestamp(utc=utc, status="explicit"), written)
