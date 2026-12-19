# Case workspace UI: Timeline, Communications, Reuse, Writing features and Style change

The case page (`apps/web/app/(workspace)/case/[id]`, `components/cases/`) is now one case
workspace. It has the Overview tab and six module tabs: Evidence, Timeline, Communications,
Reuse, Writing features and Style change. The modules share one scope sidebar and one URL state.
The back ends are Phase 02 (timeline and activity), Phase 05 (communications), Phase 03 (reuse),
Phase 09 (writing features) and Phase 04 (style change). This change is web only: no API,
contract or Python change. The generated types were regenerated after merging main, with no
difference.

## What was built

- **Shared scope** (`lib/caseScope.ts`, `components/cases/workspace.ts`, `ScopeSidebar.tsx`).
  - The scope is exhibits, accounts, calendar days in the display zone, the display time zone
    (IANA) and the time policy (explicit only, or explicit plus assumed).
  - It lives in the URL hash together with each module's own keys, for example
    `#timeline?f=E1&from=2026-03-01&to=2026-03-02&tz=Europe/London&tp=all&g=hour&cell=1.12`.
    The hash holds refs, ids, digests, dates and numbers only, and every key has a pattern.
    Moving between modules keeps the scope.
  - Changing tab, or drilling into another module, adds a history entry. Editing a filter
    replaces the current entry. Back and Forward restore tab, scope and selection.
  - `useLoad` is the one loading hook. It keeps only the answer to the latest request, so a
    late response for an old filter is dropped. It pins the snapshot of the first answer, so a
    changed case gives the stale state (409) with "Read the current exhibits". A vanished
    exhibit or account (422) clears that filter and adds a note.
  - The scope sits in a left sidebar of about 300 px. It scrolls on its own and can be folded
    to a rail.
    - Dates, the time zone and the time policy are at the top.
    - Exhibits are listed one per row: checkbox, tag, file name, format, message count and date
      span (from the parse preview).
    - Accounts are listed one per row, grouped by exhibit: label and message count. The same
      label in two exhibits is two rows. A filter box appears above 8 accounts.
  - Ticks follow the owner's review.
    - Nothing narrowed means every row is ticked, with the header ticked.
    - Unticking the header clears the rows so the examiner can pick some.
    - Some rows picked shows the header as indeterminate (`aria-checked="mixed"`).
    - Ticking every row is the same as no filter.
- **Evidence tab** (owner redesign). The message list is now a labelled table.
  - The heading reads "Messages in time order · N dated · M undated (shown separately) · times
    in <zone>".
  - The column header is sticky: Time, Exhibit · row, Account, Conversation and Notes (reply,
    time assumed, not scored).
  - Day rows are separators, rows are one line, and "Show more" stays.
  - Undated messages have their own heading, a one-line explanation and their own table.
  - The detail pane lines up with the table, and the audited "Open message" is unchanged.
  - Rows are focusable table rows. Arrow keys move, Space selects and Enter opens.
- **Timeline** (`TimelinePanel`, `Histogram`, `Heatmap`, `EventCompare`, `LatencyTable`).
  - Bucket size is hour, day, week or month. The status tiles are counted, explicit, assumed
    (counted or not), outside the range, and undated (no time or unreadable). The undated tile
    opens the undated list.
  - **Histogram.** Bars are buttons. Click one bar, or drag across bars (the brush). By
    keyboard, Arrow moves, Enter selects, Shift+Arrow extends and Escape clears.
    - A zero bar is drawn as a baseline tick.
    - Assumed times that are counted are hatched.
    - "Use as date range" turns the selection into the shared dates.
  - **Records.** One paged table holds the records of the active selection: a bar, a run of
    bars, a heatmap cell, an event window, the undated list or the whole range. Its count
    equals the count clicked. "Open" goes to the Evidence tab with that message selected.
  - **Heatmap.** It is a real table (weekday rows, hour columns), and each cell is a button that
    moves by arrow key. A cell lists exactly its records. The List view shows the same cells
    with elapsed and covered time; covered is "not declared" unless coverage was declared.
  - **Event comparison.** You enter a wall time in the display zone and a UTC offset. In a
    repeated hour the offset must be chosen; a skipped time is refused.
    - It shows the window length, the bounds in the zone and in UTC, counts, explicit and
      assumed, and the count difference.
    - Rates per exhibit appear only where coverage is compared.
    - It states that the event is an annotation, not a cause. A window's count opens its records.
  - **Turn latency.** Per conversation: records, transitions, median, range, skipped by reason,
    withheld conversations and their reason. The rules sit in a fold. Each transition links its
    preceding and opening rows.
- **Communications** (`CommunicationsPanel`, `EgoView`).
  - **Focus.** The focus account is chosen from a select grouped by exhibit (same-label
    accounts stay apart), or comes from a single ticked scope account.
  - **Edge types.** Direct, reply and opt-in co-posting each show their status. An unavailable
    type gives its reason in words.
  - **One-hop view.** It is capped at 50 neighbours and shows the omitted count. Nodes are
    placed in canonical order (exhibit, label, ref), so filters don't reshuffle them.
    - Type is shown by line pattern and direction by arrow, with a legend.
    - The selection is also written out as text (aria-live).
    - Clicking a node or line selects that edge in the table.
  - **Edge table.** It is complete and paged, sortable by evidence type, count or most recent,
    with label search. Its Evidence button is the keyboard path.
  - **Edge drawer.** It shows type, direction, account ("Make focus"), count and unit, records,
    the observed span and the caveats (assumed or unknown times, replied-to record outside the
    scope). Co-posting conversations are listed when present. The paged records are shown with
    their role, and each opens in Evidence.
  - **Exhibits.** A fold lists what each exhibit can show: reply ids, recipients and
    conversation kind.
- **Reuse** (`ReusePanel`), labelled "Algorithmic candidate".
  - The search runs on "Find repeats" (`rr=1` in the URL). While it runs, a progress state
    counts seconds and warns that a large scope can take 10 s or more.
  - Filters: class (exact, normalized, near copy) and templates (include, exclude, only).
  - Coverage tiles: messages, searched, under the token floor, pairs, groups. Partial recall,
    the candidate budget and the list caps are flagged.
  - The pair table has a sticky header. Groups and the method are folded.
  - **Compare.** It shows metadata and a text alignment summary first. "Open both messages"
    fetches the two texts through the audited message view, one view recorded per message.
    The verified span is marked with UTF-16 offsets. The text is kept only for that pair.
  - It states that the earliest observation does not show who wrote first, or that a passage
    was passed on.
- **Writing features** (`WritingFeaturesPanel`), labelled "Descriptive only", with "No
  comparable reference" first and the payload's own statement and not-claimed list.
  - Controls: eligibility (scoring-eligible or all messages) and a declared language (none or
    English).
  - Rows come in registry order: value, units, numerator / denominator with its unit, applies-to
    count, a few-messages flag and the halves (first → second with the interval, or why there
    is none). Unavailable rows stay listed with their reason.
  - "Records" opens the contributing records (applies, does not apply, all). Each opens in
    Evidence.
- **Style change** (`StyleChangePanel`), labelled "Experimental · exploratory", with a note that
  it cannot support a finding.
  - The form takes one account, scan from, reference end and scan to, in the display zone. It
    is validated (start < reference end < end) and pinned in the URL.
  - The outcome comes first: "No result: the scan abstained", with each abstention in words.
    Then the used and excluded counts.
  - **Windows.** A strip in message order (not time). Reference windows are shaded, unusable
    ones hatched, and the candidate region is dashed and labelled uncalibrated. A window opens
    its dates, counts, descriptive deviations and first and last source rows, which open in
    Evidence.
  - The rows either side of the peak, confounds, boundary statistics (descriptive,
    uncalibrated) and the pinned method and snapshot are in folds.
- **Honesty fields shown.**
  - Time policy tag on every counted view.
  - Range source (data extent means export coverage unknown).
  - Coverage not declared.
  - Unreadable source rows.
  - Unavailable edge types and their reasons.
  - Partial sources.
  - Stale snapshot.
  - Empty, error (with request ID) and expired states.

## Decisions

1. **The URL hash, not a query string, holds the state.** This keeps the Phase 01 pattern, and
   nothing reaches the server or its logs. Each module's keys stay in the URL when you switch
   tabs, so returning to a module restores it. A selection made inside the old scope (message,
   edge, window, bucket, cell, pair, feature) is dropped when the exhibits, accounts or times
   change.
2. **Message text appears only through the audited message-view route.** In practice that is
   the Evidence tab's "Open message" and Reuse's "Open both messages". Every other drilldown
   shows metadata and links to the Evidence tab with the message selected and its text not
   fetched.
3. **Scope dates are calendar days in the display zone.** Day bounds are converted with the
   browser's IANA data. The default is UTC, so Evidence behaves as before. Event times need an
   explicit offset.
4. **Accounts come from the communications accounts route.** That route gives exhibit-scoped
   refs and counts. The Evidence tab's old chooser sampled the first 1,000 events.
5. **The module pages are wider.** Module tabs use up to 1640 px, so the sidebar and module fit
   side by side. The Overview keeps its width. This is a visual change for the owner to confirm.
6. **The edge drawer opens below the one-hop view, above the table.** The table is the keyboard
   path and stays in place.
7. **The PR targets main**, because `wave1` is already merged into main. Main also brought the
   Reuse (#22) and Writing features (#21) back ends.

## Tests and checks

- Playwright: the full suite passed (157 tests) on a production build against the live API.
  - New specs on the synthetic Harbour Dispatch and Harbour stream fixtures:
    - `case-workspace.spec.ts`: scope across all modules, URL, Back and Forward, reload, tab
      keyboard, collapse, tick semantics.
    - `case-timeline.spec.ts` (3 tests):
      - bar, keyboard brush, date range, heatmap cell, list view, undated list, audited
        Evidence and Back;
      - event windows, DST offset choice, latency transitions;
      - a late response ignored, stale, error, empty.
    - `case-communications.spec.ts` (2 tests): focus, unavailable reasons, table and view in
      sync, keyboard drawer, Evidence and Back, focus switch and Back, co-posting, search,
      stale, error.
    - `case-reuse.spec.ts`: progress, the exact pair, audited side by side with marks (two
      views in the history), filters, empty, error.
    - `case-writing-features.spec.ts`: registry order, unavailable rows, records count equal to
      applies-to, Evidence and Back, language gate, error, empty.
    - `case-style-change.spec.ts`: empty, validation, abstention first, keyboard window,
      Evidence and Back, stale, error.
  - `case-evidence.spec.ts` was updated for the table rows (`aria-selected`) and the sidebar
    checkboxes.
- `npm run lint`: 0 errors; 106 warnings, up from 68, all complexity and function-length
  warnings in the new panels. `npx tsc --noEmit` is clean.
- `uv run ruff check .` passed. `uv run mypy` reported no issues. pytest was not run, because
  no Python changed.
- Screenshots (1440x900, plus some full pages) were reviewed in the session gallery:
  - each module loaded, drilldown, empty and error;
  - stale states;
  - the Evidence tab on the 6-exhibit demo case before and after.

## Known limits

- **Coverage declarations.** There is no input for them, so heatmap covered hours and event
  rates always read "not declared" in the UI. The API accepts them.
- **Reuse.**
  - The search re-runs whenever its tab mounts or its filters change. A large scope takes
    about 11 s each time, with the progress state only, and there is no background job.
  - "Find matches for this message" (the anchor) is not offered.
- **Communications drawer from the URL.** It opens only when the edge is in the drawn graph or
  was picked from the table. A table-only edge restored from the URL after a reload needs one
  click.
- **Repeated hours in date bounds.** A date bound that falls in a skipped or repeated local
  hour uses the earlier instant, so day bounds are exact except in zones whose midnight is
  skipped.
- **Scope sidebar.** The folded state is not remembered across reloads. More than 1,000
  accounts are capped, with a note.
- **Charts.** They are hand-drawn SVG and HTML (no chart library). The histogram is readable up
  to the API's 400-bucket cap.
