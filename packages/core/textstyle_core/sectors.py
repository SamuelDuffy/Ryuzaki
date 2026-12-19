"""Historical cell-sector record consistency (BT05, experimental).

Joins carrier event records to the inventory rows valid at each event's time. Everything is
three-valued: an event time is an interval (its declared resolution, one interval per UTC
instant its local time can mean at a clock change), an inventory boundary is an interval (the
instants its local time can mean), and a row is `in` force only when the whole event interval
lies inside the whole period. Anything else that matters is reported as ambiguous or abstained
with a fixed reason; nothing is guessed, and no cell value is put in an error.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .ingest.device_records import NATIVE_EPOCH, native_seconds
from .schemas.clocks import DeviceLogDeclaration, DeviceRecord
from .schemas.sectors import (
    SECTOR_LINKS_MAX,
    InventoryLink,
    LinkRole,
    Reason,
    SectorCheckRow,
    SectorCoverage,
    SectorEventDeclaration,
    SectorInventoryDeclaration,
    SectorInventoryRow,
    SectorsPayload,
    UnresolvedReason,
    Verdict,
)

SECTORS_REVISION = "1"
LIMITS = (
    "sector_records_only",
    "not_a_handset_location",
    "no_person_attribution",
    "inventory_may_be_partial",
    "effective_dates_as_declared",
    "time_zones_as_declared",
)
_UTC = UTC
Cells = Mapping[str, str]


class SectorError(ValueError):
    """The inputs can't be checked. `code` is fixed text; nothing from the files is echoed."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def load_zone(name: str) -> tzinfo:
    """An IANA zone or a fixed offset `+HH:MM`; anything else is an error (never guessed)."""
    if name[:1] in "+-" and len(name) == 6:
        hours, minutes = int(name[1:3]), int(name[4:6])
        if hours > 23 or minutes > 59:
            raise SectorError("invalid_time_zone", "A declared time zone offset is not valid.")
        delta = timedelta(hours=hours, minutes=minutes)
        return timezone(-delta if name[0] == "-" else delta)
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise SectorError("invalid_time_zone", "A declared time zone is not known.") from None


def read_columns(data: bytes, columns: Sequence[str]) -> list[dict[str, str]]:
    """The named columns of each record, in the device-log reader's record order (header on
    line 1, blank rows skipped). A missing column is `declaration_mismatch`."""
    try:
        text = data.decode("utf-8-sig")
        reader = csv.reader(io.StringIO(text, newline=""))
        header = next(reader, None) or []
        if len(header) != len(set(header)) or any(c not in header for c in columns):
            raise SectorError(
                "declaration_mismatch", "A declared column is not in the file's header."
            )
        at = {c: header.index(c) for c in columns}
        return [
            {c: (row[i] if i < len(row) else "") for c, i in at.items()} for row in reader if row
        ]
    except (UnicodeDecodeError, csv.Error):
        raise SectorError("unusable_content", "The file is not readable CSV.") from None


# -- time -------------------------------------------------------------------------------------


def _local(seconds: float) -> datetime:
    return NATIVE_EPOCH + timedelta(microseconds=round(seconds * 1_000_000))


def _instants(naive: datetime, zone: tzinfo) -> tuple[list[datetime], bool]:
    """The UTC instants a local wall-clock reading can mean (two when it repeats at a clock
    change), and whether the reading does not exist (a gap; both readings are then returned
    as the bounds of the uncertainty)."""
    first, second = naive.replace(tzinfo=zone, fold=0), naive.replace(tzinfo=zone, fold=1)
    o1, o2 = first.utcoffset(), second.utcoffset()
    assert o1 is not None and o2 is not None
    u1 = (naive - o1).replace(tzinfo=_UTC)
    if o1 == o2:
        return [u1], False
    u2 = (naive - o2).replace(tzinfo=_UTC)
    return sorted([u1, u2]), o1 < o2


def _text(t: datetime) -> str:
    base = t.strftime("%Y-%m-%d %H:%M:%S")
    return f"{base}.{t.microsecond:06d}".rstrip("0") if t.microsecond else base


def _interval(c: datetime, decl: DeviceLogDeclaration) -> tuple[datetime, datetime]:
    res = timedelta(seconds=decl.resolution_s)
    return (c, c + res) if decl.rounding == "floor" else (c - res / 2, c + res / 2)


@dataclass(frozen=True)
class _Row:
    out: SectorInventoryRow
    lo_from: datetime | None
    hi_from: datetime | None
    lo_to: datetime | None
    hi_to: datetime | None
    """No `lo_to`: still in force. No `lo_from`: unresolved (or no zone declared)."""


def _build_inventory(
    records: Sequence[DeviceRecord],
    cells: Sequence[Cells],
    decl: SectorInventoryDeclaration,
    log: DeviceLogDeclaration,
    zone: tzinfo | None,
) -> list[_Row]:
    rows: list[_Row] = []
    for rec, c in zip(records, cells, strict=True):
        written_to = c[decl.effective_to_column]
        reason: UnresolvedReason | None = None
        start: tuple[datetime, datetime] | None = None
        end: tuple[datetime, datetime] | None = None
        if rec.native_time_status != "read" or rec.native_seconds is None:
            reason = "missing_start" if rec.native_time_status == "absent" else "unreadable_period"
        elif zone is not None:
            ins, _ = _instants(_local(rec.native_seconds), zone)
            start = (ins[0], ins[-1])
        if written_to and reason is None:
            value = native_seconds(written_to, log.time_format)
            if value is None:
                reason = "unreadable_period"
            elif zone is not None:
                ins, _ = _instants(_local(value), zone)
                end = (ins[0], ins[-1])
        if (
            reason is None
            and decl.status_column is not None
            and c[decl.status_column] in decl.unresolved_values
        ):
            reason = "flagged_status"
        if reason is None and start is not None and end is not None and end[1] <= start[0]:
            reason = "unreadable_period"  # an end that is not after the start is not a period
        resolved = reason is None
        out = SectorInventoryRow(
            ref=rec.ref,
            site=c[decl.site_column],
            sector=c[decl.sector_column],
            entity=(c[decl.entity_column] or None) if decl.entity_column else None,
            effective_from_text=rec.ref.native_time or None,
            effective_to_text=written_to or None,
            from_utc=_text(start[0]) if start and resolved else None,
            to_utc=_text(end[0]) if end and resolved else None,
            period="resolved" if resolved else "unresolved",
            unresolved_reason=reason,
            source_text=(c[decl.source_column] or None) if decl.source_column else None,
        )
        usable = resolved and start is not None
        rows.append(
            _Row(
                out,
                start[0] if usable and start else None,
                start[1] if usable and start else None,
                end[0] if usable and end else None,
                end[1] if usable and end else None,
            )
        )
    return rows


def _state(a: datetime, b: datetime, r: _Row) -> str:
    """`in` (the whole event interval lies inside the whole period), `out` (none of it can),
    or `maybe` (it touches a boundary's uncertainty)."""
    assert r.lo_from is not None and r.hi_from is not None
    if b <= r.lo_from:
        return "out"
    if r.hi_to is not None and a >= r.hi_to:
        return "out"
    if a >= r.hi_from and (r.lo_to is None or b <= r.lo_to):
        return "in"
    return "maybe"


@dataclass(frozen=True)
class _Outcome:
    verdict: Verdict
    reasons: tuple[Reason, ...]
    links: tuple[tuple[int, LinkRole], ...] = ()


def _judge(
    a: datetime, b: datetime, site: str, sector: str, inv: Sequence[_Row], has_entity: bool
) -> _Outcome:
    same_site = [i for i, r in enumerate(inv) if r.out.site == site]
    same = [i for i in same_site if inv[i].out.sector == sector]
    resolved = [i for i in same if inv[i].lo_from is not None]
    unresolved = [i for i in same if inv[i].out.period == "unresolved"]
    states = {i: _state(a, b, inv[i]) for i in resolved}
    inside = [i for i in resolved if states[i] == "in"]
    maybe = [i for i in resolved if states[i] == "maybe"]
    pending: tuple[tuple[int, LinkRole], ...] = tuple((i, "unresolved") for i in unresolved)
    if inside:
        links: tuple[tuple[int, LinkRole], ...] = tuple((i, "valid_at_time") for i in inside)
        if len(inside) > 1:
            entities = {inv[i].out.entity for i in inside}
            reason: Reason = (
                "conflicting_inventory_rows"
                if has_entity and len(entities) > 1
                else "overlapping_effective_dates"
            )
            return _Outcome("ambiguous", (reason,), links)
        return _Outcome("agrees", ("valid_at_time",), links)
    if maybe:
        uncertain: tuple[tuple[int, LinkRole], ...] = tuple(
            (i, "uncertain_boundary") for i in maybe
        )
        return _Outcome("ambiguous", ("boundary_uncertain",), uncertain + pending)
    if unresolved:
        return _Outcome("ambiguous", ("unresolved_inventory_change",), pending)
    if not same_site:
        return _Outcome("abstained", ("site_not_in_inventory",))
    starts = [r.lo_from for r in inv if r.lo_from is not None]
    ends = [r.hi_to for r in inv if r.lo_from is not None]
    if starts and b <= min(starts):
        return _Outcome("abstained", ("before_inventory_history",))
    if ends and all(e is not None for e in ends) and a >= max(e for e in ends if e is not None):
        return _Outcome("abstained", ("after_inventory_history",))
    if not resolved:
        return _Outcome("disagrees", ("sector_not_documented",))
    others: tuple[tuple[int, LinkRole], ...] = tuple((i, "same_identifier") for i in resolved)
    if all(b <= (inv[i].lo_from or b) for i in resolved):
        return _Outcome("disagrees", ("period_not_started",), others)
    if all(inv[i].hi_to is not None and a >= (inv[i].hi_to or a) for i in resolved):
        return _Outcome("disagrees", ("period_ended",), others)
    return _Outcome("ambiguous", ("history_gap",), others)


def _merge(first: _Outcome, second: _Outcome) -> _Outcome:
    links = tuple(dict.fromkeys(first.links + second.links))
    if (first.verdict, first.reasons) == (second.verdict, second.reasons):
        return _Outcome(first.verdict, first.reasons, links)
    return _Outcome("ambiguous", ("time_zone_ambiguous",), links)


def check_sectors(
    *,
    events: Sequence[DeviceRecord],
    event_cells: Sequence[Cells],
    event_decl: SectorEventDeclaration,
    event_log: DeviceLogDeclaration,
    inventory: Sequence[DeviceRecord],
    inventory_cells: Sequence[Cells],
    inventory_decl: SectorInventoryDeclaration,
    inventory_log: DeviceLogDeclaration,
) -> SectorsPayload:
    if len(events) != len(event_cells) or len(inventory) != len(inventory_cells):
        raise SectorError("source_changed", "An exhibit changed while it was read.")
    if "seconds" in (event_log.time_format, inventory_log.time_format):
        raise SectorError("time_not_wall_clock", "A counter is not a wall-clock time.")
    event_zone = load_zone(event_decl.time_zone) if event_decl.time_zone else None
    inv_zone = load_zone(inventory_decl.time_zone) if inventory_decl.time_zone else None
    inv = _build_inventory(inventory, inventory_cells, inventory_decl, inventory_log, inv_zone)
    has_entity = inventory_decl.entity_column is not None
    rows: list[SectorCheckRow] = []
    for rec, c in zip(events, event_cells, strict=True):
        site, sector = c[event_decl.site_column], c[event_decl.sector_column]
        utc: tuple[str, ...] = ()
        outcome: _Outcome
        if rec.native_time_status != "read" or rec.native_seconds is None:
            why: Reason = "time_absent" if rec.native_time_status == "absent" else "time_unreadable"
            outcome = _Outcome("abstained", (why,))
        elif not site or not sector:
            outcome = _Outcome("abstained", ("identifier_missing",))
        elif event_zone is None or inv_zone is None:
            outcome = _Outcome("abstained", ("time_zone_undeclared",))
        else:
            instants, gap = _instants(_local(rec.native_seconds), event_zone)
            if gap:
                outcome = _Outcome("abstained", ("local_time_nonexistent",))
            else:
                utc = tuple(_text(t) for t in instants)
                parts = [
                    _judge(*_interval(t, event_log), site, sector, inv, has_entity)
                    for t in instants
                ]
                outcome = parts[0]
                for nxt in parts[1:]:
                    outcome = _merge(outcome, nxt)
        rows.append(
            SectorCheckRow(
                ref=rec.ref,
                site=site or None,
                sector=sector or None,
                time_utc=utc,
                verdict=outcome.verdict,
                reasons=outcome.reasons,
                links=tuple(InventoryLink(inventory_index=i, role=r) for i, r in outcome.links)[
                    :SECTOR_LINKS_MAX
                ],
            )
        )
    usable = [r for r in inv if r.lo_from is not None and r.hi_from is not None]
    open_ended = any(r.lo_to is None for r in usable)
    ends = [r.hi_to for r in usable if r.hi_to is not None]
    coverage = SectorCoverage(
        n_rows=len(inv),
        n_resolved=sum(r.out.period == "resolved" for r in inv),
        n_unresolved=sum(r.out.period == "unresolved" for r in inv),
        n_sites=len({r.out.site for r in inv}),
        documented_from_utc=_text(min(r.lo_from for r in usable if r.lo_from)) if usable else None,
        documented_to_utc=_text(max(ends)) if usable and not open_ended and ends else None,
        open_ended=open_ended,
    )
    return SectorsPayload(
        events=event_decl,
        inventory_declaration=inventory_decl,
        rows=tuple(rows),
        inventory=tuple(r.out for r in inv),
        coverage=coverage,
        limits=LIMITS,
    )
