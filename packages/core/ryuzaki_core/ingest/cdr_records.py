"""Carrier CDR exports read with a documented CSV profile (competitor gap 5, `cdr-v1`).

Two fixed profiles, each an explicit field map (`CDR_PROFILES`). A file is read only with the
profile the examiner names; header names are never guessed. Each row becomes one `CdrRecord`
with its record index, the line where it starts, the mapped cells as written and either a
normalized call event or the reasons it is excluded. Record ordinals match the device-log
reader (header on line 1, blank lines are not records), so `RecordLocator` refs and the record
view agree.

Nothing here is logged or put in an error: codes are fixed text. No zone is inferred, no code is
case-folded or guessed, no number is given a country it does not state (see
`schemas.cdr.CdrNumberRule`), and no tower identifier is turned into a place.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..identifiers import parse_phone
from ..schemas.cdr import (
    CDR_CELL_MAX,
    CDR_ROWS_MAX,
    CdrCode,
    CdrColumn,
    CdrDeclaration,
    CdrDirection,
    CdrEventType,
    CdrExclusion,
    CdrField,
    CdrNote,
    CdrNumberRule,
    CdrProfile,
    CdrProfileName,
    CdrRawCell,
    CdrRecord,
    CdrTimeBasis,
    CdrTower,
)
from ..schemas.clocks import NATIVE_TIME_MAX, NativeTimeStatus
from ..schemas.identifiers import ParsedPhoneNumber

CDR_READER_VERSION = "1"
_ID_MAX = 300


class CdrReadError(ValueError):
    """The file can't be read with the named profile. `code` is fixed text; nothing is echoed."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# -- the two documented profiles --------------------------------------------------------------

PROFILE_A = CdrProfile(
    name="cdr_profile_a_v1",
    title="Profile A: per-event export with UTC times and cell global ids",
    time_basis="utc_or_offset",
    needs_time_zone=False,
    number_rule="as_written",
    columns=(
        CdrColumn(field="record_id", column="record_id", required=False, written_as="text"),
        CdrColumn(
            field="start_time",
            column="start_time_utc",
            required=True,
            written_as="YYYY-MM-DDTHH:MM:SS with Z or a +HH:MM / -HH:MM offset",
        ),
        CdrColumn(field="direction", column="direction", required=True, written_as="MO or MT"),
        CdrColumn(field="service", column="service", required=True, written_as="VOICE or SMS"),
        CdrColumn(
            field="served_number",
            column="served_msisdn",
            required=True,
            written_as="the line the export is about, E.164 with +",
        ),
        CdrColumn(
            field="other_number",
            column="other_party",
            required=True,
            written_as="the far end as the network recorded it",
        ),
        CdrColumn(field="duration", column="duration_s", required=True, written_as="whole seconds"),
        CdrColumn(
            field="first_cell", column="first_cgi", required=False, written_as="MCC-MNC-LAC-CI"
        ),
        CdrColumn(
            field="last_cell", column="last_cgi", required=False, written_as="MCC-MNC-LAC-CI"
        ),
    ),
    codes=(
        CdrCode(column="direction", written="MO", direction="outgoing"),
        CdrCode(column="direction", written="MT", direction="incoming"),
        CdrCode(column="service", written="VOICE", event_type="voice"),
        CdrCode(column="service", written="SMS", event_type="sms"),
    ),
    rules=(
        "The start time is an instant: Z is UTC, a numeric offset is applied exactly; a time "
        "without either is outside the profile and is excluded.",
        "Direction and service codes match exactly as written; any other value is unknown.",
        "Numbers are parsed with ident-v1 as written.",
        "An SMS has duration 0.",
    ),
)

PROFILE_B = CdrProfile(
    name="cdr_profile_b_v1",
    title="Profile B: call list with local times, A/B parties and LAC/cell id",
    time_basis="local_declared_zone",
    needs_time_zone=True,
    number_rule="international_digits",
    columns=(
        CdrColumn(field="record_id", column="Seq No", required=False, written_as="text"),
        CdrColumn(
            field="start_time",
            column="Call Start",
            required=True,
            written_as="DD/MM/YYYY HH:MM:SS, local wall-clock time in the declared zone",
        ),
        CdrColumn(
            field="call_type",
            column="Call Type",
            required=True,
            written_as="MOC, MTC, SMS-MO or SMS-MT",
        ),
        CdrColumn(
            field="a_party",
            column="Calling Number",
            required=True,
            written_as="international digits without +",
        ),
        CdrColumn(
            field="b_party",
            column="Called Number",
            required=True,
            written_as="international digits without +",
        ),
        CdrColumn(field="duration", column="Duration", required=True, written_as="HH:MM:SS"),
        CdrColumn(field="lac", column="LAC", required=False, written_as="decimal digits"),
        CdrColumn(field="cell_id", column="Cell ID", required=False, written_as="decimal digits"),
    ),
    codes=(
        CdrCode(column="Call Type", written="MOC", event_type="voice", direction="outgoing"),
        CdrCode(column="Call Type", written="MTC", event_type="voice", direction="incoming"),
        CdrCode(column="Call Type", written="SMS-MO", event_type="sms", direction="outgoing"),
        CdrCode(column="Call Type", written="SMS-MT", event_type="sms", direction="incoming"),
    ),
    rules=(
        "The start time is a local wall-clock time, converted with the zone the examiner "
        "declares. A repeated hour (both instants are possible), a skipped hour, or no declared "
        "zone excludes the row.",
        "The served line is the calling number for an outgoing event and the called number for "
        "an incoming one; with an unknown call type neither side is assigned.",
        "A number cell of 8 to 15 digits not starting with 0 is the international number without "
        "its +; any other cell is parsed with ident-v1 as written.",
        "LAC and cell id describe the first cell only; MCC and MNC are not stated.",
    ),
)

CDR_PROFILES: dict[CdrProfileName, CdrProfile] = {p.name: p for p in (PROFILE_A, PROFILE_B)}


# -- zones and times --------------------------------------------------------------------------


def load_zone(name: str) -> tzinfo:
    """An IANA zone, `UTC`, or a fixed offset `+HH:MM`; anything else raises CdrReadError."""
    if name[:1] in "+-" and len(name) == 6 and name[3] == ":":
        try:
            hours, minutes = int(name[1:3]), int(name[4:6])
        except ValueError:
            hours = minutes = 99
        if hours > 23 or minutes > 59:
            raise CdrReadError("invalid_time_zone", "The declared time zone is not valid.")
        delta = timedelta(hours=hours, minutes=minutes)
        return timezone(-delta if name[0] == "-" else delta)
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise CdrReadError("invalid_time_zone", "The declared time zone is not known.") from None


def check_cdr_declaration(decl: CdrDeclaration) -> None:
    """A profile A export states its own offsets, so a zone is refused; a profile B zone must
    load. (No zone for profile B is allowed: its rows are then excluded, not refused.)"""
    profile = CDR_PROFILES[decl.profile]
    if decl.time_zone is not None:
        if not profile.needs_time_zone:
            raise CdrReadError(
                "time_zone_not_applicable", "This profile's times state their own offset."
            )
        load_zone(decl.time_zone)


_ISO = re.compile(r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(Z|[+-]\d{2}:\d{2})?")
_DMY = re.compile(r"(\d{2})/(\d{2})/(\d{4}) (\d{2}):(\d{2}):(\d{2})")


@dataclass(frozen=True)
class _Time:
    status: NativeTimeStatus
    utc: datetime | None = None
    basis: CdrTimeBasis | None = None
    candidates: tuple[datetime, ...] = ()
    reason: CdrExclusion | None = None


def _wall(y: str, mo: str, d: str, h: str, mi: str, s: str) -> datetime | None:
    try:
        return datetime(int(y), int(mo), int(d), int(h), int(mi), int(s))
    except ValueError:
        return None


def _time_a(text: str) -> _Time:
    if not text:
        return _Time("absent", reason="time_absent")
    m = _ISO.fullmatch(text)
    wall = _wall(*m.groups()[:6]) if m else None
    if m is None or wall is None:
        return _Time("unreadable", reason="time_unreadable")
    off = m.group(7)
    if off is None:
        return _Time("read", reason="time_offset_missing")
    if off == "Z":
        return _Time("read", wall.replace(tzinfo=UTC), "utc_by_profile")
    hours, minutes = int(off[1:3]), int(off[4:6])
    if hours > 23 or minutes > 59:
        return _Time("unreadable", reason="time_unreadable")
    delta = timedelta(hours=hours, minutes=minutes)
    zone = timezone(-delta if off[0] == "-" else delta)
    return _Time("read", wall.replace(tzinfo=zone).astimezone(UTC), "explicit_offset")


def _time_b(text: str, zone: tzinfo | None) -> _Time:
    if not text:
        return _Time("absent", reason="time_absent")
    m = _DMY.fullmatch(text)
    wall = None if m is None else _wall(m[3], m[2], m[1], m[4], m[5], m[6])
    if wall is None:
        return _Time("unreadable", reason="time_unreadable")
    if zone is None:
        return _Time("read", reason="time_zone_undeclared")
    first, second = wall.replace(tzinfo=zone, fold=0), wall.replace(tzinfo=zone, fold=1)
    o1, o2 = first.utcoffset(), second.utcoffset()
    assert o1 is not None and o2 is not None
    u1 = (wall - o1).replace(tzinfo=UTC)
    if o1 == o2:
        return _Time("read", u1, "local_declared_zone")
    u2 = (wall - o2).replace(tzinfo=UTC)
    if o1 < o2:  # the wall time falls in a skipped hour
        return _Time("read", reason="local_time_nonexistent")
    return _Time("read", candidates=tuple(sorted((u1, u2))), reason="local_time_ambiguous")


# -- other fields -----------------------------------------------------------------------------

_SECONDS = re.compile(r"\d{1,7}")
_HMS = re.compile(r"(\d{1,3}):([0-5]\d):([0-5]\d)")
_CGI = re.compile(r"(\d{3})-(\d{2,3})-(\d{1,5})-(\d{1,9})")
_DECIMAL = re.compile(r"\d{1,9}")
_INTERNATIONAL = re.compile(r"[1-9]\d{7,14}")


def _duration(text: str, profile: CdrProfileName) -> tuple[int | None, CdrExclusion | None]:
    if not text:
        return None, "duration_absent"
    if profile == "cdr_profile_a_v1":
        return (int(text), None) if _SECONDS.fullmatch(text) else (None, "duration_unreadable")
    m = _HMS.fullmatch(text)
    if m is None:
        return None, "duration_unreadable"
    return int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]), None


def parse_number(text: str, rule: CdrNumberRule) -> ParsedPhoneNumber:
    """`ident-v1` under the profile's number rule; `original` is always the cell as written."""
    if rule == "international_digits" and _INTERNATIONAL.fullmatch(text):
        return parse_phone("+" + text).model_copy(update={"original": text})
    return parse_phone(text)


def _cgi(role: Literal["first", "last"], text: str) -> CdrTower:
    if not text:
        return CdrTower(role=role, status="absent")
    m = _CGI.fullmatch(text)
    if m is None:
        return CdrTower(role=role, status="unreadable")
    return CdrTower(role=role, status="read", mcc=m[1], mnc=m[2], lac=m[3], cell_id=m[4])


def _lac_ci(lac: str, ci: str) -> CdrTower:
    if not lac and not ci:
        return CdrTower(role="first", status="absent")
    if _DECIMAL.fullmatch(lac) and _DECIMAL.fullmatch(ci):
        return CdrTower(role="first", status="read", lac=lac, cell_id=ci)
    return CdrTower(role="first", status="unreadable")


def _code(profile: CdrProfile, column: str, text: str) -> CdrCode | None:
    return next((c for c in profile.codes if c.column == column and c.written == text), None)


# -- reading ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Layout:
    header: list[str]
    at: dict[CdrField, int]


def _layout(header: list[str], profile: CdrProfile) -> _Layout:
    if len(header) != len(set(header)):
        raise CdrReadError("profile_mismatch", "The header repeats a column name.")
    at: dict[CdrField, int] = {}
    for c in profile.columns:
        if c.column in header:
            at[c.field] = header.index(c.column)
        elif c.required:
            raise CdrReadError(
                "profile_mismatch", "A column the profile requires is not in the file's header."
            )
    return _Layout(header, at)


def _kind(
    cells: dict[CdrField, str], profile: CdrProfile
) -> tuple[CdrEventType | None, CdrDirection | None, str, str]:
    """Event type, direction, and the served and other number cells as written."""
    if profile.name == "cdr_profile_a_v1":
        d = _code(profile, "direction", cells.get("direction", ""))
        s = _code(profile, "service", cells.get("service", ""))
        return (
            s.event_type if s else None,
            d.direction if d else None,
            cells.get("served_number", ""),
            cells.get("other_number", ""),
        )
    c = _code(profile, "Call Type", cells.get("call_type", ""))
    direction = c.direction if c else None
    a, b = cells.get("a_party", ""), cells.get("b_party", "")
    served, other = (a, b) if direction == "outgoing" else (b, a)
    return (c.event_type if c else None), direction, served, other


def _number(
    text: str,
    rule: CdrNumberRule,
    missing: CdrExclusion,
    note: CdrNote,
    reasons: list[CdrExclusion],
    notes: list[CdrNote],
) -> ParsedPhoneNumber | None:
    if not text.strip():
        reasons.append(missing)
        return None
    p = parse_number(text, rule)
    if p.status != "e164":
        notes.append(note)
    return p


def _towers(cells: dict[CdrField, str], profile: CdrProfile) -> tuple[CdrTower, ...]:
    if profile.name == "cdr_profile_a_v1":
        roles: tuple[tuple[Literal["first", "last"], CdrField], ...] = (
            ("first", "first_cell"),
            ("last", "last_cell"),
        )
        return tuple(_cgi(role, cells[f]) for role, f in roles if f in cells)
    if "lac" in cells or "cell_id" in cells:
        return (_lac_ci(cells.get("lac", ""), cells.get("cell_id", "")),)
    return ()


def _normalize(
    cells: dict[CdrField, str], profile: CdrProfile, zone: tzinfo | None
) -> tuple[_Time, CdrRecord]:
    """Everything but the position fields (filled by the caller)."""
    reasons: list[CdrExclusion] = []
    notes: list[CdrNote] = []
    t = (
        _time_a(cells.get("start_time", ""))
        if profile.name == "cdr_profile_a_v1"
        else _time_b(cells.get("start_time", ""), zone)
    )
    if t.reason is not None:
        reasons.append(t.reason)
    event_type, direction, served_text, other_text = _kind(cells, profile)
    if event_type is None:
        reasons.append("event_type_unknown")
    if direction is None:
        reasons.append("direction_unknown")
    served = other = None
    if direction is not None:  # with no direction, neither side of profile B can be assigned
        rule = profile.number_rule
        served = _number(
            served_text, rule, "served_number_missing", "served_number_not_e164", reasons, notes
        )
        other = _number(
            other_text, rule, "other_number_missing", "other_number_not_e164", reasons, notes
        )
    duration, why = _duration(cells.get("duration", ""), profile.name)
    if why is not None:
        reasons.append(why)
    towers = _towers(cells, profile)
    if any(x.status == "unreadable" for x in towers):
        notes.append("tower_unreadable")
    record = CdrRecord(
        record_index=0,
        source_line=2,
        native_time="",
        raw=(),
        reasons=tuple(reasons),
        notes=tuple(notes),
        event_type=event_type,
        direction=direction,
        served=served,
        other=other,
        number_rule=profile.number_rule,
        start_utc=t.utc,
        time_basis=t.basis,
        candidate_utc=t.candidates,
        duration_s=duration,
        towers=towers,
    )
    return t, record


@dataclass(frozen=True)
class CdrRead:
    """A CDR exhibit's rows, and for each its record-time status (`read`: the cell is a time
    under the profile) for the artifact table."""

    records: tuple[CdrRecord, ...]
    time_status: tuple[NativeTimeStatus, ...]


def read_cdr(data: bytes, decl: CdrDeclaration) -> CdrRead:
    """Every row of a CDR export in file order under the declared profile."""
    check_cdr_declaration(decl)
    profile = CDR_PROFILES[decl.profile]
    zone = load_zone(decl.time_zone) if decl.time_zone else None
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise CdrReadError("unusable_content", "The file is not UTF-8 text.") from None
    reader = csv.reader(io.StringIO(text, newline=""))
    records: list[CdrRecord] = []
    statuses: list[NativeTimeStatus] = []
    try:
        header = next(reader, None)
        if header is None:
            raise CdrReadError("unusable_content", "The file has no header row.")
        layout = _layout(header, profile)
        names = {c.field: c.column for c in profile.columns}
        line = reader.line_num
        for row in reader:
            start, line = line + 1, reader.line_num
            if not row:
                continue
            if len(records) >= CDR_ROWS_MAX:
                raise CdrReadError(
                    "too_many_records", f"A CDR export holds at most {CDR_ROWS_MAX} rows."
                )
            cells = {f: row[i] for f, i in layout.at.items() if i < len(row)}
            native_time = cells.get("start_time", "")
            record_id = cells.get("record_id") or None
            if len(native_time) > NATIVE_TIME_MAX or (record_id and len(record_id) > _ID_MAX):
                raise CdrReadError("unusable_content", "A mapped cell is too long.")
            raw = tuple(
                CdrRawCell(
                    field=f,
                    column=names[f],
                    value=v[:CDR_CELL_MAX],
                    truncated=len(v) > CDR_CELL_MAX,
                )
                for f, v in cells.items()
            )
            t, rec = _normalize(cells, profile, zone)
            if len(row) != len(header):
                # Cells may be shifted, so nothing but the position and raw cells is kept.
                rec = CdrRecord(
                    record_index=0,
                    source_line=2,
                    native_time="",
                    raw=(),
                    reasons=("row_malformed",),
                )
                t = _Time("unreadable" if native_time else "absent")
            records.append(
                rec.model_copy(
                    update={
                        "record_index": len(records),
                        "source_line": start,
                        "native_record_id": record_id,
                        "native_time": native_time,
                        "raw": raw,
                    }
                )
            )
            statuses.append(t.status)
    except csv.Error:
        raise CdrReadError("unusable_content", "The file is not readable CSV.") from None
    if not records:
        raise CdrReadError("unusable_content", "The file has no records.")
    return CdrRead(tuple(records), tuple(statuses))


def normalized(records: Sequence[CdrRecord]) -> list[CdrRecord]:
    """The rows that are call events under their profile (before case-level duplicates)."""
    return [r for r in records if not r.reasons]
