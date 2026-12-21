"""Tower and BSSID reference lookup contracts (competitor gap 10, experimental).

One versioned, offline reference file says where a cell (named by the site and sector a carrier
record writes) or a Wi-Fi access point (named by its BSSID) is placed, with a precision radius
and the dates it was observed. A lookup reads the key from each record of a case record exhibit
and returns, per record, the reference records for that key with an explicit state:
`known`, `conflicting`, `stale`, `absent`, `key_missing` or `key_invalid`.

A reference location is where the REFERENCE places the transmitter, with its stated precision.
It is never a device position and never an attribution to a person (stated in the payload as
`scope`, `excludes` and `statement`). Every lookup names the reference it was read from
(`ReferenceProvenance`: id, revision, snapshot date, licence, whether it is synthetic, and the
hashes of its files), and every reference record names its line in that file, so a coordinate
link replays to the record and its provenance. Nothing is fetched online.

The import format (`radio-reference-v1`) is a manifest `reference.json` (`ReferenceManifest`)
beside one CSV with exactly the header `REFERENCE_COLUMNS`; see docs/notes/w7-tower-lookup.md.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import Field, model_validator

from .artifacts import ArtifactRef
from .evidence import EVIDENCE_FILE_ID_PATTERN, SHA256_PATTERN, AnalysisResult, _Frozen
from .sectors import TIME_ZONE_PATTERN

REFERENCE_FORMAT: Literal["radio-reference-v1"] = "radio-reference-v1"
RADIO_LOOKUP_FEATURE = "radio_reference_lookup"
RADIO_LOOKUP_PAYLOAD_VERSION: Literal["radio-lookup-v1"] = "radio-lookup-v1"
REFERENCE_COLUMNS = (
    "record_id",
    "key_type",
    "key",
    "lat",
    "lon",
    "precision_m",
    "first_seen",
    "last_seen",
    "source",
)
REFERENCE_ID_PATTERN = r"^[a-z0-9][a-z0-9._-]{0,63}$"
REFERENCE_RECORDS_MAX = 200_000
LOOKUP_RECORDS_MAX = 5_000
LOOKUP_SOURCES_MAX = 4
LOOKUP_LINKS_MAX = 10
REFERENCE_VALUE_MAX = 100

KeyType = Literal["cell", "bssid"]
"""`cell`: the site and sector a carrier record names, joined as `site/sector` (the manifest's
`cell_key_form`), matched exactly as written. `bssid`: a 48-bit Wi-Fi access point address,
compared in lower-case colon form."""
LookupState = Literal["known", "conflicting", "stale", "absent", "key_missing", "key_invalid"]
"""`known`: the reference has the key and every record for it states the same coordinates and
precision, and at least one is current. `conflicting`: records for the key state other
coordinates or another precision (all are listed). `stale`: one location, but every record for
it is out of date (see `StaleReason`). `absent`: the reference has no record for the key (the
reference may be partial: absence is not evidence that the transmitter did not exist).
`key_missing`: the record has no key value. `key_invalid`: the value is not a key of its type."""
StaleReason = Literal[
    "not_seen_within_window_of_snapshot",
    "event_before_first_seen",
    "event_after_last_seen",
]
"""`not_seen_within_window_of_snapshot`: last observed more than `stale_after_days` before the
reference's snapshot date. `event_before_first_seen`: the record's time is before the reference
first observed the key. `event_after_last_seen`: the record's time is more than
`stale_after_days` after the reference last observed it."""
EventTimeStatus = Literal[
    "compared",
    "time_absent",
    "time_unreadable",
    "time_not_wall_clock",
    "time_zone_undeclared",
    "local_time_nonexistent",
]
"""Whether the record's time was compared with the observed dates, or why not (the snapshot rule
still applies)."""
KeyConversion = Literal["bssid_lowercased", "bssid_separators_normalised", "bssid_dotted_groups"]
PrecisionStatus = Literal["stated", "not_stated"]
"""A record whose precision is not stated is listed but never drawn: no area can be drawn and a
point would claim a precision the reference does not give."""


class ReferenceManifest(_Frozen):
    """`reference.json`: what the reference is and the hash of its one CSV file."""

    format: Literal["radio-reference-v1"]
    reference_id: str = Field(pattern=REFERENCE_ID_PATTERN)
    revision: str = Field(pattern=r"^[A-Za-z0-9._-]{1,40}$")
    snapshot_date: date
    """The date the reference's content was taken (its observations end on or before it)."""
    datum: str = Field(min_length=1, max_length=40)
    cell_key_form: Literal["site/sector"]
    stale_after_days: int = Field(ge=1, le=36_500)
    licence: str = Field(min_length=1, max_length=200)
    synthetic: bool
    data_file: str = Field(pattern=r"^[A-Za-z0-9._-]{1,80}\.csv$")
    data_sha256: str = Field(pattern=SHA256_PATTERN)


class ReferenceProvenance(_Frozen):
    """The reference a lookup was read from: the manifest plus the hashes it was verified by."""

    format: Literal["radio-reference-v1"] = REFERENCE_FORMAT
    reference_id: str = Field(pattern=REFERENCE_ID_PATTERN)
    revision: str
    snapshot_date: date
    datum: str
    cell_key_form: Literal["site/sector"]
    stale_after_days: int = Field(ge=1)
    licence: str
    synthetic: bool
    data_sha256: str = Field(pattern=SHA256_PATTERN)
    manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    n_records: int = Field(ge=0)
    n_cell: int = Field(ge=0)
    n_bssid: int = Field(ge=0)


class ReferenceRecord(_Frozen):
    """One reference row: its line in the reference CSV (header = line 1), the key as written
    and in compared form, the coordinates as written and as decimal degrees, the precision
    radius, the observed dates and the reference's own source label."""

    line: int = Field(ge=2)
    record_id: str = Field(min_length=1, max_length=REFERENCE_VALUE_MAX)
    key_type: KeyType
    key: str = Field(max_length=REFERENCE_VALUE_MAX)
    key_written: str = Field(max_length=REFERENCE_VALUE_MAX)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    lat_written: str = Field(max_length=40)
    lon_written: str = Field(max_length=40)
    precision_status: PrecisionStatus
    precision_m: float | None = Field(default=None, gt=0)
    """The radius in metres around the coordinates within which the reference places the
    transmitter (None unless stated)."""
    first_seen: date
    last_seen: date
    source: str = Field(min_length=1, max_length=REFERENCE_VALUE_MAX)

    @model_validator(mode="after")
    def _check(self) -> ReferenceRecord:
        if (self.precision_status == "stated") != (self.precision_m is not None):
            raise ValueError("only a stated precision has a radius")
        if self.first_seen > self.last_seen:
            raise ValueError("first seen is after last seen")
        return self


class LookupDeclaration(_Frozen):
    """Which record exhibit to read keys from, the column(s) holding the key, and the time zone
    of its record times (to compare them with the observed dates; none = not compared). A cell
    key is one column already written `site/sector`, or two columns (site, sector) joined with
    `/`. A BSSID key is one column."""

    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    key_type: KeyType
    key_columns: tuple[str, ...] = Field(min_length=1, max_length=2)
    time_zone: str | None = Field(default=None, pattern=TIME_ZONE_PATTERN, max_length=64)

    @model_validator(mode="after")
    def _check(self) -> LookupDeclaration:
        if any(not c or len(c) > 200 for c in self.key_columns):
            raise ValueError("a key column is named")
        if len(set(self.key_columns)) != len(self.key_columns):
            raise ValueError("each key column is a different column")
        if self.key_type == "bssid" and len(self.key_columns) != 1:
            raise ValueError("a BSSID key is one column")
        return self


class ReferenceLink(_Frozen):
    record_index: int = Field(ge=0)
    """Index into the payload's `records`."""
    stale_reasons: tuple[StaleReason, ...] = ()


class LookupRow(_Frozen):
    """One input record's lookup. `ref` opens the input record (RP01 record locator);
    `key_written` is the key as the record writes it; `key` the compared form."""

    ref: ArtifactRef
    source: int = Field(ge=0)
    """Index into the payload's `sources` (the declaration that read this record)."""
    key_type: KeyType
    key_written: str | None = Field(default=None, max_length=2 * REFERENCE_VALUE_MAX + 1)
    key: str | None = Field(default=None, max_length=2 * REFERENCE_VALUE_MAX + 1)
    conversions: tuple[KeyConversion, ...] = ()
    event_time_status: EventTimeStatus
    time_utc: tuple[str, ...] = ()
    """The UTC instants the record's local time can mean (two at a repeated hour)."""
    state: LookupState
    links: tuple[ReferenceLink, ...] = Field(default=(), max_length=LOOKUP_LINKS_MAX)


STATEMENT = (
    "A reference location is where the offline reference places a tower or access point, within "
    "its stated precision. It is not where any device was, and it does not attribute any record "
    "to a person."
)


class RadioLookupPayload(_Frozen):
    payload_version: Literal["radio-lookup-v1"] = RADIO_LOOKUP_PAYLOAD_VERSION
    status: Literal["experimental"] = "experimental"
    scope: Literal["reference_location_of_transmitter"] = "reference_location_of_transmitter"
    excludes: tuple[Literal["device_position", "person_attribution"], ...] = (
        "device_position",
        "person_attribution",
    )
    statement: str = STATEMENT
    reference: ReferenceProvenance
    sources: tuple[LookupDeclaration, ...]
    rows: tuple[LookupRow, ...]
    records: tuple[ReferenceRecord, ...]
    """The reference records the rows link to, in reference line order."""
    limits: tuple[str, ...]


class RadioLookupResult(AnalysisResult):
    """`AnalysisResult` with the lookup payload typed (same JSON and `result_id`)."""

    payload: RadioLookupPayload  # type: ignore[assignment]


class ReferenceRecordReplay(_Frozen):
    """One reference record replayed from the current reference file, with the CSV line exactly
    as written and the provenance it was verified against."""

    reference: ReferenceProvenance
    record: ReferenceRecord
    written: str = Field(max_length=2_000)
