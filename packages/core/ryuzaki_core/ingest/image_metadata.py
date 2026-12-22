"""The one reader of an image's own metadata: a PNG `eXIf` chunk (a TIFF structure), stdlib only.

Every lane that shows image metadata reads it here, through the `image_png` reader (version 2):
the manifest's field capabilities, the artifact rows and the Timeline (RP03, RP11), the
gallery's capture time (RP07) and the location view (RP08). So a field the manifest calls
provided is the field a row shows, and the preview and the row read the same time.

- **Capture time.** `DateTimeOriginal` with its `OffsetTimeOriginal` (Exif IFD); when the file
  has no `DateTimeOriginal`, `DateTime` (IFD0) with its `OffsetTime`. The tag is kept. A UTC
  instant is worked out only when the matching offset tag is written; an offset is never taken
  from another tag, the GPS stamp or a zone. A `DateTimeOriginal` that is present but does not
  read is `unreadable` (never replaced by `DateTime`), and so is a written offset that does not
  read (never treated as "no offset").
- **Location.** The GPS IFD: latitude and longitude as DMS rationals, `GPSMapDatum`,
  `GPSHPositioningError` (the accuracy radius as stated) and `GPSDateStamp`/`GPSTimeStamp` (UTC
  by the EXIF standard). Read into RP08's `LocationReading`; the only conversions are exact
  (`decimal_from_dms`, `utc_from_gps_stamp`), each listed.

Each part has its own status: `read`, `absent` (the file has none) or `unreadable` (the file has
one that does not read). A PNG whose chunks do not walk (bad CRC, truncation, an oversized
`eXIf`) or whose TIFF header is wrong is `unreadable` for both: absence can't be established.
Little- and big-endian TIFF are read; every offset, count and size is bounds-checked.

Nothing read here is logged or put in an error.
"""

from __future__ import annotations

import re
import struct
import zlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from ..schemas.artifacts import FieldStatus
from .location_records import (
    CELL_MAX,
    AccuracyStatus,
    Conversion,
    CoordinateStatus,
    LocationReading,
    LocationTimeStatus,
)

IMAGE_METADATA_VERSION = "2"
"""The `image_png` reader version: 1 read IHDR only (plus GPS beside the version, RP08);
2 reads the capture time and the location here. Bumping it changes every image's
`parse_revision`, so refs to an older reading stop resolving."""

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
EXIF_MAX_BYTES = 64 * 1024
IFD_MAX_ENTRIES = 512
TIME_MAX_CHARS = 64

ReadStatus = Literal["read", "absent", "unreadable"]
TimeTag = Literal["DateTimeOriginal", "DateTime"]

_EXIF_POINTER = 0x8769
_GPS_POINTER = 0x8825
_DATE_TIME = 0x0132
_DATE_TIME_ORIGINAL = 0x9003
_OFFSET_TIME = 0x9010
_OFFSET_TIME_ORIGINAL = 0x9011
_ORIENTATION = 0x0112
_SHORT = 3
_ASCII, _RATIONAL = 2, 5
_POINTER_TYPES = (4, 13)  # LONG, IFD
_TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 13: 4}
_EXIF_DATE = re.compile(r"(\d{4}):(\d{2}):(\d{2}) (\d{2}):(\d{2}):(\d{2})")
_EXIF_OFFSET = re.compile(r"([+-])(\d{2}):(\d{2})")
_GPS_SOURCE = "exif_gps"


class _Malformed(ValueError):
    pass


# -- results ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class CaptureTime:
    """A capture time as the device wrote it. `utc` only when `offset` was written."""

    tag: TimeTag
    wall: datetime
    """The written wall time, zoneless."""
    offset: str | None
    """`-04:00` from the matching offset tag, or None when the file writes none."""
    utc: datetime | None
    written: str
    """The value exactly as written, with its offset when there is one."""


@dataclass(frozen=True)
class TimeReading:
    status: ReadStatus
    time: CaptureTime | None = None
    """Set only when `status` is `read`."""
    written: str | None = None
    """What was written, when an unreadable value could still be read as text."""

    @property
    def field(self) -> FieldStatus:
        return _FIELD[self.status]


@dataclass(frozen=True)
class ImageMetadata:
    time: TimeReading
    gps: LocationReading | None
    """None when the image has no GPS IFD; a reading (maybe `unreadable`) otherwise."""
    orientation: int | None = None
    """IFD0 `Orientation` (1-8) when it reads; None when absent or unreadable (FF02)."""
    orientation_status: ReadStatus = "absent"

    @property
    def location_field(self) -> FieldStatus:
        if self.gps is None or self.gps.coordinate_status == "absent":
            return "absent_in_source"
        return "provided" if self.gps.coordinate_status == "read" else "unknown"


_FIELD: dict[ReadStatus, FieldStatus] = {
    "read": "provided",
    "absent": "absent_in_source",
    "unreadable": "unknown",
}
_NONE = ImageMetadata(TimeReading("absent"), None)


# -- PNG chunks and TIFF ----------------------------------------------------------------------


def exif_chunk(data: bytes) -> bytes | None:
    """The first `eXIf` chunk's body, or None when the PNG has none. Every chunk up to it (or
    to IEND) must walk and pass its CRC; nothing is inflated."""
    if not data.startswith(PNG_SIGNATURE):
        raise _Malformed
    at = len(PNG_SIGNATURE)
    while True:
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
            if length > EXIF_MAX_BYTES:
                raise _Malformed
            return body
        if ctype == b"IEND":
            return None
        at = end + 4


_Entry = tuple[int, int, int]
"""(type, count, where the value starts): inline in the entry when it fits in 4 bytes."""


class _Tiff:
    def __init__(self, raw: bytes) -> None:
        if raw[:4] == b"II*\x00":
            self.e = "<"
        elif raw[:4] == b"MM\x00*":
            self.e = ">"
        else:
            raise _Malformed
        self.raw = raw

    def _unpack(self, fmt: str, at: int) -> tuple[int, ...]:
        size = struct.calcsize(self.e + fmt)
        if at < 0 or at + size > len(self.raw):
            raise _Malformed
        return struct.unpack(self.e + fmt, self.raw[at : at + size])

    def u32(self, at: int) -> int:
        return self._unpack("I", at)[0]

    def ifd(self, at: int) -> dict[int, _Entry]:
        if at < 8:
            raise _Malformed
        (n,) = self._unpack("H", at)
        if n > IFD_MAX_ENTRIES or at + 2 + 12 * n > len(self.raw):
            raise _Malformed
        out: dict[int, _Entry] = {}
        for k in range(n):
            e = at + 2 + 12 * k
            tag, typ, count = self._unpack("HHI", e)
            size = _TYPE_SIZE.get(typ, 1) * count
            out.setdefault(tag, (typ, count, e + 8 if size <= 4 else self.u32(e + 8)))
        return out

    def pointer(self, entry: _Entry) -> dict[int, _Entry]:
        typ, count, at = entry
        if typ not in _POINTER_TYPES or count != 1:
            raise _Malformed
        return self.ifd(self.u32(at))

    def ascii(self, entry: _Entry, limit: int) -> str:
        typ, count, at = entry
        if typ != _ASCII or count < 1 or count > limit or at + count > len(self.raw):
            raise _Malformed
        try:
            return self.raw[at : at + count].split(b"\x00", 1)[0].decode("ascii")
        except UnicodeDecodeError:
            raise _Malformed from None

    def rationals(self, entry: _Entry, n: int) -> list[tuple[int, int]]:
        typ, count, at = entry
        if typ != _RATIONAL or count != n or at + 8 * n > len(self.raw):
            raise _Malformed
        return [(self.u32(at + 8 * k), self.u32(at + 8 * k + 4)) for k in range(n)]


# -- capture time -----------------------------------------------------------------------------


def _capture(tag: TimeTag, when: str, offset: str | None) -> TimeReading:
    written = when if offset is None else f"{when} {offset}"
    m = _EXIF_DATE.fullmatch(when)
    o = None if offset is None else _EXIF_OFFSET.fullmatch(offset)
    if m is None or (offset is not None and o is None):
        return TimeReading("unreadable", written=written)
    try:
        y, mo, d, h, mi, se = (int(g) for g in m.groups())
        wall = datetime(y, mo, d, h, mi, se)
    except ValueError:
        return TimeReading("unreadable", written=written)
    if o is None:
        return TimeReading("read", CaptureTime(tag, wall, None, None, written), written)
    hours, minutes = int(o.group(2)), int(o.group(3))
    if hours > 14 or minutes > 59:
        return TimeReading("unreadable", written=written)
    sign = -1 if o.group(1) == "-" else 1
    utc = wall.replace(tzinfo=UTC) - sign * timedelta(hours=hours, minutes=minutes)
    return TimeReading("read", CaptureTime(tag, wall, o.group(0), utc, written), written)


def _time(t: _Tiff, ifd0: dict[int, _Entry]) -> TimeReading:
    sub = t.pointer(ifd0[_EXIF_POINTER]) if _EXIF_POINTER in ifd0 else {}
    candidates: tuple[tuple[TimeTag, dict[int, _Entry], int, int], ...] = (
        ("DateTimeOriginal", sub, _DATE_TIME_ORIGINAL, _OFFSET_TIME_ORIGINAL),
        ("DateTime", ifd0, _DATE_TIME, _OFFSET_TIME),
    )
    for tag, where, value_tag, offset_tag in candidates:
        if value_tag not in where:
            continue
        when = t.ascii(where[value_tag], TIME_MAX_CHARS)
        offset = sub.get(offset_tag)
        return _capture(tag, when, None if offset is None else t.ascii(offset, TIME_MAX_CHARS))
    return TimeReading("absent")


# -- GPS --------------------------------------------------------------------------------------


def _ratio(r: tuple[int, int]) -> float:
    if r[1] == 0:
        raise _Malformed
    return r[0] / r[1]


def _dms(parts: list[tuple[int, int]], ref: str, neg: str) -> tuple[str, float]:
    """`N 50/1 7/1 1234/100` as written in rationals, and the exact decimal value."""
    d, m, s = (_ratio(p) for p in parts)
    if m >= 60 or s >= 60:
        raise _Malformed
    value = d + m / 60 + s / 3600
    written = f"{ref} " + " ".join(f"{a}/{b}" for a, b in parts)
    return written, -value if ref == neg else value


def _safe_ascii(t: _Tiff, entry: _Entry | None) -> str | None:
    if entry is None:
        return None
    try:
        return t.ascii(entry, EXIF_MAX_BYTES)[:CELL_MAX]
    except _Malformed:
        return None


def _gps_time(
    t: _Tiff, gps: dict[int, _Entry]
) -> tuple[str | None, LocationTimeStatus, datetime | None]:
    """GPSDateStamp and GPSTimeStamp: UTC by the EXIF standard (no offset is written)."""
    if 0x1D not in gps and 7 not in gps:
        return None, "absent", None
    date = _safe_ascii(t, gps.get(0x1D))
    try:
        hms = t.rationals(gps[7], 3) if 7 in gps else None
    except _Malformed:
        hms = None
    written = " ".join(
        x for x in (date, " ".join(f"{a}/{b}" for a, b in hms) if hms else None) if x
    )
    if date is None or hms is None:
        return written or None, "unreadable", None
    try:
        y, mo, d = (int(p) for p in date.split(":"))
        h, mi, s = (_ratio(p) for p in hms)
        if not all(float(x).is_integer() for x in (h, mi)) or s >= 60:
            raise _Malformed
        utc = datetime(y, mo, d, int(h), int(mi), tzinfo=UTC) + timedelta(seconds=s)
    except ValueError:
        return written, "unreadable", None
    return written, "utc_by_format", utc


def _unreadable_gps() -> LocationReading:
    return LocationReading(
        coordinate_status="unreadable",
        lat=None,
        lon=None,
        lat_written=None,
        lon_written=None,
        accuracy_status="not_stated",
        accuracy_m=None,
        accuracy_written=None,
        source=_GPS_SOURCE,
        datum=None,
        time_written=None,
        time_status="absent",
        utc=None,
    )


def _gps(t: _Tiff, gps: dict[int, _Entry]) -> LocationReading:
    have = [k in gps for k in (1, 2, 3, 4)]
    lat: float | None = None
    lon: float | None = None
    lat_w: str | None = None
    lon_w: str | None = None
    status: CoordinateStatus
    if not any(have):
        status = "absent"
    elif not all(have):
        status = "incomplete"
    else:
        lat_ref, lon_ref = t.ascii(gps[1], 4), t.ascii(gps[3], 4)
        if lat_ref not in ("N", "S") or lon_ref not in ("E", "W"):
            raise _Malformed
        lat_w, lat = _dms(t.rationals(gps[2], 3), lat_ref, "S")
        lon_w, lon = _dms(t.rationals(gps[4], 3), lon_ref, "W")
        status = "read" if -90 <= lat <= 90 and -180 <= lon <= 180 else "out_of_range"
    acc_status: AccuracyStatus = "not_stated"
    acc: float | None = None
    acc_w: str | None = None
    if 0x1F in gps:
        try:
            (r,) = t.rationals(gps[0x1F], 1)
            acc_w = f"{r[0]}/{r[1]}"
            v = _ratio(r)
            acc_status, acc = ("stated", v) if v > 0 else ("unreadable", None)
        except _Malformed:
            acc_status = "unreadable"
    time_w, t_status, utc = _gps_time(t, gps)
    conversions: list[Conversion] = []
    if status == "read":
        conversions.append("decimal_from_dms")
    if utc is not None:
        conversions.append("utc_from_gps_stamp")
    return LocationReading(
        coordinate_status=status,
        lat=lat if status == "read" else None,
        lon=lon if status == "read" else None,
        lat_written=lat_w,
        lon_written=lon_w,
        accuracy_status=acc_status,
        accuracy_m=acc,
        accuracy_written=acc_w,
        source=_GPS_SOURCE,
        datum=_safe_ascii(t, gps.get(0x12)) or None,
        time_written=time_w,
        time_status=t_status,
        utc=utc,
        conversions=tuple(conversions),
    )


# -- the reading ------------------------------------------------------------------------------


def read_image_metadata(data: bytes) -> ImageMetadata:
    """The capture time and location a PNG's `eXIf` chunk states, each with its own status."""
    try:
        chunk = exif_chunk(data)
    except (_Malformed, struct.error):
        return ImageMetadata(TimeReading("unreadable"), _unreadable_gps(), None, "unreadable")
    if chunk is None:
        return _NONE
    return read_exif(chunk)


def _orientation(t: _Tiff, ifd0: dict[int, _Entry]) -> tuple[int | None, ReadStatus]:
    entry = ifd0.get(_ORIENTATION)
    if entry is None:
        return None, "absent"
    typ, count, at = entry
    if typ != _SHORT or count != 1:
        return None, "unreadable"
    try:
        (v,) = t._unpack("H", at)
    except (_Malformed, struct.error):
        return None, "unreadable"
    return (v, "read") if 1 <= v <= 8 else (None, "unreadable")


def read_exif(raw: bytes) -> ImageMetadata:
    """The capture time, location and orientation of one EXIF TIFF structure (a PNG `eXIf`
    body, a JPEG APP1 or WebP `EXIF` payload, or a TIFF file itself; FF02)."""
    try:
        t = _Tiff(raw)
        ifd0 = t.ifd(t.u32(4))
    except (_Malformed, struct.error):
        return ImageMetadata(TimeReading("unreadable"), _unreadable_gps(), None, "unreadable")
    try:
        time = _time(t, ifd0)
    except (_Malformed, struct.error):
        time = TimeReading("unreadable")
    gps: LocationReading | None = None
    if _GPS_POINTER in ifd0:
        try:
            gps = _gps(t, t.pointer(ifd0[_GPS_POINTER]))
        except (_Malformed, struct.error):
            gps = _unreadable_gps()
    orientation, status = _orientation(t, ifd0)
    return ImageMetadata(time, gps, orientation, status)
