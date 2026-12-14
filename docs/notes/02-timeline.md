# 02 Timeline, handoff 1: case timeline aggregation

Roadmap: [docs/roadmap/02-timeline.md](../roadmap/02-timeline.md), implementation handoff 1.
Built on `eb7cffe` (main, with Phase 01 steps 1–3). Charts, UI, the heatmap, latency and event
comparison are not part of this change.

## What was built

- **Contracts** (`packages/core/textstyle_core/schemas/timeline.py`, new; nothing in Phase 01
  was redefined):
  - `TimelinePayload` is the typed payload of an `AnalysisResult`. It sets feature
    `timeline_counts`, `observation_class="derived_measurement"` and `payload_version`
    `timeline-v1`.
  - `TimelineResult` subclasses `AnalysisResult` and only narrows `payload`. Its JSON and
    `result_id` are identical to the generic envelope's, and a test validates the same body
    as both.
  - `TimelineBucket` holds the half-open `[start_utc, end_utc)`, `local_label`, the offset
    and zone abbreviation at the start and at the end, `duration_seconds`, `clipped`,
    `count`, `n_explicit` and `n_assumed`.
  - `TimelineStatusCounts` holds explicit and assumed records in range, dated records outside
    the range, undated records split into missing and invalid, and `n_counted`. A validator
    checks that the counts partition the records in scope.
  - `TimelineTimePolicy` holds `include_assumed` and its label (`explicit_only` /
    `explicit_and_assumed`).
  - `TimelineSelection` is the drilldown contract. `kind` is `dated` or `undated`. A `dated`
    selection takes a UTC range and the policy. An `undated` selection takes no range and no
    policy.
  - The payload also states `count_unit="parsed_record"`,
    `duplicate_policy="each_ref_counted"`, `range_source`, the IANA zone and the tz database
    version (`2026c` on this host).
- **Bucketing** (`packages/core/textstyle_core/timeline.py`):
  - A bucket is a maximal run of instants with the same local key. For hours the key is the
    wall hour plus the UTC offset; for days the local date; for weeks the local Monday; for
    months the local year and month.
  - Boundaries come from two sources: the local unit starts, using both folds where a wall
    time repeats, and offset transitions found by bisection. Adjacent runs with the same key
    are then merged.
  - So a repeated hour at fall-back gives two buckets with the same label and distinct UTC
    bounds, offsets and abbreviations (EDT/EST). A skipped hour gives no bucket. A local day
    reports its real length (23 or 25 hours).
  - The first and last buckets are clipped to the range and flagged `clipped`. There are at
    most 400 buckets, and the size is checked before any large enumeration.
  - `aggregate()` counts with bisect over sorted UTC instants. `select()` returns the records
    behind a selection.
- **API** (`apps/api/textstyle_api/timeline.py`, on `cases_router`, next to the evidence
  routes):
  - `GET /v1/cases/{id}/timeline` takes `file_id`*, `account_ref`*, `start`/`end` (UTC with an
    offset, half-open), `tz` (IANA, default `UTC`), `granularity` (`hour`/`day`/`week`/`month`,
    default `day`), `include_assumed` and an optional `snapshot_id`. It returns
    `CaseTimelineResponse {snapshot, sources, result: TimelineResult}`.
  - `GET /v1/cases/{id}/timeline/records` requires `snapshot_id` and takes `kind`, the same
    scope fields, `start`/`end`, `include_assumed`, `limit` (≤200) and `cursor`. It returns
    `TimelineRecordsPage` with metadata `EvidenceEvent`s only, ordered by UTC time, then
    exhibit number, then row.
    - The cursor is bound to the snapshot, the scope and the selection.
    - A bucket's records are the `dated` selection over that bucket's bounds, with the same
      scope and policy.
  - Both routes send `no-store`.
  - New errors:
    - 400 `invalid_timezone`
    - 400 `too_many_buckets` (the message suggests a coarser granularity or a narrower range)
    - 400 `invalid_selection`
  - The Phase 01 codes still apply: `invalid_scope`, `cursor_mismatch`, 409
    `snapshot_changed` / `source_unavailable`, 422 `unknown_file` / `unknown_account_ref`.
  - An unreadable source makes the result `partial` with reason `source_unavailable`.
- **Small Phase 01 changes, backward compatible:**
  - `evidence_events.py`: scope validation, cursor checks and scoped loading moved into
    `resolve_scope`, `cursor_position` and `load_scope`. Behaviour is unchanged and the
    foundation tests pass as before.
  - `_Loaded` gained `n_unparsed`.
  - `project_events` memoizes account and conversation refs per label inside one exhibit. The
    output is identical.
- `apps/api/openapi.json` and `apps/web/lib/api/schema.d.ts` were regenerated. No web code
  changed.

## Decisions

1. **Range semantics.**
   - With no `start`/`end`, the range runs from the bucket of the first admitted record to
     the bucket of the last (`range_source=data_extent`).
   - With one bound given, the other comes from the data inside it (`mixed`).
   - With no admitted dated record and no requested range, the result has no range and no
     buckets. Its status is `ready`, because zero is an observed count.
   - A requested range lists zero-count buckets.
2. **Time states.**
   - Explicit times are always counted.
   - Assumed times (zoneless, read as UTC) are counted only with `include_assumed=true`. Each
     bucket reports `n_assumed` either way, and the policy label sits in the payload and its
     config digest.
   - Unknown times never enter a bucket. They form the undated list, limited only by the
     sources and accounts selected, never by the range, with missing (`absent`) and invalid
     (`unreadable`) counted separately.
3. **Same snapshot.** The drilldown route requires `snapshot_id` and answers 409 if the case
   changed, so a count and its table can't come from different snapshots.
4. **Projection cache** (process memory, one per app/case store; up to 300k events, least
   recently used dropped first).
   - It holds metadata events only (no text), keyed by case, exhibit, file SHA-256 and parse
     revision.
   - Every hit re-reads the exhibit bytes and checks their hash, so a changed or removed source
     is reported unavailable, never served from memory. A test covers this.
   - The message-view route is not cached.
5. `duration_seconds` is elapsed time, not coverage. No source declares when it was recording,
   so there are no exposure or rate claims.

## Fixture gates (synthetic)

| Gate | Result |
| --- | --- |
| NY fall-back 2025-11-02, events 05:15Z and 06:15Z | Two `2025-11-02T01:00` buckets: `-04:00 EDT` [05Z,06Z) count 1, and `-05:00 EST` [06Z,07Z) count 1. The day bucket is 25 h. Passes. |
| NY spring-forward 2025-03-09, 06:50Z and 07:10Z | Buckets `01:00` and `03:00` with count 1 each and no `02:00` bucket. The day is 23 h. Passes. |
| Explicit, naive, invalid and missing rows | By default the range counts the explicit row only, and `n_assumed` shows the naive one. The opt-in adds it. Undated: missing 1 and invalid 1, kept separate. Passes. |
| Brute-force oracle | Every quarter hour is scanned over random windows in 40 zones and 4 granularities, and around every 2024–2026 transition in 15 tricky zones (Lord Howe, Chatham, Kathmandu, Troll, Casablanca and others). The bins match exactly. Counts and selections over 30 random event sets (both policies) also match. |
| Drilldown reproduces counts | For every bucket, the paged records (limit 3) equal its count, with no duplicates. The union equals the range selection, and the undated list equals missing plus invalid. Checked on every API test case. |
| Harbour Dispatch | See the walkthrough below. |

Harbour Dispatch walkthrough (API level):

- With E1 alone, the 5 dated records match the fixture refs and UTC times.
- Adding E2 exposes its undated records. The committed fixture has **two**, E2 rows 5
  (`absent`) and 6 (`unreadable`). The roadmap text says "single". The single record with no
  date at all is row 5; row 6 has an unreadable time.
- The exact repeat (E1#4 and E2#0) stays as two records. E2#0 has an assumed time, so it is
  counted only with the opt-in.
- A ±5 min brush around the explicit reply (E1#1, 07:42Z) gives one clipped hour bucket with
  count 1. Its record has `reply.status=resolved`, and it opens through the audited
  message-view route.
- No fixture text appears in any timeline payload or log.

## Measured timings

`uv run python scripts/bench_timeline.py --records 10000 100000 --cold 5 --warm 20`

- **Host:** Apple M5 (10 cores, 24 GB), macOS (Darwin 25.6.0), Python 3.11.16. Measured
  in-process with the FastAPI TestClient, so there is no network. The machine was otherwise
  idle.
- **Workload:** synthetic mapped CSV, 10k records per exhibit (1 exhibit for 10k, 10 for 100k),
  spread over 2025. 80% explicit, 15% zoneless, 3% missing, 2% unreadable; 20 accounts.
- **Cold** is the first request on a fresh app (5 samples). **Warm** repeats the request on
  that app (20 samples).

| Records | Query | Cold p50 / p95 (ms) | Warm p50 / p95 (ms) | Response bytes |
| --- | --- | --- | --- | --- |
| 10k | day buckets, full year, America/New_York (≈366 bins) | 260.5 / 284.8 | 13.3 / 14.0 | 111,115 |
| 10k | hour buckets, 14 days, Europe/London, assumed included (336 bins, DST start) | 314.9 / 353.4 | 14.2 / 14.9 | 103,312 |
| 10k | records page (limit 100), one day | 398.9 / 523.4 | 5.6 / 6.2 | 14,762 |
| 100k | day buckets, full year, America/New_York | 3857.9 / 4433.2 | 183.2 / 194.5 | 115,142 |
| 100k | hour buckets, 14 days, Europe/London, assumed included | 3834.9 / 4074.5 | 165.3 / 174.1 | 106,607 |
| 100k | records page (limit 100), one day | 3746.0 / 4139.5 | 43.7 / 45.5 | 76,331 |

- **Warm:** aggregation meets the roadmap target (p95 < 750 ms, ≤400 bins, ≤100 records per
  page) at 100k.
- **Cold:** at 100k it does not (about 4 s). The time is spent re-parsing and projecting every
  exhibit on the first request. The UI handoff must show progress or offer a narrower scope on
  that path, as the roadmap asks.

## Commands and outcomes

- `uv run ruff check .` and `uv run ruff format --check .` passed.
- `uv run mypy` reported no issues in 355 files.
- `uv run pytest -m "not slow"`: 1303 passed, 1 skipped.
- `uv run python -m textstyle_api.openapi_export` regenerated `apps/api/openapi.json`.
- `cd apps/web && npm ci && npm run gen:api && npm run lint && npm run build`: lint gave
  0 errors (the 68 warnings were already there) and the build succeeded.
- New tests: `tests/w1_g_api/test_timeline.py` (13).

## Known limits

- The first request after start or after a case change re-parses every exhibit, which takes
  about 4 s at 100k records. A cache entry for a deleted case stays in memory, metadata only,
  until it is evicted or the app restarts. It is never served, because the case lookup and the
  byte check come first.
- Bucket boundaries depend on the installed tz database. Its version is recorded in the
  payload and the config digest, or None if it can't be found.
- Nothing in this change handles parse omissions per bucket, coverage declarations, exposure
  or rates.

## Remaining handoffs

- **2:** the Timeline case view: brush and date inputs, accessible bins, status counts, the
  paged table, jumps to the source, Playwright coverage of filter races and keyboard use, and
  a progress or narrower-scope state for cold requests over budget.
- **3:** the weekday × hour heatmap with covered hours, within-conversation turn latency and
  event comparison with coverage declarations, plus their oracles and timings.
