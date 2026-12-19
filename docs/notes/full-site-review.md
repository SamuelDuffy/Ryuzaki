# Full-site review: every page and flow with Playwright

One reviewer went through the whole website with Playwright, against a production build and the
real API (`scripts/e2e_live_api.py`). The branch is `full-site-review`, cut from `wave3` (PR #67)
with `main` merged.

The case under review was one large synthetic case of 26 exhibits:
- the Harbour Dispatch demo with its mixed exhibits, E1-E10 (`seed_demo_case.py --mixed`);
- locations, E11-E12;
- plane measurement, E13;
- cell sectors, E14-E15;
- clocks, E16-E18;
- video timing, E19-E26.

The fixtures after E10 were relabelled, and the video `transcode_of` declarations were remapped
to match. The review also used an empty case and a deleted case id.

The change is web, test and docs only. No API, contract or schema changed.

## What was covered

- **Pages.** Every page was checked at 1280, 1440 and 1920 px: Compare (`/`), Cases,
  Cross-compare, Research (workbench, compare, errors, Method failures, Precedents, run
  dashboard), About and the detailed case workspace. The checks were: a heading, one
  navigation, no sideways scroll and the console.
- **The case page, tab by tab:**
  - Overview: hypotheses, objections, acquisitions, fragility, sources and derivatives.
  - Evidence: Table, Gallery and Map, and the detail pane for a message, image, record,
    location, video and unsupported file.
  - Timeline: mixed lanes, heatmap, event comparison, latency and Clocks.
  - Communications, Reuse, Writing features and Style change.
- **Flows:**
  - intake queue (a duplicate upload);
  - header search with Syntax and Saved;
  - review states and bookmarks;
  - redaction;
  - exhibit builder, including the offline package;
  - export;
  - a two-stage blinded review session;
  - tab keyboard use.
- **States.** Empty case, module API error, API unreachable and a deleted case. The console
  was watched throughout: apart from Next's CSS preload notices, the only errors came from
  failures the review caused on purpose.

## Fixed

1. **The Evidence table scrolled sideways at 1280 px again.**
   - Cause: RP11's Type column made the mixed table 588 px wide in a 522 px box, which hid
     Notes · review. With a search active, the Hits column was hidden too.
   - Fix: between 1101 and 1500 px, cells have 6 px side padding and the headers wrap. Between
     1101 and 1360 px, Account is capped at 6rem and Conversation at 4.5rem.
   - File: `components/cases/modules.module.css`.
2. **The Map view's point table was crushed at 1280 px.**
   - Cause: `overflow-wrap: anywhere` on every cell let the table squeeze columns to one
     character. Tags broke as "E1 / 1" and items as "reco / rd 0", while the coordinates
     stayed on one wide line.
   - Fix: words now break only when they cannot fit. The tag and item stay whole, the
     coordinates wrap at the comma, and only the long time as written may break inside.
   - Files: `components/cases/locations.module.css` and `LocationView.tsx`.
3. **Heatmap digits spilled out of their cells.** The shell's `button { font: inherit }` gave
   the 20 px cell buttons 16 px digits. The authored 10.5 px is restated at a higher
   specificity (`modules.module.css`, `.cell.cell`).
4. **The event comparison form overflowed its card** at 1101-1500 px, next to the heatmap. Its
   fields now shrink to the column (`modules.module.css`, `.colsHeat .form`).
5. **Scope sidebar: a non-message exhibit was named only by its reader.** Eight videos all read
   "MP4 video", and E7 read "PNG image".
   - These rows are now named by their file, like message exhibits. The reader and the facts
     follow, for example "E7-gate-camera.png / PNG image · 320 × 240 px".
   - The names come from the artifact table's `sources`. The reader name is shown while they
     load.
   - File: `components/cases/ScopeSidebar.tsx`. `e2e/case-artifacts.spec.ts` was updated.
6. **Exhibit tags of different lengths misaligned the sidebar** ("E10" and later pushed their
   file names right). The tags now share one width (`modules.module.css`, `.rowLabel .noShrink`).
7. **The Overview counted message files as "Files".** It showed 7, while the Evidence tab and
   the sidebar said 26 exhibits.
   - The first tile now reads "Exhibits", taken from the manifest.
   - The file list is headed "Message files", with a line: "19 more exhibits … are listed in
     the Evidence tab", which links to that tab.
   - The case list card reads "7 message files".
   - Files: `CaseView.tsx`, `CasesGrid.tsx`, `caseView.module.css`.
8. **Two different maps were both called "Map".** The Overview panel only maps comparisons, and
   on a case with location exhibits it read "Nothing to map yet". It is now "Comparison map"
   (`CaseView.tsx`, `e2e/case-map.spec.ts`).
9. **Style change named the zone on one field only.** "Reference ends" and "Scan to" now name it
   too (`StyleChangePanel.tsx`). This was a leftover from the integration review.
10. **Writing features showed "– → – feature unavailable"** for unavailable features. These rows
    now give the reason alone (`WritingFeaturesPanel.tsx`, `Halves`).
11. **The Timeline record table wrote types in lower case** ("message", "record"), while the
    Evidence table capitalises them. Both now read "Message" and "Record"
    (`TimelineMixed.tsx`).
12. **A case that could not be opened was a dead end.**
    - The message now has `role="alert"`.
    - "Try again" reloads the case. It is not offered for a deleted case.
    - "Back to cases" returns to the case list.
    - Files: `CaseView.tsx` and `caseView.module.css`.
13. **The run dashboard had no page heading** when no run was chosen or the run failed to load.
    Both states now have the "Run dashboard" h1 (`research/run/RunDashboard.tsx`).
14. **Method failures labels were inconsistent.**
    - Two filter labels were lower case ("message length", "topic control") beside "Search
      text" and "Method". They are now sentence case.
    - Record ids wrapped as "syn-f- / 001". They now stay on one line.
    - Files: `research/failures/MethodFailures.tsx` and `failures.module.css`.

15. **A bookmark made from the review toolbar lost its search breadcrumb in the detail pane.**
    - The toolbar sends the search run with the bookmark, and the API stores the breadcrumb.
    - The detail pane copied only the new item state, so "Found by search, result N" stayed
      missing until the item was reopened.
    - It now reads the item again when its bookmark changes (`ReviewDetail.tsx`).
    - This failed `harbour-review-demo.spec.ts` (steps 6-8) on `wave3` before this branch.
16. **Two specs picked "E8 record 3" by list position.**
    - `rows[3]` stopped being record 3 when RP11 sorted dated records by time.
    - `case-review.spec.ts` and `case-exhibit-builder.spec.ts` failed on `wave3` because of
      this.
    - `wave3` fixed it in the same way while this review ran (`fdd1961`), and this branch keeps
      that version.

`origin/wave3` was merged mid-review twice: for its `expectKeys()` crash guard, and for the spec fix in item 16. The new sidebar names
fetch fails quietly into the reader names, so a bad response cannot crash the page.

## Proposed visual changes (not applied)

Each proposal is previewed by injecting the change into this branch's own build. None of these
changes is in the diff. The screenshots are in `$REVIEW_GALLERY` and listed in its
`manifest.json`.

1. **A marker for accounts keyed by display name only** (`display_name_only`, see
   native-account-keys.md).
   - Scope sidebar: a muted "name only" after the account and before its count, with the
     reason on hover.
   - Contacts table: one muted line under the contact, "Display name only: same-name accounts
     cannot be told apart".
   - There is no colour and no chip. The basis is already in
     `CommunicationAccountsPage.identity_basis`.
   - Screenshots: `proposal-1-name-only-sidebar-before.png` / `-after.png` and
     `proposal-1-name-only-contacts-before.png` / `-after.png`.
2. **Evidence notes as text, not chips.** A record row stacks two or three grey chips ("id 10",
   "device time read as UTC (assumed)"). As muted text separated by dots, the rows are shorter
   and there is no chip cloud. Screenshots: `proposal-2-notes-text-before.png` / `-after.png`.
3. **Export panel in the page flow.** The panel floats over the list heading and the detail
   pane, a leftover from the integration review. Opening it inline under its button pushes the
   list down instead. Screenshots: `proposal-3-export-inline-before.png` / `-after.png`.

## Remaining issues

- **Non-message exhibits have no file name in the manifest** (`ManifestExhibit`). The sidebar
  now reads names from the artifact table's sources instead. The review-session plan still
  lists "E19 Video" … "E26 Video" with no file name. A `filename` field on the manifest
  (a contract change) would serve every list.
- **"Export selected" ignores ticked rows.** It offers coverage and the one message open in the
  detail pane, not the rows ticked in the review toolbar, and its name suggests otherwise. It
  needs a product decision: rename it, or export the ticked rows.
- **A location record disagrees between views.**
  - The detail pane says "device time as written, not placed on the UTC clock".
  - The Evidence table lists the record as undated.
  - The Map view computes UTC from the stated offset ("13 Mar, 01:36:05 UTC").
  - All three read the same file. This is API behaviour: the location reader computes UTC,
    the artifact table does not.
- **Video transcodes are not in Sources and derivatives.** The `transcode_of` declarations made
  at intake (E20 and E21 from E19, E26 from E23) do not appear as "derived from" links, so the
  Overview reports 26 distinct sources.
- **The Sources and derivatives graph lists every exhibit** as a box, even with no relation: 26
  boxes above a 26-row table. A candidate for owner review, together with proposal 2's
  density goals.
- **The Map table's time column** is still the tallest cell at 1280 px, because the time as
  written breaks over several lines.
- **The Evidence table at 1280 px** now fits, but Notes wrap to two or three lines. Proposal 2
  or a narrower detail pane would help.
- **Known items carried over:** Communications ignores the time policy. The Overview and the
  modules have different page widths (decision 5 in case-workspace-ui.md). The perf follow-ups
  in the integration notes still apply.

## Tests and checks

- New: `apps/web/e2e/full-site-review.spec.ts`, 5 serial tests in the live project. They seed
  the 26-exhibit case through the API, then run the cross-module walkthrough:
  - pages at three widths;
  - tabs at three widths, with a regression check for each layout fix;
  - the flows;
  - the states;
  - the blinded review session.

  With `REVIEW_GALLERY=<dir>`, the spec writes `walk-*.png` and merges `manifest.json`.
- Updated specs: `case-artifacts.spec.ts` (the exhibit named by file) and `case-map.spec.ts`
  ("Comparison map").
- Results:
  - **Playwright full suite (229 tests).** Of the 150 mocked tests, 149 or all 150 passed per
    run, and all 79 live tests passed once the flakes below were rerun.
  - **Flake: `case-reuse-anchor.spec.ts`.** In full parallel runs it intermittently sees one
    more reuse search after Back. It fails the same way on unmodified `wave3`: three full
    mocked runs there each had one failure. On its own it passes, 18 of 18 under load.
  - **Flake: `case-redaction.spec.ts` (image region).** It failed once in a parallel live run and
    passed on rerun.
  - pytest `-m "not slow"`: 2297 passed, 2 skipped.
  - ruff check and ruff format: clean.
  - mypy: no issues in 558 files.
  - `npm run lint`: 0 errors (171 warnings, all complexity and length). `tsc --noEmit`: clean.
