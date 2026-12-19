# Integration review: the case workspace on the Harbour Dispatch demo

An examiner-style review of the case workspace (Overview, Evidence, Timeline, Communications,
Reuse, Writing features, Style change). It ran in a production build against the live API, on the
six-exhibit demo case (`tests/fixtures/synthetic_only/harbour_demo`, docs/demo/harbour-dispatch.md)
and the small Harbour Dispatch fixture. The branch starts from `case-workspace-ui` (PR #25, not yet
merged) with `main` merged in. The change is web, test and docs only: no API, contract or schema
change.

## What was exercised

- **Import.** All six exhibits went in through "+ Add exhibit". E5 (CSV) went through the
  field-mapping screen: choose, preview, use.
- **Scope.** Display zone, dates, time policy and exhibit ticks were kept across every module,
  through Back, Forward and reload.
- **Drilldowns to the audited message view.**
  - Timeline: a bar, then its records, then Evidence, then "Open message".
  - Communications: edge table, edge drawer, a record in Evidence, Back, Close.
  - Reuse: the planted passage P1 (E1 row 119 and E3 row 4), compared side by side.
  - Writing features: a feature's records, one opened in Evidence.
  - Style change: E6 `dispatch-lead` in New York time, window 15, its first source row.
- **Export selected.** Coverage and one message were exported. The downloaded file holds no
  message text.
- **States.** Empty case, stale snapshot (409) and API error with retry.
- **Keyboard only.** Tabs, scope ticks, message rows, edge table, pair Compare.
- **Layout.** Every module at 1280, 1440 and 1920 px.

## Defects found and fixed

1. **Control type sizes were wrong in every module.** The workspace shell's
   `.root button { font: inherit }` (specificity 0,1,1) beat the one-class button rules in the case
   CSS modules. Toggles, links and actions took the size of their container instead: 16 px in
   module heads, 12.5 px in the sidebar. The authored sizes are now restated at a higher
   specificity (`modules.module.css`, `evidence.module.css`): toggles 13 px semibold, links
   13.5 px, actions 14 px. **This is a visible change.** Module toggles and "Export selected" are
   smaller, and now match the sidebar. The owner should confirm it in the gallery.
2. **A message picked in another module could be off the list.** Records opened from the
   Timeline, Communications, Writing features or Style change past Evidence's first 50 rows were
   selected but not listed or shown. Evidence now reads on page by page until the row is listed,
   then scrolls it into view.
3. **The edge drawer opened out of sight.** Clicking "Evidence" in the edge table (below the fold)
   opened the drawer above the table, off screen. It now scrolls into view. Its Close button
   returns focus to the edge's Evidence button; before, focus fell to the page.
4. **The reuse pair opened out of sight, with the same focus loss on Close.** Fixed the same way.
5. **Selects had accessible names that included their options.** A `<label>` wrapping a
   `<select>` gave names like "Display time zoneUTCAfrica/…". Each select now has an explicit
   name: display time zone, focus account, sort, UTC offset, style-change account, language.
6. **Writing-feature record columns were mislabelled.** The numerator column was headed with the
   value's unit (for example "fraction of cased letters" over a count of uppercase letters). The
   headers now read "Numerator" and "Denominator (<unit>)".
7. **Counts disagreed.** Exhibit counts in the sidebar and Overview came from the parse preview,
   which leaves out media placeholders: E5 showed 35, E6 203. The sums of their account rows and
   every module showed 36 and 204. Both now show the records count the modules use (from the
   accounts route), and fall back to the preview while it loads.
8. **Exhibit tags in the sidebar were misaligned.** Proportional digits made "E1" narrower than
   "E2", so file names did not line up. The tags now use tabular figures and do not shrink.
9. **Sideways scrolling at 1280 px hid columns.**
   - Evidence: the Notes column was hidden. The table and detail pane are narrower between 1101
     and 1360 px.
   - Communications edge table: the Evidence button was hidden. The first-to-last range now
     wraps between its two dates.
   - Writing features: "Records" was cut off. Numerator / denominator wraps before its unit.
   - Reuse pair table: Compare was hidden even at 1440 px.
     - The account and the row reference each stay whole.
     - An email address may break only before its "@".
     - The class cell wraps below 1400 px.
     - First observed wraps.
10. **"Clear dates" was centred** under the time-policy toggle. It is now left-aligned like the
    other sidebar links.
11. **The empty case had a blank Accounts list** under a ticked header. It now reads "No accounts
    yet."
12. **The field-mapping screen sat on the page background.** It now opens on its own card above
    the module, like the other panels.
13. **Tab `aria-controls` pointed to panels not in the DOM.** Only the selected tab names its
    panel now.
14. **The demo API walkthrough had no reuse check.** `test_reuse_finds_the_planted_passages`
    searches each passage's accounts. It checks that:
    - every planted place of P1, P2 and P3 is in a verified pair;
    - nothing else is matched as that passage;
    - the places form one connected group across their exhibits;
    - verbatim copies pair as exact, and edited copies pair with the original as near copy.

    It reads texts back through the audited message view, which the payload no-text guard
    exempts.

Also updated: docs/demo/harbour-dispatch.md now covers the Reuse step (P1 refs, pair-cap note)
and names the web walkthrough spec.

## Open (not fixed here)

- **The Export popover covers the list.** It opens over the end of the list heading and the top
  of the detail pane. That is its existing design, so it was left for the owner.
- **The page width changes between Overview and the modules.** Overview is narrow (about
  1000 px) and the modules are wide (1640 px), so the header moves when you switch. This is
  decision 5 in case-workspace-ui.md, still waiting on the owner.
- **Communications ignores the time policy.** The header reads "all records, undated included",
  and the policy toggle in the sidebar has no effect there. This is API behaviour, stated on
  screen.
- **Style change labels only one field with its zone.** "Scan from (zone)" names the zone, but
  "Reference ends" and "Scan to" do not, although all three are in the display zone.
- **Reuse lists are capped at 500 pairs.** On the whole demo case the list shows 500 of 2,737
  pairs, because the generator's stock phrases repeat. The cap is flagged on screen. Narrowing
  the scope or filtering by class gets under it.
- **The live workflow spec is slow under load.** `workflow.spec.ts` took more than 30 s once in a
  full parallel run, then passed on re-run and in every later full run. It was not changed.
- **The known limits in case-workspace-ui.md still apply.** They are coverage declarations,
  reuse re-running on mount, the drawer restored from the URL, and the sidebar fold not being
  remembered.

## Tests

- New: `apps/web/e2e/case-integration.spec.ts`, 3 serial tests against the real API.
  - Import through the UI, including the mapped CSV.
  - The full walkthrough: scope, all drilldowns, export without text, keyboard.
  - States and layout: 409, error, collapsed sidebar, empty case, and no sideways scroll at 1280
    and 1920 px.
  - With `CASE_GALLERY=<dir>` it also writes the numbered 1440x900 gallery and `manifest.json`.
- Playwright: the full suite passed (160 tests) on a production build against the live API.
- pytest `-m "not slow"`: 1711 passed, 1 skipped.
- ruff check and ruff format: clean. mypy: no issues in 402 files.
- `npm run lint`: 0 errors (107 warnings, all complexity and length warnings). `tsc --noEmit`:
  clean.
