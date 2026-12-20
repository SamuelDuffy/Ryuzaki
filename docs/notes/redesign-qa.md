# Redesign: QA and coherence pass

Branch `redesign-qa`, into `redesign`. Owns no lane; fixes across lanes found by repeated full
Playwright runs and a walkthrough of the whole product.

## Intermittent failures: root causes and fixes

| Spec | Cause | Fix |
| --- | --- | --- |
| lab-requests (New request form) | Real race: the form reads the first case's manifest on open; when the case chosen next answered first, the first case's late answer replaced its exhibit list (another case's exhibits could have been registered on the request). | `RequestsPage`: a late manifest answer for a case no longer chosen is dropped. |
| case-integration "walkthrough" (row detached for 5 min) | Real race: after a filter edit the previous rows stay on screen while the new read runs; "Show more" on them sent the OLD query's cursor under the NEW query, and its answer was appended to the new rows (or lost when the new first page arrived). | `useEvidencePages`: rows carry the key of the query they answer; `more()` refuses a cursor from an earlier query and drops a page whose query changed meanwhile; Show more is disabled while the read runs (`refreshing`). |
| case-integration "states and layout" at 1280 (heatmap 591 > 502) | Real layout bug, timing-dependent in the test: Weekday × hour and Event comparison went two-up at any container above 980 px, too narrow for the 24-hour grid with the scope and inspector open. | `timeline.module.css`: two-up only when each column can hold the grid (`auto-fit, minmax(640px)`). |
| case-file-checks at 1440, redesign-evidence keyboard, harbour-review-demo "Shift-select" | Not reproduced in 3 full runs plus isolated runs on this branch; the selection loss seen once ("Nothing selected") came after a Back while the list re-read, the same refresh window the paging fix closes. | Covered by the paging fix; see Known gaps. |

## Cohesion fixes

- **Timeline inspector folded into the shared ItemInspector.** The Timeline renders
  `SelectionInspector own extra={…}`: the same identity, audited open, thread, review, file
  checks, examination tools and sections as Evidence, with an "In the timeline" section first
  (record, time in the display zone and UTC, how it is known, placement and its bucket, notes,
  Show its bucket, Count assumed times, List undated, Clear filters, Open in Evidence). The shell's
  fallback copy unmounts while a module's own inspector is shown (`useInspectorState().covered`),
  so the row is read once and the inspector's shortcuts are registered once.
- **Shortcut overlay** lists a key once per group (two mounted copies of a component no longer
  duplicate rows).
- **Heading levels**: one h1 per case page (the case name). Compare's and Cross-compare's view
  headers are h2 inside a case (`ViewHeader level`), h1 on the stand-alone `/compare`.
- **Bench evidence checks** (named gap of the analysis-text lane): Compare's checks use a
  design-system look (`evidenceChecks.module.css`): outlined sunken box, SVG warning/info icons in
  place of the CSS diamond and ring glyphs, 13 px type, a token warning box, a normal-size review
  checkbox. `/workspace` keeps the older look (`look="workspace"`).
- **Media tools' and inspector sections' inner tables** (named gap of the analysis-media lane):
  `modules.module.css .table`, `artifacts.module.css .cells` and `sectors.module.css .table` take
  the design-system table type (13 px cells, 12 px semibold headers in text-2, token rules and
  selection). This covers VideoTiming, MeasureTool and its tables, SectorCheck, SQLite, parser
  comparison, Seen in other cases, record cells and the hosted Findings panels in one place.

- **Export selected** (named gap of findings-2, used by Hypotheses): the toggle is a
  design-system button and the box takes token type, rules and the popover shadow (Evidence's
  controlled use gets the same box).

## Keyboard shortcuts (every registration, after the pass)

| Where | Keys |
| --- | --- |
| Everywhere | `?` help; `g h` Cases, `g p` Processing, `g s` Settings |
| Case | `g o/e/t/c/a/f/r` sections; `/` case search; `[` section nav; `]` inspector |
| Inspector (any section) | `w` widen or narrow; `o` open the audited view; Esc close |
| Evidence | `v a/c/m/f/l` views; `r u x` review states; `b` bookmark; `t` tag; `n` note; `j`/`k` next/previous unreviewed; rows: arrows, Home/End, PgUp/PgDn, Space, Shift+arrows, Enter, Esc |
| Timeline | `c` chart; `u` undated list; `r` brush as the date range |
| Writing characteristics | `e` eligible/all; `v` reuse sensitivity |
| Content reuse | `r` find repeats |
| Multimedia examination | `1`–`4` tools |
| Findings, Leads | `n` new finding / new job |
| Hypotheses | `n` new question; `e` edit the open question |
| Objections | `r` review again; `a` / `e` / `d` accept, edit, dismiss the open objection |
| Acquisition planning | `e` declare or edit inputs |
| Cases | `/` find; `n` new case |
| Processing > Requests | `/` filter; `n` new request |
| Processing, Settings | `[` navigation |

No two registrations of the same key are mounted together (checked per screen); the prefix keys
`g` and `v` have no single-key binding where their sequences are live. The same letter means
different actions on different screens (`r`, `u`, `n`); the overlay always shows the current
screen's meaning.

## New specs

- `e2e/redesign-acceptance.spec.ts`: the case-first acceptance walkthrough on the sample case
  (Cases > Open sample case > header search by keyboard > hit in the inspector > In Timeline >
  reload > Back to the same result > `b` bookmark > Compare selected draft > Back keeps the
  ticks > finding from the bookmark > report preview > citation back to the exact record > Back),
  then absent models (Compare gated, Analysis index says unavailable, Writing still runs), an
  expired case link and the legacy bench link to it, a message from an earlier exhibit version,
  an unsupported exhibit (hash and "No reader supports this file"), and 10 screens at 1280, 1440
  and 1920 px with no sideways scroll.
- `e2e/redesign-gallery.spec.ts` (skipped unless `REDESIGN_FINAL=<dir>`): the final gallery.
- `docs/redesign/coverage.md`: every inventory item, its new home, the spec that exercises it.

## Runs

Full suite (`npx playwright test`, 293 tests) on this branch: run 1 (base) 2 failed; runs 2 to 4
found the paging race, a spec wording change and an acceptance-spec wait; run 5 and run 6 after
the fixes: see the PR. The acceptance and gallery specs were also run alone against hand-started
servers.

## Known gaps

- Timeline placement ("counted", "assumed, not counted"…) is located through the combined
  timeline, so a messages-only case shows time and basis but no Placement row.
- The scope sidebar (`ScopeSidebar`) and the facet menus keep their pre-redesign internals
  (larger checkbox rows, exhibit tags); only the Hide control moved onto the design system.
- Many-hypothesis matrices narrow the statement column (findings-2 gap, unchanged).
- The bench's Run panel shows the "no comparison model" sentence only once both samples are
  chosen; before that the Run facts say "None installed" with the Settings link.
- `/workspace` and `/report/<job>` internals are pre-redesign.
- The same letter keys mean different actions per screen (by design, listed in the overlay).
