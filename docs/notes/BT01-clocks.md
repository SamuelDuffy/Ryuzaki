# BT01 first slice: cross-device clock reconciliation (experimental)

Roadmap: `docs/roadmap/beyond-text.md` (BT01, "First Opus assignment") and the BT01 section of
`docs/roadmap/STATUS.md`. Research basis: `experiments/forensic_research/clocks/` (Codex; read
only, not changed). Everything here is experimental and runs on synthetic device logs only.

## What was built

- **Contracts** (`packages/core/ryuzaki_core/schemas/clocks.py`, new module; no existing
  contract changed).
  - `DeviceRecordRef`: one record of one exact device-log revision. Fields: `case_id`,
    `file_id`, `file_sha256`, `parse_revision`, `record_index` (reader ordinal), `source_row`
    (1-based line where the record starts; header is line 1), `native_record_id` (when the log
    has one) and `native_time` (the cell exactly as written). It is deliberately small so the
    RP01 typed locator can absorb it as
    `RecordLocator(record_index, source_line=source_row, native_record_id, native_time)`.
  - `DeviceRecord`, `DeviceLogDeclaration` (examiner's reading of a log: time column, optional
    record id and label columns, `time_format` `iso_local` / `dmy_local` / `seconds`,
    `resolution_s`, `rounding` `nearest` / `floor`), `ClockAnchorDeclaration`,
    `ClockResetDeclaration`, and the result payload (`ClocksPayload`, `ClocksResult`).
  - Future locators are documented in the module docstring only (video stream + frame PTS in
    its time base; audio stream + half-open sample range). No code for them.
- **Read-only ingestion** (`packages/core/ryuzaki_core/ingest/device_records.py`). CSV with a
  header, only the declared columns read, native times never converted or trimmed; a cell that
  does not match the declared format is `unreadable`, an empty one `absent`.
- **Method** (`packages/core/ryuzaki_core/clocks.py`). `bounds` and `order` are a port of
  `proof.py` (same LP via `scipy.optimize.linprog`, same statuses). `reconcile` is the product
  layer: segments at declared resets, builds anchors against one reference clock (exactly one
  record per anchor on the reference log's segment 0; reference radius = its quantization plus
  the declared uncertainty), excludes held-out anchors and any anchor containing the target from
  that target's fit, places targets and held-out records, checks held-out records against their
  reference record, and states `before`/`after` only for strictly separated intervals (product
  tolerance 1 ms, see Decisions). Reference values are fitted relative to the earliest anchor
  reference so the solver never sees values near 1e9.
- **API** (`apps/api/ryuzaki_api/device_logs.py`, `apps/api/ryuzaki_api/clocks.py`; wire
  types in `transport.py`; store in `cases.py`).
  - `POST /v1/cases/{id}/device-logs` (multipart `file` .csv, `declaration` JSON, optional
    `file_id`). Bytes kept unchanged; audit `case_device_log_added` records ids, hash, size and
    the declaration (column names and rules, never cell values).
  - `GET /v1/cases/{id}/device-records` (`file_id`*, `snapshot_id`, `offset`, `limit` <= 500).
  - `POST /v1/cases/{id}/clocks/reconcile` (`snapshot_id`, `reference_file_id`, `anchors`,
    `resets`, `targets`, `model: "offset"`). Returns `CaseClocksResponse` with an
    `AnalysisResult` (`feature` `clock_reconciliation`, `feature_revision` `1`,
    `observation_class` `derived_measurement`, payload `status` `experimental`). Status:
    `ready` (every target placed, no held-out failure), `partial` (reasons = unplaced statuses,
    `held_out_inconsistent`, `source_unavailable`), `insufficient` (no target placed).
  - Device logs are stored as `case["device_logs"]`, share the exhibit label space with message
    exhibits (`exhibit_ids`), and can be deleted with the existing file DELETE route. Message
    features never read them.
  - Errors (fixed codes, nothing echoed): 400 `invalid_declaration`; 415; 413; 409 `conflict`,
    `case_full`, `snapshot_changed`, `revision_incompatible` (other bytes/declaration or native
    values differ), `source_unavailable`; 404 `ref_not_found`; 422 `declaration_mismatch`,
    `unusable_content`, `too_many_records`, `ref_other_case`, `unknown_file`,
    `unknown_reset_row`, `duplicate_target`, `duplicate_anchor_record`, `anchor_reference`,
    `anchor_time_unreadable`.
- **Fixture** (`tests/fixtures/synthetic_only/clocks_harbour/`, from
  `scripts/make_clocks_harbour.py`, seed 20260314). E7 CCTV event log (37.6 s slow, 0.1 s,
  reset at row 11), E8 alarm-audio log (seconds counter, 0.01 s, one absent time), E9 door access
  log (reference, 63 s fast, whole seconds truncated, one unreadable time). Two shared alignment
  events (A1, A2), held-out H1, three targets (CCTV and alarm 0.3 s apart, door 6 s later), A3
  missing from the door log after the CCTV reset, and an A1 echo row (ambiguous match).
  `declarations.json` is examiner input; `truth.json` is staged truth read only by tests.
- **UI**: experimental "Clocks" card at the end of the Timeline tab
  (`apps/web/components/cases/ClocksPanel.tsx`). Labelled tables: declared anchors (fit or held
  out), reconciled records (native time as written, status, earliest/latest on the reference
  clock, anchors used and left out, source-row drilldown), order, held-out checks, segments with
  offset ranges, and the device records table where rows are named into anchors, ticked to
  place, or marked as the first row after a reset. No chips, no emoji, no coloured stripes.

## Decisions

1. **Reference clock, not UTC.** Intervals are on one declared reference log's clock as
   written (`basis: reference_clock_as_written`). An external verified time is a later anchor
   kind.
2. **At least two anchors per segment, even offset-only** (kept from the proof for parity: one
   anchor gives no consistency check).
3. **Duplicate anchor ids pass through** to the method, which reports `ambiguous_anchors` on
   every segment they share (as the proof does); a repeated record inside one anchor is 422.
4. **Order tolerance 1 ms in the product** (`PRODUCT_ORDER_TOLERANCE`); the port keeps the
   proof's 1e-7 for parity. Absolute device seconds near 1e9 carry ~1e-7 float noise, and the
   UI shows milliseconds rounded outward, so closer intervals are reported ambiguous.
5. **Device-log snapshot** (`device_snapshot`) lists only device-log sources, because that is
   what these results consume. RP01 replaces it with the single case snapshot.
6. **scipy** became an explicit `ryuzaki-core` dependency (already in the lock through
   scikit-learn).
7. Reconciliation is not audited (no text; same as the timeline). The result binds every
   declaration through `config_sha256`.

## Tests (exact)

- `tests/bt01_clocks/test_clocks_core.py` (15): fixture matches its generator; ingestion keeps
  locators and is read only (only the CSVs present); native formats are exact; declaration must
  match the header; multi-line cells keep the starting line; port reproduces `results.json`;
  port equals the live `proof.py` (loaded by path inside the test) on the demo and on the proof's
  own unit cases; held-out and target truth inside the bounds; definite order only where truth
  separates plus the ambiguous pair; reset segment without anchors is insufficient (and offset
  truth inside the offset interval); ambiguous match and duplicate anchor ids abstain;
  contradictory anchors are inconsistent; a target inside an anchor is excluded from its own
  fit; 200 randomized scenarios where no definite order contradicts a feasible clock; no labels
  in the payload.
- `tests/w1_g_api/test_clocks_api.py` (6): read-only ingestion and locators through the API;
  the oracle through the route (status, envelope, truth in bounds, order, held-out, coverage);
  duplicate ids, ambiguous match, contradiction; ref errors (other case, tampered native time,
  missing row, anchor without reference, stale snapshot, unknown log, unreadable anchor time,
  drift refused); changed bytes and bad declarations; device logs stay out of message features,
  share the label space, audit has no cell values, delete works.
- `apps/web/e2e/case-clocks.spec.ts` (2): declare anchors by picking rows, hold one out, place,
  reset, reconcile, ambiguous order, insufficient post-reset segment, held-out checks, source
  drilldown; anchor without a reference record refused; empty state.

CI commands: see the PR description for the counts of this run.

## Supported inputs

CSV (UTF-8, header row) with a declared time column in `iso_local`
(`YYYY-MM-DD HH:MM:SS[.f]` or `T`), `dmy_local` (`DD/MM/YYYY HH:MM:SS[.f]`) or `seconds`
(decimal counter); declared resolution and rounding; at most 20,000 records per log; up to 50
anchors, 20 resets and 20 targets per request.

## Blockers before drift

- The route accepts `model: "offset"` only. The core keeps the proof's drift conditions
  (declared ppm bound, two anchors spanning `minimum_span`) for parity, but no product path uses
  them.
- Before enabling drift: a fixture with real drift and separated anchors; a rule for choosing
  and freezing the ppm bound per device class before seeing the case; tests that drift never
  narrows bounds below offset-only on drift-free data; and a joint (not marginal) order test if
  shared constraints are to tighten ordering.

## What remains for Codex evaluation

- Whether marginal-interval ordering is too conservative compared with joint feasibility on
  realistic anchor sets.
- The declared-uncertainty model (reference quantization plus one scalar per anchor) against
  real device behaviour, and per-stream uncertainties.
- Held-out evaluation at scale (coverage rate of held-out truth across many synthetic cases, by
  device type) before any claim.

## Known limits

No media decoding (CCTV and audio are stood in for by event logs); no automatic anchor
association; no automatic reset detection; the reference clock is not verified to UTC; no UI to
upload device logs (API only in this slice); the declarations are not saved with the case, so
the panel starts empty on each visit.

Follow-ups (drift, saved declarations, device-log upload in the UI): `docs/notes/BT01-followups.md`.
