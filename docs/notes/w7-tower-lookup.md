# Gap 10: tower and BSSID reference lookup (experimental)

Plan: `docs/roadmap/competitor-gaps.md`, row "10 · Tower and BSSID reference lookup". Inputs are
the BT05 cell-sector records (site and sector columns of a `device_log_csv` record exhibit) and
any record exhibit with a BSSID column (a Wi-Fi scan log). Lane `w7-cdr` had not landed when this
was built, so CDR tower fields are not wired by name yet; a CDR export loaded as a record exhibit
works today by naming its site/sector or cell column.

## What was built

- **Contracts** (`packages/core/ryuzaki_core/schemas/radio_reference.py`, new module; nothing
  existing edited): `ReferenceManifest`, `ReferenceProvenance`, `ReferenceRecord`,
  `LookupDeclaration`, `ReferenceLink`, `LookupRow`, `RadioLookupPayload`, `RadioLookupResult`
  (`radio_reference_lookup`, `observed_fact` about the reference, payload status
  `experimental`), `ReferenceRecordReplay`.
- **Core** (`packages/core/ryuzaki_core/radio_reference.py`): `load_reference` (manifest, SHA-256
  check of the CSV, strict row validation), key forms (`bssid_key`, `cell_key`), `lookup`,
  `finish`. Event-time handling reuses BT05's zone rules (`load_zone`, repeated and skipped
  hours).
- **API** (`apps/api/ryuzaki_api/radio_reference.py`):
  - `GET /v1/radio-reference`: the installed reference's provenance, or `unavailable` with a
    fixed reason and rejected line numbers.
  - `GET /v1/radio-reference/records/{line}?revision=&data_sha256=`: replays one reference
    record from the installed file with its CSV line as written; another revision is 409
    `reference_changed`.
  - `POST /v1/cases/{id}/radio-reference/lookup`: up to 4 declarations (exhibit, key type, key
    column(s), time zone); optional `snapshot_id` and `reference_revision` pins. Classified as
    refused during a review session (ER07 test).
  - `Settings.radio_reference_dir`: `RYUZAKI_RADIO_REFERENCE_DIR`, else an imported reference
    in `data/reference/radio/` (gitignored), else the synthetic fixture.
- **Web**: Evidence > Locations gains a "Tower and BSSID reference" section under the map
  (`components/cases/ReferenceLookup.tsx`, EXPERIMENTAL notice with its gate). The map now draws
  reference records as dashed outlines of their stated precision radius with no centre mark, in
  grey, separate from the blue device-accuracy circles. Each lookup row selects its input record
  (`x`), and the detail pane opens it. That row's areas are then highlighted. "Replay line N"
  re-reads the reference record. Locations is now offered when a case has a record exhibit. The
  registry has a `reference-lookup` within-entry.
- **Fixture** `tests/fixtures/synthetic_only/radio_reference/` from
  `scripts/make_radio_reference.py`, which is deterministic and byte-checked by a test. It holds
  the reference `reference/harbour-synthetic-v1/` (15 records, snapshot 2026-06-30, stale after
  365 days) and `E3-wifi-scan.csv` (10 records; locally administered BSSIDs only). The
  generator writes `expected.json` by hand.
- **Import script** `scripts/import_radio_reference.py`: installs a licensed CSV that is already
  in the v1 columns. It copies the bytes, writes the manifest with their hash, and validates with
  the API's reader. Any malformed row refuses the whole import.

## Import format (`radio-reference-v1`)

A folder with `reference.json` and one CSV.

`reference.json` has these fields:

- `format`: `"radio-reference-v1"`.
- `reference_id`: `[a-z0-9._-]`.
- `revision`.
- `snapshot_date`: ISO date.
- `datum`.
- `cell_key_form`: `"site/sector"`.
- `stale_after_days`.
- `licence`.
- `synthetic`: bool.
- `data_file`.
- `data_sha256`.

The CSV header is exactly
`record_id,key_type,key,lat,lon,precision_m,first_seen,last_seen,source`:

- `key_type` is `cell` or `bssid`.
- A `cell` key is `site/sector`, matched exactly as written. Nothing is trimmed and no leading
  zeros are repaired.
- A `bssid` key may be written with colons, with hyphens, as 12 bare hex digits, or in dotted
  groups. It is compared in lower-case colon form.
- `lat` and `lon` are decimal degrees in the stated datum.
- `precision_m` is a radius in metres. An empty value means not stated.
- `first_seen` and `last_seen` are ISO dates, read as UTC dates. Neither may be after the
  snapshot.
- `source` is the reference's own provenance label.
- Every `record_id` is unique.

Converting a vendor export (for example MCC/MNC/LAC/CI rows) into these columns is the importer's
job. It is not done here.

## States and rules

- `known`: every record for the key states the same coordinates and precision, and at least one
  record is current.
- `conflicting`: the records state other coordinates or another precision. All of them are
  listed with their sources, and none is chosen.
- `stale`: there is one location, but every record has a stale reason:
  - `not_seen_within_window_of_snapshot`;
  - `event_before_first_seen`;
  - `event_after_last_seen`, meaning more than the window after the last sighting.
- `absent`: the reference has no record for the key. The reference may be partial, so absence is
  not evidence that the transmitter did not exist.
- `key_missing` and `key_invalid` cover the remaining keys.
- Without a declared zone, the record's time is not compared. The row says why. The snapshot
  rule still applies.
- **Replay.** The result's `config_sha256` covers the reference id, revision, and data and
  manifest hashes. A changed reference gives a different `result_id`, and old replays get 409.
- **Refusal.** A reference with any malformed row, a wrong header, a hash mismatch or a date after
  its snapshot is refused whole. Dropping rows would turn known keys into `absent`.
- Keys are record metadata, as in BT05 rule 7. They are not audited as a content view, never
  logged and never echoed in errors.

## Tests

- `tests/w7_tower_lookup/test_radio_reference_core.py` (20 tests) covers:
  - fixture reproducibility and provenance hashes;
  - the cell and BSSID oracles, stale reasons and linked records;
  - the UTC-date boundary (C28);
  - an undeclared zone;
  - key forms;
  - re-indexing;
  - seven refusal cases;
  - the import script.
- `tests/w1_g_api/test_radio_reference_api.py` (7 tests) covers:
  - status;
  - the oracle and coverage counts through the route;
  - replay of every linked record;
  - result and snapshot pins;
  - a changed reference (new result id, old replay refused);
  - an unavailable reference;
  - fixed errors, with nothing in the audit trail.
- `apps/web/e2e/case-reference-lookup.spec.ts` runs against the live API. It checks:
  - all 38 states, the revision and snapshot;
  - the conflicting pair;
  - that an area with no stated precision is not drawn, and stated areas are drawn with their
    radius;
  - row selection highlighting its areas;
  - replay of the exact CSV line;
  - that no request leaves the local app and API.

```
uv run pytest tests/w7_tower_lookup tests/w1_g_api/test_radio_reference_api.py
E2E_PORT=2907 E2E_API_PORT=2917 npx playwright test e2e/case-reference-lookup.spec.ts --workers=2
```

## Gate not met and limits

- **Gate.** The lookup has been read against a synthetic reference only. No licensed reference
  has been imported and checked against surveyed locations, so the module stays experimental.
- One reference at a time. There is no merging of references and no comparison across revisions
  in the UI.
- The map's local plane is fine at city scale only (RP08's limit). Large areas are clipped at the
  plane edge, and the table gives every radius.
- The lookup result is not saved with the case. Declarations are per request, as in BT05.
- CDR field names from `w7-cdr` are not wired. Once that lands, its tower columns can be named
  in the declaration, or a preset can be added.
- Cell keys are `site/sector` only. MCC/MNC/LAC/CI references need an import-time mapping.
