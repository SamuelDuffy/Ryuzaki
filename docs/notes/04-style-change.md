# 04 Style change: contracts, deterministic scan, case route, synthetic smoke run

Roadmap: [docs/roadmap/04-style-change.md](../roadmap/04-style-change.md). This covers the
"Examiner workflow and contract" section on the back end only (there is no UI), the scan
mechanics of "Offline baseline", and the mechanics half of "Prove it before release".

The owner narrowed the scope during this task. The offline evaluation is a seeded synthetic
smoke run that proves the mechanics, and no real-data study was run. Codex owns research and
validation. The interface and protocol it should use are listed in
[For Codex evaluation](#for-codex-evaluation). **The case-facing result is labelled
experimental and the claim stays off.**

## What was built

- **Contracts** in `packages/core/textstyle_core/schemas/style_change.py` (new; no existing
  contract changed).
  - `StyleChangeResult` is an `AnalysisResult` with the payload typed. It uses feature
    `style_change_scan`, class `algorithmic_candidate` and payload version `style-change-v1`.
  - `StyleChangePayload` has the following fields:
    - Fixed flags: `exploratory: true`, `claim_enabled: false` and
      `excluded_from: [comparison_verdict, comparison_report]`.
    - The pinned selection (`StyleChangeSelection`: one account ref, its exhibit, `start`,
      `reference_end`, `end`, `include_assumed`).
    - The frozen `StyleChangeConfig`, the tokenizer, the feature registry version, the file
      SHA-256 and the parse revision.
    - `StyleChangeCounts`. Every message of the account appears exactly once in one of these:
      outside the range; excluded by a pinned rule (`system`/`bot`/`quote`/`forward`/`empty`/
      `media`/`repeated`/`undated`/`assumed_time`); used; or a dropped tail. The counts also
      cover the capped messages, windows, and boundaries by eligibility.
    - The ordered `StyleChangeWindow`s: role, usable, source row ordinals, first/last
      `MessageRef`, median tokens per message, per-family standardized deviation (descriptive),
      and the activity overlay (distinct conversations).
    - The `StyleChangeBoundary` list: statistic, family statistics, eligibility and reason,
      and `tied_timestamp`.
    - `scan_value`, `length_band` and `StyleChangeLocalization`. The localization has the
      peak, the near-peak region, the margin (None if not fitted), the range and its width,
      and `coverage_claim: false`.
    - The null fields (run id, population, score: all None on the case route).
    - The outcome: `possible_style_change` / `no_supported_change` / `abstain`, with
      abstention codes.
    - `StyleChangeConfound`s: `platform`, `length` and `conversations` are measured; `topic`,
      `register` and `device` are `not_measured`. There is also `topic_overlay:
      not_measured`.
  - `StyleChangeNull` and `StyleChangeNullStratum` hold a calibration. It has sorted stable
    maxima per length band and boundary-count stratum, a cutoff, a localization margin, and
    the config digest it was computed under.
- **Computation** in `packages/core/textstyle_core/style_change.py`, `scan()`. It is
  deterministic and its only output is the payload (no I/O, no logging).
  1. Partition the account's messages. Undated messages are omitted and disclosed. Assumed
     times are used only with opt-in. Out-of-range messages are counted. Scoring-ineligible
     messages (core `classify`) are excluded by their code. A case- and whitespace-folded
     repeat of 20 or more characters is excluded as `repeated`. Messages are then ordered by
     UTC, then source ordinal.
  2. `windows.build_windows` runs **separately** over the reference interval and the scan
     interval. Defaults: 128 target tokens, at least 5 messages per usable window, at least 8
     usable reference windows, 4 windows per side.
  3. Reference fit. For each feature statistic (the first aggregation of each registry
     feature, in 5 families: length, casing, punctuation, emoji, function words), take the
     median and MAD over the usable reference windows. The scale is
     `max(1.4826·MAD, fixed floor)`.
  4. Standardize every window and clip to ±5. At each boundary, take per statistic
     |median of the 4 right windows − median of the 4 left|. Average within each family, then
     take the weighted mean over families. Weights are equal and set a priori. A family
     needs at least 50% of its statistics defined, and the statistic needs at least 3
     families. **It reads window order only, never times.**
  5. Mark boundaries ineligible for a sparse window, missing coverage, or an inter-message gap
     of more than 90 days inside their 8 windows. The run statistic is the maximum over
     eligible boundaries, with the earliest boundary winning a tie. The region is the
     contiguous boundaries at or above 0.9 × peak. A near-peak boundary outside the region
     gives `ambiguous_peaks`. A UTC tie across the peak boundary gives
     `unresolved_chronology`.
  6. A null is matched by length band, eligible-boundary count and reference support, and only
     under the same config digest. **The case route passes no null, so every case result
     abstains with `null_not_calibrated`.**
- **Case route** in `apps/api/textstyle_api/style_change.py`:
  `GET /v1/cases/{id}/style-change?account_ref=&start=&reference_end=&end=&include_assumed=&snapshot_id=`
  returns `CaseStyleChangeResponse {snapshot, sources, result}` with `Cache-Control: no-store`.
  - The scope is narrowed to the account's own exhibit. Account refs are exhibit-scoped, so
    E2's matching `harbour-desk` label stays out of the scope.
  - Errors:
    - 400 `invalid_selection` (not start < reference_end < end)
    - 400 `too_many_windows` (more than 400)
    - 400 `invalid_scope`
    - 409 `snapshot_changed` (a stale `snapshot_id` blocks a replay)
    - 409 `source_unavailable`
    - 422 `unknown_account_ref`
  - `status` is `insufficient` for `insufficient_reference`, `insufficient_scan` or
    `gap_across_candidate`. Otherwise it is `ready`, and the abstention is in the payload.
  - `evidence_refs` are the two source rows on either side of the peak, and they open
    through the audited foundation message view.
- **Fixture**: `tests/fixtures/synthetic_only/harbour_stream/`, made by
  `scripts/make_harbour_stream.py` (a test checks it byte for byte).
  - E3 is a Discord export: 192 `harbour-desk` messages of exactly 16 tokens, so each
    128-token window holds exactly 8 messages.
  - The profile changes from A to B after window 14 (rows 127/128). Windows 0–7 are the
    reference.
  - It also has a second account, a media placeholder, an exact repeat and a bot message.
- **Protocol helpers** in `packages/eval/textstyle_eval/style_change.py`: `fit_null`,
  `fit_margin`, `evaluate`, `gate_status`, `cluster_bootstrap` and the exact one-sided
  Clopper–Pearson bound.
- **Smoke run**: `scripts/style_change_smoke.py`.
- `apps/api/openapi.json` and `apps/web/lib/api/schema.d.ts` were regenerated. No web code
  changed.

## Decisions (owner to confirm)

1. **The claim is off by construction.** The case route uses no null, so it can only
   abstain (`null_not_calibrated`). `claim_enabled` is the literal `false` in the contract.
   Enabling a claim needs both a contract change and a calibration run that passed the gate.
2. **The reference fit is isolated.** Reference windows are built from reference-interval
   messages only. Scan-interval text, the scan end and the assumed-time opt-in for scan rows
   therefore cannot change them or their fit. A test covers each of these controls.
3. **Statistic and eligibility are separate.** The statistic uses order only. Gaps and ties
   affect eligibility and localization, not the score. So changing the times while keeping
   their order gives identical text scores.
4. **Localization resolution on the fixture.** The median of four windows ignores one
   contaminated window. Boundaries 14, 15 and 16 therefore score almost the same, and the peak
   is boundary 14 (one window before the true shift). The region [14, 16] holds the true
   boundary. Tests assert that the true boundary is inside the region and the error is at most
   one window, not that they match exactly.
5. **Ties.** A tie inside one exhibit is ordered by source ordinal. A tie across the peak
   boundary still makes localization abstain (`unresolved_chronology`), because the roadmap
   treats such a tie as unlocalizable. On minute-resolution sources this may abstain often.
   Codex should measure it.
6. **Undeclared long gaps.** No source declares outages yet (see the 02 notes). A gap of more
   than 90 days inside a boundary's 8 windows makes that boundary ineligible.
7. **The scan route is not audited**, like the timeline and events listings, because it
   returns no text. Opening a source row goes through the audited message view.
8. **Weights and coverage minimums were set a priori.** They were not frozen on a development
   cohort, because no real development cohort was used. The smoke run keeps a dev split in
   reserve.

## Smoke run (synthetic, executed)

`uv run python scripts/style_change_smoke.py --seed 4 --writers 100 --bootstrap 1000` writes
`artifacts/runs/style_change_smoke-ed4f9092/report.json`. That file is on the research
allowlist and holds aggregates, hashes, versions, seed and the command. It contains no text.

- **Writers.** 100 synthetic writers, split before any history was built: dev 20 (reserved),
  calibration 40, evaluation 40. `split_hashes` are in the report.
- **Histories.**
  - Calibration: 40 stable and 16 switch histories.
  - Evaluation: 40 stable and 18 switch histories. 40 distinct authors and 22 contributor
    clusters.
- **Calibration.** One stratum (medium band, 13 eligible boundaries). The cutoff is the
  nearest-rank 95th percentile of the 40 stable maxima. The fitted margin is 0 windows.
- **Mechanics** (all executed and all passed, 58/58 evaluation histories):
  - the replay is identical;
  - the reference fit is unchanged by the scan controls;
  - the text scores are unchanged by times that keep their order.
  - Through the API on the fixture:
    - the replay gives the same `result_id`;
    - a stale snapshot gives 409 `snapshot_changed`;
    - the peak is 14 and the region is [14, 16] for the true boundary 15;
    - `claim_enabled=false`, and the outcome abstains with `null_not_calibrated`.
- **Synthetic recoverability (evaluation cohort).** Every number below is from `report.json`
  → `evaluation_metrics`.

| Metric | Value | Denominator |
| --- | --- | --- |
| False flags per decided stable history | 3/34 = 0.088. Exact one-sided 95% upper bound 0.213; cluster-bootstrap one-sided upper bound 0.162 | 34 histories, 34 authors, 21 clusters |
| False flags by stratum | none 1/15, topic_change 2/11, schedule_change 0/8 | |
| Sensitivity per decided switch | 18/18 = 1.0 | 18 histories, 36 authors |
| Localized within 2 windows (per all switches and per localized true switch) | 18/18 | |
| Median localization error | 0 windows, 0 s | |
| Range coverage / median width | 18/18; 3 windows | |
| Abstention | 6/58 = 0.103, all `ambiguous_peaks` (stable histories) | 58 histories |

- **Gate.** The provisional pilot gates are not met: the false-flag upper 95% bound is 0.213
  against a limit of 0.10. The other four gates pass on synthetic data. Even if all five
  passed, the run could not enable a claim. Its positives are synthetic switches between two
  shared profiles, and there are no independently sourced case-like positives. **The feature
  stays in research.**

## For Codex evaluation

**Interface.** Call these and do not re-implement them:

- `textstyle_core.style_change.scan(items, selection, *, importer, file_sha256, parse_revision, config=None, null=None) -> StyleChangePayload`
  - `items` is a sequence of `(EvidenceEvent, parsed_text)` for one account.
  - `selection` is a `StyleChangeSelection`.
  - Text never leaves the call.
- `textstyle_core.style_change.config_sha256(config)` gives the digest a null must carry.
- `textstyle_eval.style_change.ScannedHistory(history_id, authors, true_boundary, strata, payload)`
- `textstyle_eval.style_change.fit_null(stable, *, run_id, population, config, quantile=0.95, margin_windows=None, min_histories=20) -> StyleChangeNull | None`
  (calibration stable histories only).
- `textstyle_eval.style_change.fit_margin(switches, *, target=0.9, max_margin=8) -> int | None`
  (a separate labeled calibration subset).
- `textstyle_eval.style_change.evaluate(stable, switches, *, n_resamples=1000, seed) -> dict`
  (metrics, denominators, authors and clusters, plus `gates`).
- Reference CLI: `uv run python scripts/style_change_smoke.py --seed 4 --writers 100 --bootstrap 1000`.
  A real-data driver should keep its structure: split, build, scan the calibration cohort
  without a null, fit the null and margin, scan the evaluation cohort with them, run
  `evaluate`, and write `artifacts/runs/<run_id>/report.json`.
- Enabling the case route needs these changes:
  1. Load a passed `StyleChangeNull` from that run.
  2. Pass it as `null=` in `apps/api/textstyle_api/style_change.py`.
  3. Change the contract's `claim_enabled` literal, which is a shared-contract change for the
     owner.
  4. Name `null_population` wherever the score is shown.

**Frozen protocol** (the roadmap, made concrete; keep `StyleChangeConfig()` defaults unless a
development cohort freezes new ones *before* calibration):

1. **Cohorts.** Freeze dev, calibration and evaluation cohorts by author or alias, by
   source/conversation and by duplicate family, **before** any window is built. Exclude prior
   sealed test material and previously analyzed evaluation material. Every Ubuntu IRC nick
   with 110 or more lines is already train, val, sealed test or fresh test, so only the IRC
   *train* split is usable for development. Record the split hashes.
2. **Positives.**
   - Controlled, consented writer switches with independent source labels, and natural
     confirmed changes where available.
   - Match switch positives on topic and length (length band of the two contributors).
   - Synthetic splices measure recoverability only.
   - A case-facing pilot requires independently sourced case-like positives.
3. **Negatives.** Measured same-writer histories that change topic, register, device or
   schedule. Tag them as strata.
4. **Null.** Whole-series maxima of stable calibration histories. Stratify by length band,
   eligible-boundary count (scan length) and minimum reference support. The cutoff is the
   nearest-rank 95th percentile. Fit the margin on a separate labeled calibration subset.
5. **Evaluation.** Apply the null and margin unchanged. Report:
   - false flags per eligible stable history;
   - sensitivity per eligible switch history;
   - correct localization per all switches and per localized true switch;
   - error in windows and in elapsed time;
   - interval coverage and width;
   - abstention by cause and stratum;
   - authors, streams and conversations per denominator.
   Bootstrap independent history clusters (`cluster_bootstrap` over contributor components).
6. Treat re-selecting a date range on the same evidence as another look, not a new sample.

**Gate** (all of these, on the evaluation cohort, before any case-facing claim):

- the false-flag one-sided upper 95% bound is ≤ 10%, taking the larger of the exact bound and
  the cluster-bootstrap bound;
- sensitivity is ≥ 70%;
- ≥ 80% of localized switches fall within 2 usable windows;
- the median range width is ≤ 4 windows;
- abstention is ≤ 25%;
- each confound stratum is inspected separately;
- independently sourced case-like positives are present;
- interval coverage has been checked on held-out switches before any coverage is claimed.

A failed gate, wide intervals or missing independent positives keep the feature in research.

## Commands and outcomes

- `uv run ruff check .` and `uv run ruff format --check .` passed.
- `uv run mypy` reported no issues in 369 files.
- `uv run pytest -m "not slow"`: 1348 passed, 1 skipped (torch).
- `uv run python -m textstyle_api.openapi_export` and `(cd apps/web && npm run gen:api)`
  regenerated the API schema and the web types.
- `npm run lint` gave 0 errors. The 68 warnings were already there.
- New tests:
  - `tests/style_change/test_scan.py` (15): shift and anchors, replay, altered times,
    reference fit vs. controls, steady and topic-only, drift, long gaps, sparse samples, ties,
    duplicate exports, shuffled rows, competing peaks, count partition, the null path, no text.
  - `tests/style_change/test_protocol.py` (4).
  - `tests/w1_g_api/test_style_change.py` (5):
    - the fixture matches its generator;
    - the walkthrough (E2 label out of scope, anchors, audited view, replay, no text in the
      body or logs);
    - a stale snapshot blocks replay;
    - errors use the envelope;
    - no exploratory result enters a comparison verdict, its report or the printable
      document, and the `ComparisonReport` schema has no place for one.

## Known limits

- Every message is re-parsed on each request. The timeline projection cache holds no text,
  so it is not used here.
- One language (the registry's English function-word lists) and one account per scan.
  Activity and topic overlays are minimal: conversations per window; topic is not measured.
- There is no UI, and so no keyboard-focus test of the case lane yet. The UI handoff must
  add a Playwright spec for focusing and linking source anchors by keyboard.
