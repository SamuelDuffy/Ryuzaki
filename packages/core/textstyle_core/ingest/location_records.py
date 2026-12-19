"""Read-only reading of location points (review platform RP08): metadata about where a source
says something was, with the precision the source states and nothing more.

- `read_location_csv`: a location-point CSV with a fixed header (`lat` and `lon` required;
  `point_id`, `accuracy_m`, `time`, `source`, `datum` optional; other columns are ignored).
  Each row is one record. Coordinates are decimal degrees exactly as written; accuracy is a
  radius in metres as written; the time is ISO 8601 and keeps whether it states its offset.
- `png_exif_gps`: the GPS IFD of a PNG `eXIf` chunk (latitude, longitude, map datum,
  horizontal positioning error, GPS date and time).

Nothing is snapped, rounded, interpolated or guessed: a blank cell is "not stated", a cell that
does not match its format is "unreadable", and a coordinate outside the earth's ranges is
"out of range". A time with no offset gets no UTC. The only conversions are exact ones, and
each point lists them (`decimal_from_dms`, `utc_from_offset`). Nothing read here is logged or
put in an error: codes and messages are fixed text.
"""

from __future__ import annotations

import csv
import io
import re
import struct
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

LOCATION_CSV_REVISION = "1"
LOCATION_RECORDS_MAX = 20_000
CELL_MAX = 64
REQUIRED = ("lat", "lon")
OPTIONAL = ("point_id", "accuracy_m", "time", "source", "datum")

CoordinateStatus = Literal["read", "absent", "incomplete", "unreadable", "out_of_range"]
AccuracyStatus = Literal["stated", "not_stated", "unreadable"]
LocationTimeStatus = Literal[
    "explicit_offset", "utc_by_format", "no_offset", "absent", "unreadable"
]
Conversion = Literal["decimal_from_dms", "utc_from_offset", "utc_from_gps_stamp"]

_DECIMAL = re.compile(r"[+-]?\d{1,3}(?:\.\d{1,12})?")
_ACCURACY = re.compile(r"\d{1,7}(?:\.\d{1,6})?")
_ISO = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})(\.\d{1,6})?(Z|[+-]\d{2}:\d{2})?"
)


class LocationReadError(ValueError):
    """The bytes can't be read as location points. `code` is fixed text; nothing is echoed."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class LocationReading:
    """One point as its source states it. `lat`/`lon` are set only when `coordinate_status`
    is `read`; `utc` only when the time states its offset (or is UTC by its format)."""

    coordinate_status: CoordinateStatus
    lat: float | None
    lon: float | None
    lat_written: str | None
    lon_written: str | None
    accuracy_status: AccuracyStatus
    accuracy_m: float | None
    accuracy_written: str | None
    source: str | None
    datum: str | None
    time_written: str | None
    time_status: LocationTimeStatus
    utc: datetime | None
    conversions: tuple[Conversion, ...] = ()


@dataclass(frozen=True)
class LocationRecord:
    """One CSV record: its ordinal, the 1-based line where it starts, the point id as written
    and its reading."""

    record_index: int
    source_line: int
    native_record_id: str | None
    reading: LocationReading


# -- shared field parsing ---------------------------------------------------------------------


def _coordinates(
    lat_w: str | None, lon_w: str | None
) -> tuple[CoordinateStatus, float | None, float | None]:
    if not lat_w and not lon_w:
        return "absent", None, None
    if not lat_w or not lon_w:
        return "incomplete", None, None
    if not (_DECIMAL.fullmatch(lat_w) and _DECIMAL.fullmatch(lon_w)):
        return "unreadable", None, None
    lat, lon = float(lat_w), float(lon_w)
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return "out_of_range", None, None
    return "read", lat, lon


def _accuracy(written: str | None) -> tuple[AccuracyStatus, float | None]:
    if not written:
        return "not_stated", None
    if not _ACCURACY.fullmatch(written) or float(written) <= 0:
        return "unreadable", None
    return "stated", float(written)


def _iso_time(written: str | None) -> tuple[LocationTimeStatus, datetime | None]:
    """ISO 8601 as written: with `Z` or `±hh:mm` it has a UTC instant; without, none."""
    if not written:
        return "absent", None
    m = _ISO.fullmatch(written)
    if m is None:
        return "unreadable", None
    y, mo, d, h, mi, s = (int(g) for g in m.groups()[:6])
    frac = m.group(7)
    micro = int((frac[1:] + "000000")[:6]) if frac else 0
    try:
        local = datetime(y, mo, d, h, mi, s, micro)
    except ValueError:
        return "unreadable", None
    zone = m.group(8)
    if zone is None:
        return "no_offset", None
    if zone == "Z":
        return "explicit_offset", local.replace(tzinfo=UTC)
    sign = 1 if zone[0] == "+" else -1
    oh, om = int(zone[1:3]), int(zone[4:6])
    if oh > 23 or om > 59:
        return "unreadable", None
    return "explicit_offset", (local - sign * timedelta(hours=oh, minutes=om)).replace(tzinfo=UTC)


# -- location CSV -----------------------------------------------------------------------------


def _columns(header: list[str] | None) -> dict[str, int]:
    if header is None:
        raise LocationReadError("unusable_content", "The file has no header row.")
    if len(header) != len(set(header)):
        raise LocationReadError("unusable_content", "The header repeats a column name.")
    if any(c not in header for c in REQUIRED):
        raise LocationReadError("unusable_content", "The header has no lat and lon columns.")
    return {c: header.index(c) for c in (*REQUIRED, *OPTIONAL) if c in header}


def _row_reading(col: dict[str, int], row: list[str]) -> tuple[str | None, LocationReading]:
    """The point id and the reading of one CSV row."""

    def cell(name: str) -> str | None:
        i = col.get(name)
        if i is None or i >= len(row):
            return None
        v = row[i]
        if len(v) > CELL_MAX:
            raise LocationReadError("unusable_content", "A location cell is too long.")
        return v or None

    lat_w, lon_w = cell("lat"), cell("lon")
    status, lat, lon = _coordinates(lat_w, lon_w)
    acc_w = cell("accuracy_m")
    acc_status, acc = _accuracy(acc_w)
    time_w = cell("time")
    t_status, utc = _iso_time(time_w)
    return cell("point_id"), LocationReading(
        coordinate_status=status,
        lat=lat,
        lon=lon,
        lat_written=lat_w,
        lon_written=lon_w,
        accuracy_status=acc_status,
        accuracy_m=acc,
        accuracy_written=acc_w,
        source=cell("source"),
        datum=cell("datum"),
        time_written=time_w,
        time_status=t_status,
        utc=utc,
        conversions=("utc_from_offset",) if utc is not None else (),
    )


def read_location_csv(data: bytes) -> tuple[LocationRecord, ...]:
    """Every record of a location-point CSV (header on line 1), in file order."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise LocationReadError("unusable_content", "The file is not UTF-8 text.") from None
    reader = csv.reader(io.StringIO(text, newline=""))
    out: list[LocationRecord] = []
    try:
        col = _columns(next(reader, None))
        line = reader.line_num
        for row in reader:
            start, line = line + 1, reader.line_num
            if not row:
                continue
            if len(out) >= LOCATION_RECORDS_MAX:
                raise LocationReadError(
                    "too_many_records",
                    f"A location file holds at most {LOCATION_RECORDS_MAX} records.",
                )
            point_id, reading = _row_reading(col, row)
            out.append(LocationRecord(len(out), start, point_id, reading))
    except csv.Error:
        raise LocationReadError("unusable_content", "The file is not readable CSV.") from None
    if not out:
        raise LocationReadError("unusable_content", "The file has no records.")
    return tuple(out)


# -- PNG eXIf GPS -----------------------------------------------------------------------------

_GPS_IFD_POINTER = 0x8825
_TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8}
_EXIF_SOURCE = "exif_gps"


def png_exif(data: bytes) -> bytes | None:
    """The `eXIf` chunk's body (a TIFF structure), or None when the PNG has none. Chunks are
    walked by their lengths; nothing after IDAT is looked at (the PNG spec puts eXIf first)."""
    i = 8
    while i + 8 <= len(data):
        length, ctype = struct.unpack(">I4s", data[i : i + 8])
        if ctype == b"eXIf":
            body = data[i + 8 : i + 8 + length]
            return body if len(body) == length else None
        if ctype in (b"IDAT", b"IEND"):
            return None
        i += 12 + length
    return None


class _Tiff:
    def __init__(self, raw: bytes) -> None:
        if raw[:4] not in (b"II*\x00", b"MM\x00*"):
            raise ValueError("not a TIFF structure")
        self.raw = raw
        self.e = "<" if raw[:2] == b"II" else ">"

    def u16(self, at: int) -> int:
        return int(struct.unpack(self.e + "H", self.raw[at : at + 2])[0])

    def u32(self, at: int) -> int:
        return int(struct.unpack(self.e + "I", self.raw[at : at + 4])[0])

    def ifd(self, at: int) -> dict[int, tuple[int, int, int]]:
        """tag -> (type, count, offset of the value) of one IFD."""
        n = self.u16(at)
        if n > 256 or at + 2 + 12 * n > len(self.raw):
            raise ValueError("IFD out of bounds")
        out: dict[int, tuple[int, int, int]] = {}
        for k in range(n):
            e = at + 2 + 12 * k
            tag, typ, count = self.u16(e), self.u16(e + 2), self.u32(e + 4)
            size = _TYPE_SIZE.get(typ, 1) * count
            out[tag] = (typ, count, e + 8 if size <= 4 else self.u32(e + 8))
        return out

    def ascii(self, entry: tuple[int, int, int]) -> str:
        typ, count, at = entry
        if typ != 2 or at + count > len(self.raw):
            raise ValueError("bad ASCII value")
        return self.raw[at : at + count].split(b"\x00", 1)[0].decode("ascii")

    def rationals(self, entry: tuple[int, int, int], n: int) -> list[tuple[int, int]]:
        typ, count, at = entry
        if typ != 5 or count != n or at + 8 * n > len(self.raw):
            raise ValueError("bad RATIONAL value")
        return [(self.u32(at + 8 * k), self.u32(at + 8 * k + 4)) for k in range(n)]


def _ratio(r: tuple[int, int]) -> float:
    if r[1] == 0:
        raise ValueError("zero denominator")
    return r[0] / r[1]


def _dms(parts: list[tuple[int, int]], ref: str, neg: str) -> tuple[str, float]:
    """`N 50/1 7/1 1234/100` as written in rationals, and the exact decimal value."""
    d, m, s = (_ratio(p) for p in parts)
    if m >= 60 or s >= 60:
        raise ValueError("minutes or seconds out of range")
    value = d + m / 60 + s / 3600
    written = f"{ref} " + " ".join(f"{a}/{b}" for a, b in parts)
    return written, -value if ref == neg else value


def png_exif_gps(data: bytes) -> LocationReading | None:
    """The GPS reading of a PNG's `eXIf` chunk; None when the image has no GPS IFD. A GPS
    IFD that can't be read gives a reading with `coordinate_status` `unreadable`."""
    raw = png_exif(data)
    if raw is None:
        return None
    try:
        t = _Tiff(raw)
        ifd0 = t.ifd(t.u32(4))
        pointer = ifd0.get(_GPS_IFD_POINTER)
        if pointer is None:
            return None
        gps = t.ifd(t.u32(pointer[2]))
    except (ValueError, struct.error, IndexError):
        return _unreadable_gps()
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
        try:
            lat_ref, lon_ref = t.ascii(gps[1]), t.ascii(gps[3])
            if lat_ref not in ("N", "S") or lon_ref not in ("E", "W"):
                raise ValueError("bad reference")
            lat_w, lat = _dms(t.rationals(gps[2], 3), lat_ref, "S")
            lon_w, lon = _dms(t.rationals(gps[4], 3), lon_ref, "W")
        except (ValueError, struct.error, UnicodeDecodeError):
            return _unreadable_gps()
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
        except ValueError:
            acc_status = "unreadable"
    datum = _safe_ascii(t, gps.get(0x12))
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
        source=_EXIF_SOURCE,
        datum=datum or None,
        time_written=time_w,
        time_status=t_status,
        utc=utc,
        conversions=tuple(conversions),
    )


def _safe_ascii(t: _Tiff, entry: tuple[int, int, int] | None) -> str | None:
    if entry is None:
        return None
    try:
        return t.ascii(entry)[:CELL_MAX]
    except (ValueError, UnicodeDecodeError):
        return None


def _gps_time(
    t: _Tiff, gps: dict[int, tuple[int, int, int]]
) -> tuple[str | None, LocationTimeStatus, datetime | None]:
    """GPSDateStamp and GPSTimeStamp: UTC by the EXIF standard (no offset is written)."""
    if 0x1D not in gps and 7 not in gps:
        return None, "absent", None
    date = _safe_ascii(t, gps.get(0x1D))
    try:
        hms = t.rationals(gps[7], 3) if 7 in gps else None
    except ValueError:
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
            raise ValueError("bad time")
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
        source=_EXIF_SOURCE,
        datum=None,
        time_written=None,
        time_status="absent",
        utc=None,
    )
