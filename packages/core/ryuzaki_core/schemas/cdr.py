"""Normalized carrier call records (competitor gap 5, normalizer `cdr-v1`).

A carrier CDR export is a record exhibit read with one of two documented, fixed CSV export
profiles (`CDR_PROFILES` in `ryuzaki_core.ingest.cdr_records`). Each profile is an explicit field
map: which header column holds the number, event type, direction, start time, duration and
tower fields, and how each is written. Nothing is detected from header names or values.

Every row keeps its source position (record index and the line where it starts) and the mapped
cells exactly as written (`raw`). A row is `normalized` (a call event) only when every required
field reads under the profile; otherwise it is `excluded` and lists every reason. Excluded rows
are never dropped: they stay listed with their source row.

Semantics (see docs/notes/cdr-normalize.md):
- Numbers are parsed with `ident-v1` (XCASE-PHONE). The served number is the line the export is
  about; the other party is the far end. A number is compared by its E.164 form, or, when it has
  none, by status and digits as written, never merged with an E.164 number.
- Start time: an instant in UTC with its basis. `utc_by_profile`: written with `Z`;
  `explicit_offset`: written with a numeric offset; `local_declared_zone`: a wall-clock time
  converted with the zone the examiner declared. A repeated local hour gives both candidate
  instants and is excluded (`local_time_ambiguous`); a skipped hour is excluded
  (`local_time_nonexistent`); a profile-B export with no declared zone is excluded
  (`time_zone_undeclared`). No zone is ever inferred.
- Duration: whole seconds, as the profile writes them.
- Towers: the cell identifiers as written (MCC, MNC, LAC, cell id). Nothing about where a
  handset was.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from .artifacts import ArtifactRef
from .evidence import DIGEST_ID_PATTERN, _Frozen
from .identifiers import ParsedPhoneNumber

CDR_NORMALIZER_VERSION: Literal["cdr-v1"] = "cdr-v1"
CDR_ROWS_MAX = 20_000
CDR_CELL_MAX = 120

CdrProfileName = Literal["cdr_profile_a_v1", "cdr_profile_b_v1"]
CdrField = Literal[
    "record_id",
    "start_time",
    "direction",
    "service",
    "call_type",
    "served_number",
    "other_number",
    "a_party",
    "b_party",
    "duration",
    "first_cell",
    "last_cell",
    "lac",
    "cell_id",
]
CdrEventType = Literal["voice", "sms"]
CdrDirection = Literal["outgoing", "incoming"]
CdrTimeBasis = Literal["utc_by_profile", "explicit_offset", "local_declared_zone"]
CdrNumberRule = Literal["as_written", "international_digits"]
"""`as_written`: parsed by `ident-v1` exactly as written. `international_digits` (profile B,
documented by the profile): a cell of 8 to 15 digits not starting with `0` is the international
number without its `+`, so it is parsed as `+` and the digits; any other cell is as written."""
CdrExclusion = Literal[
    "row_malformed",
    "time_absent",
    "time_unreadable",
    "time_offset_missing",
    "time_zone_undeclared",
    "local_time_ambiguous",
    "local_time_nonexistent",
    "event_type_unknown",
    "direction_unknown",
    "served_number_missing",
    "other_number_missing",
    "duration_absent",
    "duration_unreadable",
    "duplicate_in_same_upload",
    "duplicate_in_other_upload",
]
"""`row_malformed`: the row has another number of cells than the header. The duplicate reasons
are set across the case (`reconcile`): the first copy in exhibit order is kept."""
CdrNote = Literal["tower_unreadable", "other_number_not_e164", "served_number_not_e164"]
"""Facts that do not exclude a row but are stated beside it."""


class CdrColumn(_Frozen):
    """One entry of a profile's field map."""

    field: CdrField
    column: str = Field(min_length=1, max_length=64)
    required: bool
    written_as: str = Field(min_length=1, max_length=200)


class CdrCode(_Frozen):
    """A code the profile documents for its event-type or direction column."""

    column: str = Field(min_length=1, max_length=64)
    written: str = Field(min_length=1, max_length=32)
    event_type: CdrEventType | None = None
    direction: CdrDirection | None = None


class CdrProfile(_Frozen):
    """A documented, authorized CSV export layout (synthetic; no real carrier's format)."""

    name: CdrProfileName
    title: str
    time_basis: CdrTimeBasis | Literal["utc_or_offset"]
    needs_time_zone: bool
    number_rule: CdrNumberRule
    columns: tuple[CdrColumn, ...]
    codes: tuple[CdrCode, ...]
    rules: tuple[str, ...]
    """Plain statements of the profile's mapping rules, as documented."""


class CdrDeclaration(_Frozen):
    """The examiner's declaration for a CDR exhibit: the profile, and for a profile whose times
    are local wall-clock times, the IANA zone (or `UTC`, `+HH:MM`) they were written in."""

    profile: CdrProfileName
    time_zone: str | None = Field(default=None, min_length=1, max_length=64)


class CdrRawCell(_Frozen):
    field: CdrField
    column: str = Field(max_length=64)
    value: str = Field(max_length=CDR_CELL_MAX)
    truncated: bool = False


class CdrTower(_Frozen):
    role: Literal["first", "last"]
    status: Literal["read", "absent", "unreadable"]
    mcc: str | None = None
    mnc: str | None = None
    lac: str | None = None
    cell_id: str | None = None


class CdrRecord(_Frozen):
    """One row of one CDR exhibit, normalized under its profile (case-independent)."""

    record_index: int = Field(ge=0)
    source_line: int = Field(ge=2)
    native_record_id: str | None = None
    native_time: str
    raw: tuple[CdrRawCell, ...]
    reasons: tuple[CdrExclusion, ...] = ()
    notes: tuple[CdrNote, ...] = ()
    event_type: CdrEventType | None = None
    direction: CdrDirection | None = None
    served: ParsedPhoneNumber | None = None
    other: ParsedPhoneNumber | None = None
    number_rule: CdrNumberRule = "as_written"
    start_utc: datetime | None = None
    time_basis: CdrTimeBasis | None = None
    candidate_utc: tuple[datetime, ...] = ()
    """A repeated local hour: both instants the written time can mean (the row is excluded)."""
    duration_s: int | None = Field(default=None, ge=0)
    towers: tuple[CdrTower, ...] = ()


# -- case-level result ------------------------------------------------------------------------


class CdrEventRow(_Frozen):
    ref: ArtifactRef
    artifact_id: str
    file_id: str
    profile: CdrProfileName
    status: Literal["normalized", "excluded"]
    reasons: tuple[CdrExclusion, ...]
    record: CdrRecord
    duplicate_of: ArtifactRef | None = None


class CdrExhibitSummary(_Frozen):
    file_id: str
    file_sha256: str
    parse_revision: str = Field(pattern=DIGEST_ID_PATTERN)
    profile: CdrProfileName | None
    time_zone: str | None
    state: Literal["readable", "unavailable"]
    n_rows: int = 0
    n_normalized: int = 0
    n_excluded: int = 0
    first_utc: datetime | None = None
    last_utc: datetime | None = None


class CdrNumberKey(_Frozen):
    """A number as it is compared: its E.164 form, or (no E.164 form) its status and digits or
    text as written. Two keys are the same line only when equal."""

    compared: str = Field(max_length=80)
    status: str


class CdrConnection(_Frozen):
    """Normalized events between one served number and one other party (observed counts)."""

    served: CdrNumberKey
    other: CdrNumberKey
    n_events: int
    n_outgoing: int
    n_incoming: int
    n_voice: int
    n_sms: int
    total_duration_s: int
    first_utc: datetime
    last_utc: datetime
    file_ids: tuple[str, ...]


class CdrOverlap(_Frozen):
    """Two CDR exhibits whose normalized periods overlap. Inside the shared period, events in
    both are duplicates (the later copy is excluded); the others are in one export only."""

    file_ids: tuple[str, str]
    start_utc: datetime
    end_utc: datetime
    n_duplicates: int
    n_only_first: int
    n_only_second: int


class CdrReasonCount(_Frozen):
    reason: CdrExclusion
    count: int


class CdrPayload(_Frozen):
    normalizer: Literal["cdr-v1"] = CDR_NORMALIZER_VERSION
    exhibits: tuple[CdrExhibitSummary, ...]
    rows: tuple[CdrEventRow, ...]
    connections: tuple[CdrConnection, ...]
    overlaps: tuple[CdrOverlap, ...]
    n_rows: int
    n_normalized: int
    n_excluded: int
    excluded_by_reason: tuple[CdrReasonCount, ...]
    truncated: bool = False
    limits: tuple[str, ...]


class CdrEventsRequest(_Frozen):
    file_ids: list[str] = Field(default_factory=list, max_length=200)
    snapshot_id: str | None = Field(default=None, pattern=DIGEST_ID_PATTERN)


class CdrEventsResponse(_Frozen):
    case_id: str
    snapshot_id: str
    payload: CdrPayload


class CdrProfilesResponse(_Frozen):
    normalizer: Literal["cdr-v1"] = CDR_NORMALIZER_VERSION
    profiles: tuple[CdrProfile, ...]
