# BT01 follow-ups: drift, saved clock declarations, device-log upload (experimental)

Roadmap: `docs/roadmap/beyond-text.md` (BT01) and `docs/roadmap/STATUS.md` ("BT01 follow-ups").
Builds on the first slice (`docs/notes/BT01-clocks.md`). Everything stays experimental, runs on
synthetic device logs only, and is labelled EXPERIMENTAL in the UI.

## What was built

- **Contracts** (`packages/core/ryuzaki_core/schemas/clock_fit.py`, a new module; `clocks.py`
  and every other existing schema module are unchanged).
  - `ClockFitPayload` (`clocks-v2`): the `clocks-v1` declarations, segments, placements,
    held-out checks and order, plus `model` (`offset` | `drift`), `drift_ppm_max`,
    `minimum_span_s` and one `DriftEstimate` per non-reference clock segment.
    `ClockFitResult` is the typed `AnalysisResult` (feature `clock_reconciliation`, revision 2).
  - `DriftEstimate`: `rate_ppm` (least-squares slope through the fit anchors' midpoints),
    `rate_ppm_range` (the least and greatest slope of every affine map consistent with every
    fit anchor and its declared uncertainty), `anchor_span_s`, `anchor_ids`. `inconclusive`
    with a fixed `reason` (`too_few_anchors`, `anchor_span_too_short`, `inconsistent_anchors`,
    `ambiguous_anchors`, `rate_unconstrained`, `solver_unavailable`) withholds both numbers.
    Positive ppm = the device clock runs slow.
  - `ClockFitSettings` (reference, model, drift bound, minimum span, anchors, resets, targets),
    `ClockDeclarationBody` (+ `device_file_id`; every target and reset on that device, every
    anchor with a record on it, the device is not the reference) and `SavedClockDeclaration`
    (device, `version` from 1, `declaration_sha256` of the canonical body, `saved_at`, body).
- **Method** (`packages/core/ryuzaki_core/clocks.py`, `CLOCK_FIT_REVISION = "2"`).
  - `estimate_drift`: two LPs over the same constraints as `bounds` (min and max slope),
    searched within ±10,000 ppm; a range that reaches either end is `rate_unconstrained`.
  - `fit`: `reconcile`'s product layer under a declared model. Under `drift`, placements use
    the proof's existing drift path (`bounds(..., drift_ppm, minimum_span)`), so a segment whose
    fit anchors span less than `minimum_span_s` is `insufficient_anchors`. `reconcile` and the
    `/clocks/reconcile` route are unchanged (same code path, refactored into `_compute`).
- **API** (`apps/api/ryuzaki_api/clocks.py`, `clock_declarations.py`; wire types in
  `transport_clocks.py`).
  - `POST /v1/cases/{id}/clocks/fit` (`ClockFitRequest`) -> `CaseClockFitResponse`. Status
    rules as v1; under `drift`, `drift_inconclusive` is added to the reasons when a target's
    segment has a withheld estimate.
  - `POST /v1/cases/{id}/clock-declarations` saves the next version for the device. The body
    must resolve and fit against the case as it is now (same error codes as the fit route);
    a body equal to the latest version returns it with `created: false` (200). Audited as
    `case_clock_declaration_saved` with the device, `declaration_version` and hash only (shown
    in the case history). At most 500 versions per case (409 `too_many_declarations`).
  - `GET /v1/cases/{id}/clock-declarations`: every version (device order, newest first).
  - `GET /v1/cases/{id}/clocks/declared?policy=latest_saved`: each device's latest version
    fitted over the current snapshot. `policy` is required (400 without it). A declaration
    whose logs changed, were deleted or cannot be read is listed `unavailable` with the fixed
    code (`unknown_file`, `ref_not_found`, `revision_incompatible`, `source_unavailable`) and
    no result; it is never refitted on other bytes.
  - ER07: `/clocks/fit` is a session-safe read (`SESSION_READS`); the three declaration routes
    are refused while a review session is active (the saved bodies sit outside the session
    view). `case_clock_declaration_saved` is filtered like other exhibit events.
- **Web** (Timeline tab, inside the existing "Clocks" card; no new tab).
  - `DeviceLogs.tsx`: a "Device logs" table (exhibit, file, device, time column, written as,
    records, no readable time, SHA-256) and an "Add a device log" form. Only the header row is
    read in the browser, to offer its column names; the declaration (device kind, time column,
    optional record id and event columns, time format, resolution, rounding, optional label)
    goes to the existing `POST /device-logs`. The workspace is refreshed after an add.
  - `ClocksPanel.tsx` now calls `/clocks/fit`: "Clock model" (offset only / offset and linear
    drift), "Drift bound (ppm)", "Minimum anchor span (s)". A "Clock drift" table shows each
    segment's anchors, span, estimate and range (range ends rounded outward to 0.1 ppm), or
    "Withheld: <reason>". Under drift the segments table says "Offset at first anchor".
  - `ClockDeclarations.tsx`: "Save as the declaration of <device>" saves the anchors that
    include that device, its resets and its rows to place under the current settings. The
    "Saved clock declarations" table lists every version (model, counts, saved time, hash, how
    the lane uses it) with "Load", which puts a version back into the form.
  - "Timeline lane": `This visit's fit` (default, the RP11 behaviour), `Saved declarations
    (latest version of each device)`, or `Off`. The Timeline's reconciled card and lane take a
    `ClockLane` (fits of one snapshot plus their source), so the table gains a "From" column
    ("this visit's fit" / "E2 declaration v2"). Intervals are still never counted.
- **Fixture** (`tests/fixtures/synthetic_only/clocks_drift/`, from `scripts/make_clocks_drift.py`,
  deterministic): a door log E1 (reference, whole seconds truncated) and a CCTV log E2 (42.3 s
  slow, running slow by 150 ppm, 0.1 s); anchors A1/A2/A3 over six hours, held-out H1, two
  targets 4 s apart, and a short pair (A1, A1b 20 s apart). No constant offset fits the three
  anchors; a drift within 300 ppm does.

## Decisions

1. **New route and payload, not a changed v1.** `clocks-v1` has `model: "offset"` fixed and its
   module may not be edited from a parallel lane, so drift is `clocks-v2` on `/clocks/fit`.
   `/clocks/reconcile` stays for existing callers; the panel uses `/clocks/fit` for both models
   (a test checks that the offset fit equals v1 field for field on the harbour fixture).
2. **Drift estimate under either model.** With offset-only it is a diagnostic: a range that
   excludes zero shows the offset model does not fit (the drift fixture does exactly this).
3. **Point estimate plus feasible range.** The range is exact for the declared intervals (it is
   not a statistical confidence interval); the least-squares estimate is a summary, never used
   for placement. Placement under `drift` uses the examiner's declared ppm bound, not the
   estimate.
4. **Withholding.** Fewer than two fit anchors, a span below the declared minimum, repeated
   anchor ids, contradictory anchors, or a rate the anchors do not constrain within ±10,000
   ppm withhold the estimate; under `drift` the same span rule withholds placements.
5. **A declaration belongs to one device.** It names the reference log and only the device's
   own targets and resets, so "latest version per device" is well defined. The saved body pins
   exact record refs (hash, parse revision, native time), so a changed log makes the
   declaration unavailable instead of silently moving.
6. **Explicit policy.** The API requires `policy`; the UI defaults to this visit's fit (as
   before) and reads saved declarations only after the examiner picks them. A new visit never
   starts on saved declarations.
7. **Upload goes to `/device-logs`, not the intake queue.** The clock routes read
   `case["device_logs"]`; intake-committed device logs land in `case["artifacts"]` and are not
   visible to clocks (see limits).

## Tests (exact)

- `tests/bt01_clocks/test_clock_drift_core.py` (9): fixture matches its generator; offset-only
  is inconsistent while the drift range holds the true rate and excludes zero; the drift model
  places targets and the held-out record with truth inside, order `before`; withheld for a short
  span, one anchor, and an unconstrained rate; duplicate and contradictory anchors withhold;
  drift never narrows offset-only bounds on the drift-free harbour data (and zero rate stays in
  its ranges); 150 randomized scenarios with truth slope inside the range and truth inside the
  drift bounds; declaration body rules; no labels in the payload.
- `tests/w1_g_api/test_clock_fit_api.py` (7): drift fit through the route (envelope, revision,
  truth in bounds, no labels); offset fit reports the contradiction and the rate; withheld with
  short anchors (`insufficient`, `drift_inconclusive`); request validation and stale snapshot;
  offset fit equals the v1 route; versioning, `created: false`, list order, required policy,
  latest version applied, audit and history without native times, device-log deletion ->
  `unavailable`; refusals for a reference as device, targets off the device, tampered native
  time, duplicate anchor record, stale snapshot (nothing saved).
- `tests/w1_g_api/test_review_sessions.py`: the four new routes are classified and probed.
- `apps/web/e2e/case-clocks-followups.spec.ts` (3, live API): add both logs from the Clocks card
  in an empty case, offset contradiction with the drift range, drift fit ready with held-out and
  order, no sideways scroll at 1280 px; withheld drift with close anchors; save two versions,
  lane off by default, "Saved declarations" draws three intervals from v2 with the "From"
  column, v1 "older version, not used", Off, reload keeps versions and starts with nothing
  drawn, Load v1 restores the form.
- Regression: `case-clocks.spec.ts`, `case-timeline-mixed.spec.ts` and the workspace set.

## Known limits

- Device logs added through the intake queue (RP02) are kept as artifacts and are not read by
  the clock routes; only `/device-logs` (and the new form) feeds clocks.
- One drift bound per fit (per saved declaration); no per-device-class default is chosen or
  frozen by the product. The examiner declares it.
- The lane applies only the latest version of each device; pinning an older version needs a
  further policy.
- Saved declarations are not part of case export or the exhibit package.
- Native times near 1e9 s: the LP solves relative to the earliest anchor, as before; slope
  precision is far below 0.1 ppm on the fixtures but has not been characterized on long logs.

## For Codex evaluation

- How to choose and freeze a ppm bound per device class before seeing a case (and whether a
  bound should come from the held-out checks).
- Coverage of the feasible rate range on realistic anchor sets with real quantization, and
  whether the least-squares point estimate is a useful summary or should be dropped.
- Whether joint feasibility (shared slope) should tighten order beyond marginal intervals once
  drift is allowed.
