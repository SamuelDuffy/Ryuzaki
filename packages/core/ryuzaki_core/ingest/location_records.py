"""Read-only reading of location points (review platform RP08): metadata about where a source
says something was, with the precision the source states and nothing more.

- `read_location_csv`: a location-point CSV with a fixed header (`lat` and `lon` required;
  `point_id`, `accuracy_m`, `time`, `source`, `datum` optional; other columns are ignored).
  Each row is one record. Coordinates are decimal degrees exactly as written; accuracy is a
  radius in metres as written; the time is ISO 8601 and keeps whether it states its offset.

An image's GPS IFD is read into the same `LocationReading` by the one image-metadata reader
(`ingest.image_metadata`).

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


def iso_wall_time(written: str | None) -> tuple[LocationTimeStatus, datetime | None]:
    """ISO 8601 as written, read once for every view (RP08, RP11). With `Z` or `±hh:mm`: the
    UTC instant (`explicit_offset`). Without: the wall time exactly as written, zoneless
    (`no_offset`; a caller that places it reads it as UTC and marks it assumed). Otherwise
    `absent` or `unreadable` with no time."""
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
        return "no_offset", local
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
    t_status, t = iso_wall_time(time_w)
    utc = t if t_status == "explicit_offset" else None  # a zoneless time has no UTC of its own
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
