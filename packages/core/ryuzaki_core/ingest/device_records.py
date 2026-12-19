"""Read-only reading of a device-log CSV into `DeviceRecord` metadata (BT01).

The file's bytes are only read. Each record keeps its source row (the line where it starts in
the original file) and the native time cell exactly as the CSV reader returns it; the parsed
value is the device's own clock reading, never converted to UTC and never guessed when the
cell does not match the declared format. Only the declared columns are read: every other
column is ignored and nothing from the file is logged.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from ..schemas.clocks import (
    DEVICE_LOG_IMPORTER,
    NATIVE_TIME_MAX,
    DeviceLogDeclaration,
    DeviceRecord,
    DeviceRecordRef,
    NativeTimeFormat,
)
from ..schemas.evidence import digest_id

DEVICE_LOG_REVISION = "1"
DEVICE_RECORDS_MAX = 20_000
_CELL_MAX = 300
NATIVE_EPOCH = datetime(2000, 1, 1)
"""Local readings are seconds since this wall-clock instant as written (no zone)."""
_FRACTION = r"(\.\d{1,6})?"
_PATTERNS: dict[NativeTimeFormat, re.Pattern[str]] = {
    "iso_local": re.compile(r"(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})" + _FRACTION),
    "dmy_local": re.compile(r"(\d{2})/(\d{2})/(\d{4}) (\d{2}):(\d{2}):(\d{2})" + _FRACTION),
    "seconds": re.compile(r"(\d{1,10})" + _FRACTION),
}


class DeviceLogError(ValueError):
    """The file can't be read with the declaration. `code` is fixed text; nothing is echoed."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class DeviceLog:
    records: tuple[DeviceRecord, ...]
    n_time_unreadable: int
    n_time_absent: int


def device_log_revision(declaration_sha256: str) -> str:
    """The parse revision of a device log: other bytes or another declaration give other
    records, so refs to the old ones stop resolving."""
    return digest_id(
        {
            "device_log_revision": DEVICE_LOG_REVISION,
            "importer": DEVICE_LOG_IMPORTER,
            "declaration_sha256": declaration_sha256,
        }
    )


def native_seconds(text: str, fmt: NativeTimeFormat) -> float | None:
    """The written reading on the device's own scale, or None if it doesn't match `fmt`
    exactly (no trimming, no zone, no partial match)."""
    m = _PATTERNS[fmt].fullmatch(text)
    if m is None:
        return None
    written_fraction = m.group(len(m.groups()))
    fraction = Decimal("0" + written_fraction) if written_fraction else Decimal(0)
    if fmt == "seconds":
        return float(Decimal(m.group(1)) + fraction)
    parts = [int(g) for g in m.groups()[:6]]
    year, month, day = (parts[0], parts[1], parts[2]) if fmt == "iso_local" else parts[2::-1]
    try:
        written = datetime(year, month, day, parts[3], parts[4], parts[5])
    except ValueError:
        return None
    whole = int((written - NATIVE_EPOCH).total_seconds())
    return float(Decimal(whole) + fraction)


def _header_index(header: list[str], decl: DeviceLogDeclaration) -> dict[str, int]:
    if len(header) != len(set(header)):
        raise DeviceLogError("declaration_mismatch", "The header repeats a column name.")
    wanted = {
        "time": decl.time_column,
        "record_id": decl.record_id_column,
        "label": decl.label_column,
    }
    out: dict[str, int] = {}
    for key, column in wanted.items():
        if column is None:
            continue
        if column not in header:
            raise DeviceLogError(
                "declaration_mismatch", "A declared column is not in the file's header."
            )
        out[key] = header.index(column)
    return out


def _cell(row: list[str], index: int | None) -> str | None:
    if index is None or index >= len(row):
        return None
    return row[index]


def read_device_log(
    data: bytes,
    decl: DeviceLogDeclaration,
    *,
    case_id: str,
    file_id: str,
    file_sha256: str,
    parse_revision: str,
) -> DeviceLog:
    """Every record of a device-log CSV (header on line 1), in file order."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise DeviceLogError("unusable_content", "The file is not UTF-8 text.") from None
    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        header = next(reader, None)
        if header is None:
            raise DeviceLogError("unusable_content", "The file has no header row.")
        cols = _header_index(header, decl)
        records: list[DeviceRecord] = []
        unreadable = absent = 0
        line = reader.line_num
        for row in reader:
            start, line = line + 1, reader.line_num
            if not row:
                continue
            if len(records) >= DEVICE_RECORDS_MAX:
                raise DeviceLogError(
                    "too_many_records", f"A device log holds at most {DEVICE_RECORDS_MAX} records."
                )
            written = _cell(row, cols["time"]) or ""
            value = native_seconds(written, decl.time_format) if written else None
            if not written:
                status, absent = "absent", absent + 1
            elif value is None:
                status, unreadable = "unreadable", unreadable + 1
            else:
                status = "read"
            record_id = _cell(row, cols.get("record_id")) or None
            label = _cell(row, cols.get("label")) or None
            if len(written) > NATIVE_TIME_MAX or any(
                v is not None and len(v) > _CELL_MAX for v in (record_id, label)
            ):
                raise DeviceLogError("unusable_content", "A declared cell is too long.")
            records.append(
                DeviceRecord(
                    ref=DeviceRecordRef(
                        case_id=case_id,
                        file_id=file_id,
                        file_sha256=file_sha256,
                        parse_revision=parse_revision,
                        record_index=len(records),
                        source_row=start,
                        native_record_id=record_id,
                        native_time=written,
                    ),
                    label=label,
                    native_time_status=status,
                    native_seconds=value,
                )
            )
    except csv.Error:
        raise DeviceLogError("unusable_content", "The file is not readable CSV.") from None
    if not records:
        raise DeviceLogError("unusable_content", "The file has no records.")
    return DeviceLog(tuple(records), unreadable, absent)
