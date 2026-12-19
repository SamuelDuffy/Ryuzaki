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

## Owner decisions applied (second round)

The owner adopted all three proposals and asked for two behaviour fixes. They are in this PR.

1. **Marker for accounts keyed by display name only** (`display_name_only`, see
   native-account-keys.md), as previewed.
   - Scope sidebar: a muted "name only" after the account. The reason is on hover and in
     screen-reader text.
   - Contacts: one muted line, "Display name only: same-name accounts cannot be told apart".
   - No colour and no chip.
   - The basis comes from `CommunicationAccountsPage.identity_basis`. A response without it marks
     nothing.
   - Files: `useScopeAccounts.ts`, `workspace.ts` (`ScopeAccount.nameOnly`),
     `ScopeSidebar.tsx`, `ContactsSection.tsx`, `modules.module.css`.
   - Preview screenshots: `proposal-1-*`.
2. **Evidence notes are plain muted text separated by dots, with no grey chips.**
   - A screen reader still hears each note apart: the dot is `aria-hidden`, and a semicolon in
     screen-reader-only text separates the notes.
   - The review record follows on its own line.
   - Files: `EvidencePanel.tsx` (Notes column) and `evidence.module.css`.
   - Preview screenshots: `proposal-2-*`.
3. **The Export panel opens in the page flow** under its buttons and pushes the list down.
   - `ExportSelected.tsx` puts the buttons in a row and the panel below it (`.exportArea`).
   - Preview screenshots: `proposal-3-*`.
4. **"Export selected" exports the ticked rows.**
   - **API.** A new `selection` export item (`ExportSelectionIn` in `transport.py`) takes the
     review toolbar's selection: listed `ArtifactRef`s, or a Shift-range.
     - The range is resolved on the server in the pinned snapshot's table order, with the
       exhibit builder's resolver.
     - The range types moved from `transport_review.py` to `transport.py`, which re-exports them
       under the same names. Their schemas are unchanged.
     - Each artifact is exported as metadata only (`ExportArtifact`): ref, kind and status. A
       message also carries its event without display labels and the trail entries of any
       viewing of its text. There is never text or a label.
     - A stale range is `snapshot_changed`. Another case's ref is `ref_other_case`. More than
       200 artifacts is `422 selection_too_large`.
     - The export is still recorded (`case_exported`) before the response.
     - A blinded review session refuses the `selection` kind, like every kind it does not
       compute from the session view.
   - **UI.** The choice reads "Ticked rows (N), metadata only".
   - **With nothing ticked, I chose to export the item open in the detail pane.** This is the
     existing documented behaviour, and the exhibit builder does the same. The choice reads
     "The open message, E1 row 1" or "The open item, E7 image".
   - With nothing ticked and nothing open, the choice is disabled with the reason "Nothing
     ticked: tick rows in the table, or open an item, to export it." Coverage stays available.
   - Tests:
     - `tests/w1_g_api/test_export_selection.py` (3 tests): listed rows, a Shift-range,
       stale/other-case/bad requests, no text, the trail entry.
     - The walkthrough spec exports 3 ticked rows and a 6-row Shift-range, and checks the
       disabled state.
5. **One time rule for location points in every view.** The Evidence table, the detail pane,
   the Timeline and the Map now agree:
   - an ISO time with `Z` or an offset is explicit UTC;
   - a zoneless time is read as UTC, labelled assumed, and counted only under the explicit +
     assumed policy;
   - an absent or unreadable time is undated.
   - **Core.** `artifact_times.location_time` places a location CSV point. It uses the same
     reading (`location_records.iso_wall_time`) as the Map.
     - `ARTIFACT_TIME_REVISION` went from 2 to 3. Before, these points were native only in the
       table and the Timeline.
   - **Map.**
     - Each point carries `timestamp`, the same placement as its artifact row
       (`LocationPoint.timestamp`, payload `locations-v2`, `LOCATIONS_REVISION` 2), and the dates
       admit it by that time.
     - An image point now takes its EXIF capture time, as in every other view, not its GPS
       stamp. E12 has no capture time, so it is undated everywhere.
   - **UI.**
     - The Map shows "12 Mar, 21:47:10 (assumed)".
     - The table notes say "time with offset" or "no offset: read as UTC (assumed)".
     - The detail pane explains both.
     - The Timeline basis reads "explicit (time with its offset: …)" or "assumed: time without
       an offset, read as UTC: …".
   - Tests:
     - `test_locations.py`: the dates test uses the rule, and the new
       `test_one_time_rule_across_table_map_and_timeline` compares the table, the Map and the
       Timeline counts under both policies.
     - `case-locations.spec.ts` follows the rule.
     - The walkthrough checks LP-01, LP-04 and LP-07 in the table, the detail pane and the Map.
   - **Consequences.**
     - Saved Map results recompute to new ids.
     - Timeline results that include location exhibits change, because of the artifact time
       revision.
     - No message, account or snapshot ref changes.

`apps/api/openapi.json` and `apps/web/lib/api/schema.d.ts` were regenerated.

## Remaining issues

- **Non-message exhibits have no file name in the manifest** (`ManifestExhibit`). The sidebar
  now reads names from the artifact table's sources instead. The review-session plan still
  lists "E19 Video" … "E26 Video" with no file name. A `filename` field on the manifest
  (a contract change) would serve every list.
- **Video transcodes are not in Sources and derivatives.** The `transcode_of` declarations made
  at intake (E20 and E21 from E19, E26 from E23) do not appear as "derived from" links, so the
  Overview reports 26 distinct sources.
- **The Sources and derivatives graph lists every exhibit** as a box, even with no relation: 26
  boxes above a 26-row table. A candidate for owner review.
- **The Map table's time column** is still the tallest cell at 1280 px, because the time as
  written breaks over several lines.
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
