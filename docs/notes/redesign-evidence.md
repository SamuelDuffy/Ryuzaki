# Redesign: Evidence lane

Branch `redesign-evidence`, into `redesign`.

## What moved where

- **Case > Evidence** is one migrated view, `apps/web/components/case/evidence/EvidenceView.tsx`
  (the hosted `EvidencePanel` is deleted, and its wrapper is removed from `case/hosted.tsx`). It has five views of
  the same scoped evidence, chosen by the view key `vw`:
  - absent: **All artifacts**;
  - `conv`: **Conversations** (new);
  - `gallery`: **Media**;
  - `files`: **Files** (new);
  - `map`: **Locations**.

  The section nav lists Conversations, Media, Files and Locations from the registry. All
  artifacts is the section's landing page.
- **Shared type scope untouched.** Files reads documents, video, audio and unparsed files, and
  Conversations reads messages. Each view narrows the kinds in its own query only (the
  intersection with `k`). When the type filter leaves a view nothing, the view says so and offers
  "Show every type".
- **Conversations**: every message of the scope is read page by page, as metadata only, up to
  5,000 rows (if the scope is larger, a notice says so). The messages are then grouped by exhibit
  and native conversation id, as the source states them: nothing is merged across exhibits or
  matched by name or time.
  - The conversation table can be sorted, and lists the message count, the account count, and the
    first and last time (with zone).
  - Choosing a conversation lists its messages with the same review, export and compare actions.
  - The open conversation is `cv=<exhibit>.<revision>.<lowest row>`, a ref and never the native id.
- **Facets above the list** (`FacetBar.tsx`) replace the four sidebar sections, which are removed
  from `ModuleHost`. There is one menu each for Review (states, bookmarked, tags), Mentions, File
  checks (filters, hash sets, import) and Fields (field coverage), plus Search (match sources)
  while a search is open.
  - Each button names the choice in force; "Clear filters" resets them.
  - The facet components keep their test ids and labels.
- **Selection row** (`ReviewToolbar.tsx`), beside the count:
  - Reviewed / Follow-up / Not relevant;
  - Tag…;
  - Bookmark;
  - Export selected;
  - Build exhibit;
  - Compare selected (when exactly two rows are ticked);
  - the Timeline and Connections pivots;
  - Clear.

  Previous and Next unreviewed sit at its end.
- **Compare selected** (case-first-ui.md) needs two messages from two different accounts. It
  builds its link with the Compare draft contract (`lib/modules/compareDraft.ts`,
  `compareDraftHref`): `/case/<id>/compare?src=evidence&qm=<message ref>&qa=<account ref>&km=…&ka=…`.
  Only refs travel; the first ticked row is the questioned slot and the second the known one.
  Compare fills both slots and asks the examiner to confirm the roles. An ineligible pair (not
  two messages, no account, or `draftProblem`: the same account) shows its reason beside the
  disabled button.
- **Pivots:**
  - Timeline carries the selected exhibits and accounts as the scope, plus the open message.
  - Connections opens Communications focused on the one selected account (disabled with a
    reason otherwise).
- **Export**:
  - The bar's Export button and the selection's "Export selected" open the existing
    `ExportSelected`, now controlled (it has a new controlled mode; Hypotheses keeps the
    toggle).
  - The exhibit builder opens beside it.
- **Inspector**: the selected item renders through `<Inspector>` in the shell's right pane:
  - the search hit section;
  - `ArtifactDetail` with the review, redaction and file-check sections (content unchanged;
    the inspector lane owns it).

  Enter or a double click expands a collapsed inspector and opens the audited view. Closing it
  clears `m`/`x` and returns focus to the row.
- **Case search results**: with `s`, the list is titled "Search results" and shows:
  - the run (match and item counts, its time with zone, the first 8 characters of the opaque
    ref) and Clear search;
  - columns for Time, item, Type, Source (file name), Account, Match (text / OCR text / field,
    span count) and Notes;
  - a note saying the scope narrows the search itself, while the review, mention and file-check
    filters narrow only the list;
  - in Media and Locations, a note that those views are not narrowed by the search, with "Show
    the results".
- **Table** (`ArtifactTable.tsx`) is redrawn in the design system's table style:
  - sticky header and sticky day groups;
  - sortable headers when the list is complete (Conversations; Files once every file is
    listed), with the sort in `es=<column>.<dir>`;
  - `data-ref` / `data-artifact` kept.

  The All artifacts list stays in the server's time order (it is paged; a client sort would be
  misleading).

## State, keyboard, help

- **State kept across sections and on Back:**
  - In the URL: view (`vw`), sort (`es`), conversation (`cv`), open item (`m`/`x`), search
    (`s`) and filters.
  - In memory only, per view and query: ticked rows and scroll position. They are ids and refs,
    never storage.
  - Entering Evidence from another section restores the last view of that case. Back is
    detected and not overridden.
- **Keyboard:**
  - Up/Down, Home/End, PageUp/PageDown move between rows;
  - Space ticks a row, and Shift+Up/Down or Shift-click extends a server-resolved range (exact
    count across "Show more"); in a complete list the range becomes listed items;
  - Enter opens the row in the inspector, and Escape clears the ticked rows;
  - `v a` / `v c` / `v m` / `v f` / `v l` switch views;
  - review keys `r u x b t n`, and `j` / `k` for next / previous unreviewed;
  - every key is listed in the shell's `?` overlay. The toolbar's private shortcut table is
    removed.

  **Behaviour change:** next/previous unreviewed moved from `]` / `[` to `j` / `k`, because the
  shell now uses `]` and `[` for the inspector and the nav.
- **Help**: each view has a HelpTip, and each facet menu says what it narrows.

## Brief items

- **11:** the Thread "Go to" column (context.module.css) has a fixed width and never breaks a word.
  The mention highlight belongs to the inspector lane (MarkedText) and is left to them.
- **10:** the hash-set import form takes the version merged into `redesign` (one column, ui
  fields, a styled file button); this lane restyled its menu around it.
- **#86 (file-check labels in Notes):** this used viewport breakpoints. It is now a container
  query on the Evidence view (≤ 1020 px of list width). There the File checks column is hidden
  and Notes carries the same labels. Wider, the column shows. The rule is the same; the trigger
  is now the list's own width, so the sidebar and the inspector are accounted for.

## Shared files touched (additive)

- `lib/caseScope.ts`:
  - `vw` also takes `conv` and `files`;
  - new keys `es` and `cv`.
- `components/ui/Icon.tsx`: added the `bookmark`, `tag`, `download` and `package` glyphs (Lucide
  paths).
- `components/shell/ModuleHost.tsx`: the evidence facet sections were removed from the shared
  sidebar (they moved above the list).
- `lib/modules/registry.ts`: Evidence entries only. Conversations and Files are now listed, with
  the views in the order Conversations, Media, Files, Locations.

## Known gaps

- `apps/web/node_modules` is committed on `redesign` as a symlink (from the analysis-text lane);
  it should be removed and ignored.
- Media and Locations stay listed in the nav for every case (the registry is static). A case with
  no image or location exhibit falls back to All artifacts with a note.
- Selection memory is cleared when the search run id changes (a re-run of the same query gets a
  new id), as before the redesign.
- Conversations is computed on the client from message metadata, up to 5,000 messages. A
  server-side conversation listing (and a `conversation` filter that review ranges understand)
  would remove the cap.
- Files can be sorted only once every file is listed.
- Media and Locations do not apply the review, mention or file-check filters (as before). They
  say so in the facet row.
