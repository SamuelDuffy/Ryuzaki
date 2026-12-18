# 02 Timeline, handoff 3: heatmap, turn latency, event windows (API only)

Roadmap: [docs/roadmap/02-timeline.md](../roadmap/02-timeline.md), implementation handoff 3.
Built on `742baf1` (main, with handoff 1). This change has no UI. The Timeline view (handoff 2)
and the display of these results need the owner's visual approval first.

## What was built
- **Contracts** (`packages/core/textstyle_core/schemas/activity.py`, new):
  - `HeatmapResult`, `EventWindowsResult` and `TurnLatencyResult` are `AnalysisResult`s with
    typed payloads. Their features are `activity_heatmap`, `event_windows` and `turn_latency`,
    all `derived_measurement`.
  - `CoverageInterval` is a declared half-open UTC interval per exhibit.
  - The validators enforce the semantics: cells add up to `n_counted`; covered time is given
    exactly when coverage is common; rates are given exactly when compared; the two windows
    meet at the event; withheld conversations measure nothing.
- **Additive change to handoff 1's contract:** `TimelineSelection.local_cell` (`LocalCell`:
  zone, weekday, hour). The records route takes `tz`, `local_weekday` and `local_hour`
  together, so a heatmap cell drills into exactly its records. Every selection now dumps
  `local_cell: null`, so timeline `result_id`s differ from before. Nothing stores them.
- **Computation** (`packages/core/textstyle_core/activity.py`). It reads metadata only:
  - **Heatmap:** weekday × local hour, all 168 cells, in an IANA zone.
    - `elapsed_seconds` is the time in the range that reads as that cell on the local clock.
      Both instances of a repeated hour are added; a skipped hour adds 0.
    - `covered_seconds` is given only when every selected source has the same declaration
      (`coverage_status`: `not_declared` / `declared_common` / `differs_across_sources`).
      Exposure is never pooled across sources whose coverage differs.
    - The hour walk reuses handoff 1's `bins`. A range is capped at about 3 years
      (`range_too_long`).
  - **Event windows:** `[event - d, event)` and `[event, event + d)` in elapsed time.
    - Bounds are given in UTC and on the display clock.
    - Output: counts, `count_difference` (after − before) and a per-source comparison.
    - Rates per covered hour only where both windows are fully covered by that source's
      declaration. Otherwise `coverage_not_declared` or `incomplete_coverage`, with no rates.
    - The event must carry an offset (`invalid_event_time`), so there is no ambiguity at a
      DST fold. `event_label_is_annotation: true`: no causal claim.
  - **Turn latency:** per conversation (exhibit-scoped ref).
    - Records are ordered by UTC, then source row. Runs are formed on every record of the
      conversation, not only those of the filtered accounts.
    - A transition goes from the last record of one run to the first of the next speaker's.
    - Skipped, by reason:
      - `timestamp_tie`: a mixed-speaker tie at either end;
      - `outside_range`: an endpoint is outside the range;
      - `coverage_gap`: a declaration exists and no declared span covers the whole gap.
    - The account filter keeps transitions *opened* by a selected account and counts the rest
      as `n_other_responders`. It cannot create adjacency.
    - Per conversation: n, median, min, max, and up to 50 transitions with both refs.
- **API** (`apps/api/textstyle_api/activity.py`, on `cases_router`):
  - `GET /v1/cases/{id}/timeline/heatmap`, `/timeline/event` and `/timeline/latency`.
  - Same scope, snapshot, cache, `no-store` and partial-source handling as the timeline route.
  - `coverage=E1/<start>/<end>` (repeatable). New errors: `invalid_coverage`,
    `coverage_outside_scope`, `invalid_event_time`, `range_too_long`.
  - `openapi.json` and `apps/web/lib/api/schema.d.ts` were regenerated.

## Decisions
1. **Coverage is declared, never inferred.** No importer records when an export was
   capturing, and first/last messages are bounds, not exposure (roadmap). A declaration is an
   examiner statement in the request. The result carries it (`coverage_basis`, the merged
   intervals) and it goes into the config digest. It is not stored, because Phase 01 has no
   coverage record. Storing declarations on the case would be its own change.
2. **Undated rows withhold the whole conversation's latency** (`undated_row`). No importer
   guarantees chronological row order, so the roadmap's barrier rule for such formats does not
   apply yet. Likewise, a conversation with assumed times under the explicit-only policy is
   withheld (`assumed_time_excluded`) rather than measured on a subset.
3. **The count difference is always given; rates are not.** The roadmap lists the count
   difference among the outputs. "Rate/change claims" are suppressed without comparable
   exposure, so rates and the rate difference are None there.
4. **The account filter selects by opening account.** "How fast did A answer" is the reading
   that cannot create transitions. Filtering to A in the fixture leaves one latency (B→A,
   3 min).

## Fixture gates (synthetic, `tests/w1_g_api/test_timeline_activity.py`)
| Gate | Result |
| --- | --- |
| NY fall-back 2025-11-02, 05:15Z and 06:15Z, complete declaration | Sunday 01 count 2, elapsed 7200 s, covered 7200 s. The day totals 25 h. The cell drilldown returns 2. Passes. |
| NY spring-forward 2025-03-09, 06:50Z and 07:10Z | Sunday 01 and Sunday 03 count 1 each. Sunday 02 has 0 elapsed. The day totals 23 h. Passes. |
| A 00:00, A 00:01, B 00:03, A 00:06; tied A/B in another conversation | Latencies 120 s and 180 s, median 150 s, from rows 1→2 and 2→3. With the filter on A: only 180 s, and 1 other responder. Tied conversation: 0 transitions, `timestamp_tie` 1. Passes. |
| Event 12:00Z ±1 h, rows 11:00, 11:59, 12:00, 12:05, 13:00 | Before 2, after 2, 13:00 excluded. Declared 10:00–14:00: compared, 2.0/h each. Coverage cut at 12:30: counts unchanged, `incomplete_coverage`, no rates. Passes. |
| Brute-force minute scan | 25 random windows (1 h to 4 days) in 10 zones, including Lord Howe, Chatham, Kathmandu, Casablanca, Troll and Apia. Every cell's count and elapsed seconds match. Passes. |
| Cell drilldowns | 60 records: each non-empty cell's records equal its count, with no duplicates, and the union equals `n_counted`. Passes. |
| Harbour Dispatch | Heatmap, latency and event results validate. No fixture text appears in any payload or log. Passes. |

## Measured timings
`uv run python scripts/bench_activity.py`, core functions only. It uses 100k synthetic events
over 3 years in one exhibit with 100 conversations, on the owner's Mac (the same host as
handoff 1's numbers), 3 runs:

| Computation | Runs |
| --- | --- |
| heatmap, 3 years, America/New_York | 210, 207, 207 ms |
| event windows, ±1 day | 43, 40, 41 ms |
| turn latency, all conversations | 253, 358, 239 ms |

API overhead (projection load, cached after the first request) is as measured in handoff 1.

## Known limits
- Declarations are per request and are not stored on the case.
- Event windows scan the scoped events once per source. That is fine at 100k; many sources
  would want an index.
- Latency lists up to 500 conversations and 50 transitions each. Totals and statistics use all
  of them.
- Latency never pools across exhibits: the same conversation in two exports is two
  conversations, as in Phase 01.
