"""Historical cell-sector record consistency contracts (BT05, experimental).

A carrier event record names a site and a sector as written. A dated site/sector inventory
documents which (site, sector) pairs existed over which effective periods. This module's result
says, per carrier record, whether the record and the documented infrastructure agree on the
record's time, together with the inventory rows it rests on (each with its effective period and
its own source record), the unresolved changes, and the coverage limits.

The result concerns sector RECORDS only. It is not a handset location, not a coverage or
propagation claim, and not an attribution to any person. Nothing is guessed: a conflict,
overlapping effective dates, a time-zone ambiguity, an unresolved inventory change or missing
history gives `ambiguous` or `abstained` with fixed reason codes.

Both inputs are record exhibits (`device_log_csv`, RP01) read with the examiner's device-log
declaration: for the events its time column is the event time, for the inventory its time
column is the effective-from column. This module adds the examiner's declarations of the other
columns and of each file's time zone. Times are local readings as written; a zone is declared by
the examiner (an IANA name or a fixed offset such as `+01:00`), never inferred.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .clocks import DeviceRecordRef
from .evidence import (
    EVIDENCE_FILE_ID_PATTERN,
    AnalysisResult,
    _Frozen,
)

SECTORS_PAYLOAD_VERSION: Literal["sectors-v1"] = "sectors-v1"
SECTORS_FEATURE = "sector_record_consistency"
TIME_ZONE_PATTERN = r"^(UTC|[A-Za-z][A-Za-z0-9_+-]*(/[A-Za-z0-9_+-]+){1,2}|[+-]\d{2}:\d{2})$"
SECTOR_EVENTS_MAX = 2_000
SECTOR_INVENTORY_MAX = 5_000
SECTOR_LINKS_MAX = 10
SECTOR_VALUE_MAX = 100
UNRESOLVED_VALUES_MAX = 10

Verdict = Literal["agrees", "disagrees", "ambiguous", "abstained"]
Reason = Literal[
    # agrees
    "valid_at_time",
    # disagrees
    "period_not_started",
    "period_ended",
    "sector_not_documented",
    # ambiguous
    "boundary_uncertain",
    "overlapping_effective_dates",
    "conflicting_inventory_rows",
    "unresolved_inventory_change",
    "history_gap",
    "time_zone_ambiguous",
    # abstained
    "time_absent",
    "time_unreadable",
    "identifier_missing",
    "time_zone_undeclared",
    "local_time_nonexistent",
    "site_not_in_inventory",
    "before_inventory_history",
    "after_inventory_history",
]
LinkRole = Literal["valid_at_time", "same_identifier", "unresolved", "uncertain_boundary"]
UnresolvedReason = Literal["missing_start", "unreadable_period", "flagged_status"]


class SectorEventDeclaration(_Frozen):
    """How the carrier event exhibit is read: the columns that hold the site and the sector the
    record names, and the time zone of its event times (none declared = every record
    abstains)."""

    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    site_column: str = Field(min_length=1, max_length=200)
    sector_column: str = Field(min_length=1, max_length=200)
    time_zone: str | None = Field(default=None, pattern=TIME_ZONE_PATTERN, max_length=64)

    @model_validator(mode="after")
    def _distinct(self) -> SectorEventDeclaration:
        if self.site_column == self.sector_column:
            raise ValueError("each declared column is a different column")
        return self


class SectorInventoryDeclaration(_Frozen):
    """How the dated site/sector inventory exhibit is read. Its effective-from column is the
    exhibit's own declared time column; `effective_to_column` is written in the same format and
    is exclusive (the first instant the row no longer holds); empty = still in force. A row with
    no start, an unreadable period, or a `status_column` value in `unresolved_values` is an
    unresolved change: it never supports a match. `entity_column` names the physical sector a
    row documents, so overlapping rows for different entities are told apart from overlapping
    dates for one entity. `source_column` is shown beside the row (a work-order reference)."""

    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    site_column: str = Field(min_length=1, max_length=200)
    sector_column: str = Field(min_length=1, max_length=200)
    effective_to_column: str = Field(min_length=1, max_length=200)
    entity_column: str | None = Field(default=None, min_length=1, max_length=200)
    status_column: str | None = Field(default=None, min_length=1, max_length=200)
    unresolved_values: tuple[str, ...] = Field(default=(), max_length=UNRESOLVED_VALUES_MAX)
    source_column: str | None = Field(default=None, min_length=1, max_length=200)
    time_zone: str | None = Field(default=None, pattern=TIME_ZONE_PATTERN, max_length=64)

    @model_validator(mode="after")
    def _check(self) -> SectorInventoryDeclaration:
        named = [
            c
            for c in (
                self.site_column,
                self.sector_column,
                self.effective_to_column,
                self.entity_column,
                self.status_column,
                self.source_column,
            )
            if c
        ]
        if len(named) != len(set(named)):
            raise ValueError("each declared column is a different column")
        if self.unresolved_values and self.status_column is None:
            raise ValueError("unresolved values need a status column")
        return self


# -- result payload ---------------------------------------------------------------------------


class SectorInventoryRow(_Frozen):
    """One inventory row: its source record, the identifier it documents, its effective period
    as written and in UTC (under the declared zone), and why it is unresolved when it is."""

    ref: DeviceRecordRef
    site: str = Field(max_length=SECTOR_VALUE_MAX)
    sector: str = Field(max_length=SECTOR_VALUE_MAX)
    entity: str | None = Field(default=None, max_length=SECTOR_VALUE_MAX)
    effective_from_text: str | None = None
    effective_to_text: str | None = None
    from_utc: str | None = None
    to_utc: str | None = None
    """None with `period` resolved = still in force."""
    period: Literal["resolved", "unresolved"]
    unresolved_reason: UnresolvedReason | None = None
    source_text: str | None = Field(default=None, max_length=SECTOR_VALUE_MAX)

    @model_validator(mode="after")
    def _check(self) -> SectorInventoryRow:
        if (self.period == "unresolved") != (self.unresolved_reason is not None):
            raise ValueError("only an unresolved row has a reason")
        return self


class InventoryLink(_Frozen):
    inventory_index: int = Field(ge=0)
    role: LinkRole


class SectorCheckRow(_Frozen):
    """One carrier record's check. `time_utc` are the UTC instants its local time can be
    (two when the local time repeats at a clock change, none when it is absent, unreadable or
    does not exist)."""

    ref: DeviceRecordRef
    site: str | None = Field(default=None, max_length=SECTOR_VALUE_MAX)
    sector: str | None = Field(default=None, max_length=SECTOR_VALUE_MAX)
    time_utc: tuple[str, ...] = ()
    verdict: Verdict
    reasons: tuple[Reason, ...] = Field(min_length=1)
    links: tuple[InventoryLink, ...] = Field(default=(), max_length=SECTOR_LINKS_MAX)


class SectorCoverage(_Frozen):
    """What the inventory documents, so the limits of a match are visible. `documented_from_utc`
    is the earliest resolved effective start; `documented_to_utc` the latest resolved end, None
    when a resolved row is still in force (`open_ended`). The inventory may list only some
    sites: a site it does not list is `abstained`, never `disagrees`."""

    n_rows: int = Field(ge=0)
    n_resolved: int = Field(ge=0)
    n_unresolved: int = Field(ge=0)
    n_sites: int = Field(ge=0)
    documented_from_utc: str | None = None
    documented_to_utc: str | None = None
    open_ended: bool


STATEMENT = (
    "This result compares the site and sector named by carrier records with a dated inventory. "
    "It says nothing about where a handset was, and does not attribute any record to a person."
)


class SectorsPayload(_Frozen):
    schema_version: Literal["sectors-v1"] = SECTORS_PAYLOAD_VERSION
    status: Literal["experimental"] = "experimental"
    scope: Literal["sector_records_only"] = "sector_records_only"
    excludes: tuple[Literal["handset_location", "person_attribution"], ...] = (
        "handset_location",
        "person_attribution",
    )
    statement: str = STATEMENT
    events: SectorEventDeclaration
    inventory_declaration: SectorInventoryDeclaration
    rows: tuple[SectorCheckRow, ...]
    inventory: tuple[SectorInventoryRow, ...]
    coverage: SectorCoverage
    limits: tuple[str, ...]
    """Fixed codes for what this result does not establish."""


class SectorsResult(AnalysisResult):
    """`AnalysisResult` with the sectors payload typed (same JSON and `result_id`)."""

    payload: SectorsPayload  # type: ignore[assignment]
