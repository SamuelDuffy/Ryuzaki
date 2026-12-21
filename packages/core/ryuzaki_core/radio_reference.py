"""Tower and BSSID reference lookup (competitor gap 10, experimental).

`load_reference` reads one offline reference folder (`reference.json` plus its CSV), verifies the
CSV against the manifest's hash and refuses the whole reference when any row is malformed (a
reference that silently drops rows would turn a known key into `absent`). `lookup` reads one key
per input record and returns the reference records for it with an explicit state. Nothing is
fetched, guessed, snapped or merged: conflicting records are all listed, a precision that is not
stated stays not stated, and a reference location is never a device position.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from pydantic import ValidationError

from .schemas.artifacts import ArtifactRef
from .schemas.clocks import DeviceLogDeclaration, DeviceRecord
from .schemas.radio_reference import (
    LOOKUP_LINKS_MAX,
    REFERENCE_COLUMNS,
    REFERENCE_RECORDS_MAX,
    EventTimeStatus,
    KeyConversion,
    LookupDeclaration,
    LookupRow,
    LookupState,
    ReferenceLink,
    ReferenceManifest,
    ReferenceProvenance,
    ReferenceRecord,
    StaleReason,
)
from .sectors import SectorError, _instants, _local, _text, load_zone

RADIO_LOOKUP_REVISION = "1"
MANIFEST_NAME = "reference.json"
LIMITS = (
    "reference_location_only",
    "not_a_device_position",
    "no_person_attribution",
    "reference_may_be_partial",
    "precision_as_stated_by_the_reference",
    "observed_dates_as_stated_by_the_reference",
)
_DECIMAL = re.compile(r"^-?\d{1,3}(\.\d{1,10})?$")
_HEX = "[0-9A-Fa-f]"
_BSSID_SEP = re.compile(rf"^{_HEX}{{2}}([:-]){_HEX}{{2}}(\1{_HEX}{{2}}){{4}}$")
_BSSID_BARE = re.compile(rf"^{_HEX}{{12}}$")
_BSSID_DOTTED = re.compile(rf"^{_HEX}{{4}}\.{_HEX}{{4}}\.{_HEX}{{4}}$")
_ROWS_REPORTED = 10


class ReferenceError(ValueError):
    """The reference can't be used. `code` is fixed text; `lines` are the rejected CSV lines
    (numbers only, never values)."""

    def __init__(self, code: str, message: str, lines: tuple[int, ...] = ()) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.lines = lines


# -- keys -------------------------------------------------------------------------------------


def bssid_key(written: str) -> tuple[str | None, tuple[KeyConversion, ...]]:
    """The lower-case colon form of a BSSID as written, and the conversions that took (None
    when the value is not a 48-bit address in one of the three common forms). Never trimmed."""
    if _BSSID_SEP.match(written):
        hexes = re.sub("[:-]", "", written)
    elif _BSSID_BARE.match(written) or _BSSID_DOTTED.match(written):
        hexes = written.replace(".", "")
    else:
        return None, ()
    conv: list[KeyConversion] = []
    if "-" in written or _BSSID_BARE.match(written):
        conv.append("bssid_separators_normalised")
    if "." in written:
        conv.append("bssid_dotted_groups")
    if hexes != hexes.lower():
        conv.append("bssid_lowercased")
    low = hexes.lower()
    return ":".join(low[i : i + 2] for i in range(0, 12, 2)), tuple(conv)


def cell_key(parts: Sequence[str]) -> tuple[str | None, bool]:
    """(`site/sector` as written, invalid). One part must already hold `site/sector`; two parts
    are joined. A missing part gives (None, False); a part that holds a `/` of its own (two
    parts), or one part that is not exactly one `/` between two values, is invalid."""
    if any(not p for p in parts):
        return None, False
    if len(parts) == 1:
        site, slash, sector = parts[0].partition("/")
        return (
            (parts[0], False) if slash and site and sector and "/" not in sector else (None, True)
        )
    if any("/" in p for p in parts):
        return None, True
    return "/".join(parts), False


# -- the reference ----------------------------------------------------------------------------


@dataclass(frozen=True)
class LoadedReference:
    provenance: ReferenceProvenance
    records: tuple[ReferenceRecord, ...]
    lines: tuple[str, ...]
    """The CSV text of each record, as written (parallel to `records`)."""
    by_key: Mapping[tuple[str, str], tuple[int, ...]] = field(default_factory=dict)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _manifest(folder: Path) -> tuple[ReferenceManifest, bytes, bytes]:
    try:
        raw = (folder / MANIFEST_NAME).read_bytes()
    except OSError:
        raise ReferenceError("reference_missing", "No reference is installed.") from None
    try:
        manifest = ReferenceManifest.model_validate(json.loads(raw.decode("utf-8")))
    except (UnicodeDecodeError, ValueError, ValidationError):
        raise ReferenceError(
            "manifest_unreadable", "The reference manifest is not valid."
        ) from None
    try:
        data = (folder / manifest.data_file).read_bytes()
    except OSError:
        raise ReferenceError("data_missing", "The reference data file is missing.") from None
    if _sha(data) != manifest.data_sha256:
        raise ReferenceError("data_changed", "The reference data does not match its manifest.")
    return manifest, raw, data


def _record(cells: list[str], line: int, snapshot: date) -> ReferenceRecord | None:
    rid, kind, key_w, lat_w, lon_w, prec_w, first_w, last_w, source = cells
    if kind not in ("cell", "bssid") or not _DECIMAL.match(lat_w) or not _DECIMAL.match(lon_w):
        return None
    key = bssid_key(key_w)[0] if kind == "bssid" else cell_key([key_w])[0]
    try:
        first, last = date.fromisoformat(first_w), date.fromisoformat(last_w)
        prec = float(prec_w) if prec_w else None
        if prec is not None and not (math.isfinite(prec) and prec > 0):
            return None
        if key is None or last > snapshot:
            return None
        return ReferenceRecord(
            line=line,
            record_id=rid,
            key_type=kind,
            key=key,
            key_written=key_w,
            lat=float(lat_w),
            lon=float(lon_w),
            lat_written=lat_w,
            lon_written=lon_w,
            precision_status="stated" if prec is not None else "not_stated",
            precision_m=prec,
            first_seen=first,
            last_seen=last,
            source=source,
        )
    except (ValueError, ValidationError):
        return None


def _rows(data: bytes) -> list[tuple[int, list[str], str]]:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ReferenceError("data_unreadable", "The reference data is not UTF-8 CSV.") from None
    physical = text.splitlines()
    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        header = next(reader, None)
        if header is None or tuple(header) != REFERENCE_COLUMNS:
            raise ReferenceError("header_mismatch", "The reference header is not the v1 header.")
        out: list[tuple[int, list[str], str]] = []
        for cells in reader:
            line = reader.line_num
            if cells:
                out.append((line, cells, physical[line - 1] if line <= len(physical) else ""))
    except csv.Error:
        raise ReferenceError("data_unreadable", "The reference data is not readable CSV.") from None
    if len(out) > REFERENCE_RECORDS_MAX:
        raise ReferenceError("too_many_records", "The reference has more records than one holds.")
    return out


def load_reference(folder: Path) -> LoadedReference:
    """The reference in `folder`, verified, or `ReferenceError` (fixed code, line numbers)."""
    manifest, raw, data = _manifest(folder)
    records: list[ReferenceRecord] = []
    lines: list[str] = []
    rejected: list[int] = []
    seen: set[str] = set()
    for line, cells, written in _rows(data):
        rec = _record(cells, line, manifest.snapshot_date) if len(cells) == 9 else None
        if rec is None or rec.record_id in seen:
            rejected.append(line)
            continue
        seen.add(rec.record_id)
        records.append(rec)
        lines.append(written)
    if rejected:
        raise ReferenceError(
            "rows_rejected",
            "The reference has malformed rows and is not loaded.",
            tuple(rejected[:_ROWS_REPORTED]),
        )
    by_key: dict[tuple[str, str], list[int]] = {}
    for i, r in enumerate(records):
        by_key.setdefault((r.key_type, r.key), []).append(i)
    provenance = ReferenceProvenance(
        reference_id=manifest.reference_id,
        revision=manifest.revision,
        snapshot_date=manifest.snapshot_date,
        datum=manifest.datum,
        cell_key_form=manifest.cell_key_form,
        stale_after_days=manifest.stale_after_days,
        licence=manifest.licence,
        synthetic=manifest.synthetic,
        data_sha256=manifest.data_sha256,
        manifest_sha256=_sha(raw),
        n_records=len(records),
        n_cell=sum(r.key_type == "cell" for r in records),
        n_bssid=sum(r.key_type == "bssid" for r in records),
    )
    return LoadedReference(
        provenance, tuple(records), tuple(lines), {k: tuple(v) for k, v in by_key.items()}
    )


# -- lookup -----------------------------------------------------------------------------------


def _event_time(
    rec: DeviceRecord, log: DeviceLogDeclaration, zone_name: str | None
) -> tuple[EventTimeStatus, list[datetime]]:
    if log.time_format == "seconds":
        return "time_not_wall_clock", []
    if rec.native_time_status != "read" or rec.native_seconds is None:
        return ("time_absent" if rec.native_time_status == "absent" else "time_unreadable"), []
    if zone_name is None:
        return "time_zone_undeclared", []
    instants, gap = _instants(_local(rec.native_seconds), load_zone(zone_name))
    return ("local_time_nonexistent", []) if gap else ("compared", instants)


def _stale(
    r: ReferenceRecord, p: ReferenceProvenance, times: list[datetime]
) -> tuple[StaleReason, ...]:
    window = timedelta(days=p.stale_after_days)
    out: list[StaleReason] = []
    if r.last_seen < p.snapshot_date - window:
        out.append("not_seen_within_window_of_snapshot")
    if times and max(times).date() < r.first_seen:
        out.append("event_before_first_seen")
    if times and min(times).date() > r.last_seen + window:
        out.append("event_after_last_seen")
    return tuple(out)


def _state(found: Sequence[ReferenceRecord], links: Sequence[ReferenceLink]) -> LookupState:
    if not found:
        return "absent"
    if len({(r.lat, r.lon, r.precision_m) for r in found}) > 1:
        return "conflicting"
    return "stale" if all(link.stale_reasons for link in links) else "known"


def _key(
    decl: LookupDeclaration, cells: Mapping[str, str]
) -> tuple[str | None, str | None, tuple[KeyConversion, ...], bool]:
    """(written, compared, conversions, invalid)."""
    parts = [cells[c] for c in decl.key_columns]
    written = "/".join(parts) if decl.key_type == "cell" else parts[0]
    if decl.key_type == "bssid":
        if not parts[0]:
            return None, None, (), False
        key, conv = bssid_key(parts[0])
        return written, key, conv, key is None
    key, invalid = cell_key(parts)
    return (written if any(parts) else None), key, (), invalid


def lookup(
    *,
    ref: LoadedReference,
    source_index: int,
    decl: LookupDeclaration,
    log: DeviceLogDeclaration,
    records: Sequence[DeviceRecord],
    cells: Sequence[Mapping[str, str]],
) -> list[LookupRow]:
    """One row per input record, in record order. Links index `ref.records` until `finish`."""
    if len(records) != len(cells):
        raise SectorError("source_changed", "An exhibit changed while it was read.")
    if decl.time_zone is not None:
        load_zone(decl.time_zone)
    rows: list[LookupRow] = []
    for rec, c in zip(records, cells, strict=True):
        written, key, conv, invalid = _key(decl, c)
        status, times = _event_time(rec, log, decl.time_zone)
        links: list[ReferenceLink] = []
        found: list[ReferenceRecord] = []
        state: LookupState
        if invalid:
            state = "key_invalid"
        elif key is None:
            state = "key_missing"
        else:
            for i in ref.by_key.get((decl.key_type, key), ())[:LOOKUP_LINKS_MAX]:
                r = ref.records[i]
                found.append(r)
                links.append(
                    ReferenceLink(record_index=i, stale_reasons=_stale(r, ref.provenance, times))
                )
            state = _state(found, links)
        rows.append(
            LookupRow(
                ref=ArtifactRef.from_device_record_ref(rec.ref),
                source=source_index,
                key_type=decl.key_type,
                key_written=written,
                key=key,
                conversions=conv,
                event_time_status=status,
                time_utc=tuple(_text(t) for t in times),
                state=state,
                links=tuple(links),
            )
        )
    return rows


def finish(
    ref: LoadedReference, rows: Sequence[LookupRow]
) -> tuple[tuple[LookupRow, ...], tuple[ReferenceRecord, ...]]:
    """The rows with their links re-indexed into the linked records only, in line order."""
    used = sorted({link.record_index for r in rows for link in r.links})
    at = {i: j for j, i in enumerate(used)}
    out = tuple(
        r.model_copy(
            update={
                "links": tuple(
                    link.model_copy(update={"record_index": at[link.record_index]})
                    for link in r.links
                )
            }
        )
        for r in rows
    )
    return out, tuple(ref.records[i] for i in used)
