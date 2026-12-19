# RP integrated demo

Built `apps/web/e2e/harbour-review-demo.spec.ts` (plan section 7, "Integrated demo") and
`docs/demo/review-platform.md`. Five serial tests cover the ten steps on the real API: E1-E6 seeded,
E7-E10 through the intake queue (one bad file), the E7 OCR sidecar approved, search, audited views,
Timeline round trip, Shift-select / Reviewed / Bookmark / region note, reload from the URL, case
history, delete. Search terms, spans, regions, digests and the E8 native time are read from
`harbour_mixed/search_expected.json` and `expected.json`. Screenshots (one per step) only when
`WAVE3_GALLERY` is set.

## Decisions

- The queue gives the next free label (highest + 1), so E7 (image plus the bad file) goes in first,
  E8 is added through the exhibit route (declaration; no queue form, RP02 limit), then E9 and E10
  go through the queue.
- A finished intake batch leaves the queue, so E9 and E10 are checked in the exhibit list.
- Changing the scope re-runs the search (a new `s=` id with the same hits); the spec asserts an
  id is present, not a fixed one.
- Step 10 checks the case directory, the two SQLite files and the 404s; it uses `LIVE_API_DIR`.

## Integration bug fixed

`lib/caseHistory.ts` showed `search_run`, `derivative_*` as "Recorded event" and a `search_context`
view as "Viewed 1 removed example". They now read as sentences using ids, hashes and counts only
(never the query). RP07's note that derivative sentences belong to RP04 is superseded here.

## Limits

- Step 9 reads the history panel in `/workspace?case=<id>` (the saved-case bar); the case page has no panel.
- The door log's declaration is API-only.
