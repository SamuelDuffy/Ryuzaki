# BT05 first slice: historical cell-sector record consistency (experimental)

Roadmap: `docs/roadmap/beyond-text.md` (BT05). Everything here is experimental and runs on
synthetic data only. The result concerns **sector records only**: not a handset location, not a
coverage or propagation claim, no attribution to a person (stated in the payload as `scope`,
`excludes`, `statement` and `limits`, and in the UI).

## What was built

- **Contracts** (`packages/core/textstyle_core/schemas/sectors.py`, new module; no existing
  contract changed): `SectorEventDeclaration`, `SectorInventoryDeclaration` (examiner
  declarations: columns and time zone), `SectorCheckRow`, `SectorInventoryRow`,
  `InventoryLink`, `SectorCoverage`, `SectorsPayload`, `SectorsResult` (`feature`
  `sector_record_consistency`, `derived_measurement`, payload status `experimental`).
- **Method** (`packages/core/textstyle_core/sectors.py`). Three-valued interval logic: an event
  time is an interval (declared resolution and rounding; one interval per UTC instant a local
  time can mean), an inventory boundary is an interval (instants its local time can mean), a row
  holds only when the whole event interval is inside the whole period. Verdicts per record:
  `agrees`, `disagrees`, `ambiguous`, `abstained`, each with fixed reason codes (see the schema).
- **API** (`apps/api/textstyle_api/sectors.py`): `POST /v1/cases/{id}/sectors/check`
  (`snapshot_id` optional pin, `events`, `inventory` declarations). Returns the result with the
  one case snapshot and source status; `no-store`; fixed error codes, nothing echoed
  (`unknown_file`, `same_exhibit`, `declaration_mismatch`, `invalid_time_zone`,
  `time_not_wall_clock`, `too_many_records`, 409 `snapshot_changed` / `source_unavailable`).
  Status: `ready` (every record has a verdict), `partial` (reasons list the open codes),
  `insufficient` (no record has a definite verdict).
- **Inputs are RP01 record exhibits** (`device_log_csv`, uploaded through `POST .../exhibits`
  with their device-log declaration). For the events the declared time column is the event time;
  for the inventory it is the effective-from column. Every record and inventory row therefore has
  a `DeviceRecordRef` (exhibit, revision, source line, native id, native time as written) that
  maps to an RP01 `RecordLocator`. The sector declarations add the other columns and time zones.
- **UI**: an experimental "Sector check" `<details>` section in the record detail pane
  (`apps/web/components/cases/SectorCheck.tsx`, mounted by one line in `ArtifactDetail.tsx`), no
  new tab. It shows the selected record's verdict in words, the inventory rows behind it
  (exhibit line, site/sector, effective period as written, why listed, source text), a coverage
  line, and a "Show checked records" labelled table of every checked record. The check and the
  declarations persist while moving between records of the same exhibit.
- **Fixture** `tests/fixtures/synthetic_only/sectors_harbour/` from
  `scripts/make_sectors_harbour.py`: 28 carrier records (local Europe/London) and 16 inventory
  rows (UTC) with site renumbering (1001 to 2001), a sector change (1001/2 to 1001/4), overlapping
  effective dates, a reused identifier for another physical sector, a pending change, a gap, a
  repeated hour, a skipped hour, a row with no start and an exact-boundary case.
  `truth.json` is the staged expected verdict per record (only tests read it).

## Rules (decisions)

1. Identifiers match exactly as written (no trimming, no leading-zero repair).
2. `agrees`: exactly one resolved inventory row lists the claimed site and sector over the whole
   event interval. Two or more: `ambiguous` (`overlapping_effective_dates`, or
   `conflicting_inventory_rows` when the declared physical-sector column differs).
3. `disagrees` only when the inventory documents the site and the time is definitely outside
   every period of the claimed identifier (`period_not_started`, `period_ended`) or the site is
   documented but never with that sector (`sector_not_documented`). A site the inventory never
   lists is `abstained` (`site_not_in_inventory`): the inventory may be partial. A time before
   the earliest or after the latest documented period is `abstained`.
4. A time between two periods of the identifier is `ambiguous` (`history_gap`). Unresolved rows
   (no start, unreadable period, a declared "not final" status value) never support a match; if
   they are all there is, the record is `ambiguous` (`unresolved_inventory_change`).
5. Time zones are declared (IANA name, `UTC` or `+HH:MM`), never inferred; an undeclared zone
   abstains every record that would otherwise be decided. A repeated local hour is evaluated at
   both instants; differing answers give `time_zone_ambiguous`. A skipped local hour abstains
   (`local_time_nonexistent`). Inventory boundaries written in a zone with a clock change are
   uncertain intervals, so records near them are `ambiguous` (`boundary_uncertain`).
6. Effective-to is exclusive; empty means in force. Both effective columns use the inventory
   exhibit's declared time format. Counters (`seconds`) are refused (`time_not_wall_clock`).
7. Not audited as a content view: site/sector ids and work-order text are record metadata of the
   same standing as native ids and are not message text; nothing is logged.

## Tests

- `tests/bt05_sectors/test_sectors_core.py` (18): the oracle against `truth.json` for all 28
  records, every verdict and reason class present, date-specific renumbering, repeated hour and
  skipped hour, unresolved rows, scope statement, undeclared zone, wrong zone changes a boundary
  record visibly, inventory clock change, `nearest` vs `floor`, overlap vs conflict, exact
  identifiers, refusals and fixed error text, determinism.
- `tests/w1_g_api/test_sectors_api.py` (6): the oracle through the route on uploaded record
  exhibits, envelope and coverage, same input same result and snapshot pin, undeclared zones,
  fixed error codes, nothing in the audit trail.
- `apps/web/e2e/case-sectors.spec.ts` (2): the gate in the UI (verdicts for all 28 records
  against `truth.json`, rows behind a verdict, ambiguity and abstention wording) and the error
  and missing-zone paths.

## Known limits

- Declarations are per request and are not saved with the case (same as BT01 clocks).
- At most 2,000 carrier records and 5,000 inventory rows per check.
- Date-only inventory dates are not read (the device-log formats need a time of day).
- No automatic column detection, no zone inference, no coordinates or azimuth; nothing about
  where a handset was.
- IANA zones need system tz data (`tzdata`); `uv.lock` only pulls the `tzdata` package on
  Windows, so a bare Linux image must provide it.

## Needs Codex evaluation

- Whether the interval rules (conservative `boundary_uncertain`) are too cautious on real
  carrier exports, and which export layouts (CGI versus site/sector columns, date-only
  effective dates, multi-technology inventories) need readers.
- Whether `site_not_in_inventory` should stay abstained when a carrier declares the inventory
  complete.
