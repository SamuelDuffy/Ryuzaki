# Declared coverage in the case workspace

Closes the gap noted in [case-workspace-ui.md](case-workspace-ui.md): export coverage could only
be declared through the API's `coverage=E1/<start>/<end>` parameter
([02-timeline-handoff3.md](02-timeline-handoff3.md)), so covered hours and rates always read
"not declared" in the UI. No contract or API semantics changed. One API bug was fixed: see below.

## What was built
- **Sidebar section** (`components/cases/CoverageDeclarations.tsx`, below Accounts in the
  scope sidebar).
  - It is titled "Declared coverage". It says the declaration is the examiner's statement of
    when each export was recording, and that the export does not establish it.
  - The declarations are grouped by exhibit, one table row per half-open interval. A row shows
    its start and end in UTC, its length and, when the display zone is not UTC, its local
    bounds. Each row has a Remove button.
  - "Declare coverage" opens a form: the exhibit (only exhibits in scope are offered), then From
    and To, each a wall time with a UTC offset.
    - The offset is filled in from the display zone when the zone gives one offset. A repeated
      hour leaves it empty, naming both offsets, and so does a skipped hour.
    - Typing an offset overrides the zone. The interval is previewed in UTC.
  - Form validation: both bounds and both offsets are required, the offset is `±HH:MM`, start
    must be before end, there are no repeats, and the cap is 50.
- **URL scope.** `CaseScope.coverage` is serialised as `cov=E1/<startZ>/<endZ>,...`: both bounds
  are UTC instants, sorted and deduplicated. The hash checks only the shape. A reload, Back and
  Forward keep the declarations.
- **Requests.** `moduleQuery` sends the declarations of the exhibits in scope. With no exhibit
  filter, every declaration is sent. Only the heatmap, event and latency calls pass them.
  Modules that do not read coverage (timeline histogram, Reuse, Writing features) leave it out
  of their load keys, so a declaration does not re-run them. Reuse is the one that matters
  (about 11 s on a large scope).
- **API refusals inline.** A 400 `invalid_coverage` or 422 `coverage_outside_scope` from an
  activity route is shown in the sidebar section as "The service refused these declarations:
  <API message>". The message is tied to the declarations that were sent and is cleared by the
  next successful read. The panels still show their own error state.
- **Display.**
  - **Heatmap:** the coverage status in words: not declared, declared (common to every selected
    exhibit) or differs across sources. Under a common declaration it also gives the total
    covered hours and seconds against the elapsed time in the range (the sum of the payload's
    cells). In the List view, a cell with no covered time reads "not pooled" when coverage
    differs across sources.
  - **Event comparison, per-exhibit table:** each exhibit's coverage status (not declared,
    declared and fully covering both windows, or incomplete coverage) and the covered time before and
    after. Rates per covered hour (before → after) and the rate difference appear only when the
    payload's status is `compared`; otherwise the row reads "no rates". The table opens by
    default when coverage is declared.
  - **Turn latency:** unchanged. It already says that gaps outside declared coverage are
    skipped, and lists `coverage gap` among the skip reasons.

## API fix (no semantic change)
`_declared_json` in `apps/api/textstyle_api/activity.py` sorted the declared intervals as plain
dicts, so any request whose merged declarations held two or more intervals raised a TypeError
(HTTP 500). The UI sends several at once, so this was hit at once. It now sorts by exhibit, then
start, then end; the API already returned them in that order. A regression case in
`tests/w1_g_api/test_timeline_activity.py` sends two disjoint declarations to all three routes.
It fails before the fix and passes after.

## Decisions
1. **A declaration outside the scope is kept but not sent.** If the examiner narrows the
   exhibits, the rows stay and are marked "exhibit not in the scope: not sent". Sending them
   would turn every activity read into a 422. A declaration naming an exhibit that is not in the
   case (hand-edited URL) is sent anyway, so the API's 422 explains it.
2. **The URL checks shape only.** An impossible date or an end before the start in a hand-edited
   hash reaches the API. Its 400 is the authority and is shown inline.
3. **Stored and shown in UTC.** The local bounds are secondary text. Overlapping intervals are
   left as entered, and the API merges them (`declared_coverage` in the result).

## Tests and checks
- `e2e/case-coverage.spec.ts` (2 tests, live API, synthetic Harbour Dispatch E1 and E2):
  - Test 1: full declarations (E1 in UTC, E2 typed at +01:00) give compared event rates and
    common heatmap covered hours. A reload keeps them. Removing E2 gives "differs across
    sources" and E2 "not declared". A partial E1 interval (07:00 to 08:00) gives "incomplete
    coverage" with no rates. Removing the last one gives "not declared", and that survives a
    reload.
  - Test 2: form validation (start after end, missing offset, only exhibits in scope), the
    API's 400 for 30 February and its 422 for E9 shown inline, and Remove clearing the refusal.
- Full Playwright suite after merging main: 167 passed (production build, live API).
  `uv run pytest -m "not slow"`: 1752 passed.
- The Communications edge drawer's focus return now retries until the edge table's button
  exists. It focused the button one frame after closing, and after Back the table could still
  be reading, which made the integration walkthrough fail about 1 time in 6. It passed 8 of 8
  after the change.
- `npm run lint`: 0 errors (110 warnings, up from 106: complexity and length warnings in the
  touched panels). `npx tsc --noEmit` is clean.
- `uv run ruff check .`, `ruff format --check` on the touched files and `uv run mypy` are clean.
  `tests/w1_g_api/test_timeline_activity.py` passes (18 tests). Full pytest: 1717 passed,
  18 skipped, 4 failed. The 4 failures are real-model encoder tests that need `torch`, which is
  not installed in this environment. They are unrelated to this change.
- Fix: a `+` in the URL hash was read as a space, so `ev=...+01:00` was lost on reload. It is now
  read literally (`parseCaseHash`).
- Layout: the event column of the heatmap row keeps at least 22rem. A long heatmap error
  message pushed it off screen before.

## Known limits
- Declarations live in the URL only, as in the API (per request). They are not stored on the
  case. Storing them would need a coverage record, which is its own change.
- Interval bounds are to the minute (the `datetime-local` input). The URL accepts seconds.
- The section is visible on every module tab, but only the Timeline tab reads it.
