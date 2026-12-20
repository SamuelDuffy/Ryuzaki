# Redesign: shell and design system

What was built (branch `redesign-shell`, into `redesign`):

- **Inventory and route map**: docs/redesign/inventory.md, docs/redesign/route-map.md.
- **Design system** (apps/web/components/ui, app/tokens.css): tokens for a restrained light and
  dark palette, type scale, spacing, radii and density; one vendored SVG icon set (Lucide path
  data, ISC, no dependency); Button, Panel, ViewHeader, Facts, StatusLabel, DataTable, FilterBar,
  SelectionBar, Inspector, SplitPane, EvidenceRef, Timestamp (one formatter,
  lib/format/time.ts), AvailabilityState, ExperimentalNotice, WithheldInterpretation, HelpTip,
  ShortcutProvider and overlay. Legacy CSS variable names map onto the new tokens, so hosted
  screens take the new palette without edits.
- **Module registry** (apps/web/lib/modules): typed entries for every capability on main (hash
  modules, path routes, links and in-module tools); navigation, the Analysis index, the scope
  check and section shortcuts are generated from it.
- **Shell** (apps/web/components/shell): Cases is `/`; global Cases, Processing (`/lab`),
  Settings (`/settings`, Models, Methods and validation = research pages, About). The case
  layout keeps the header, section nav, workspace and inspector mounted across hash modules and
  the Compare and Cross-compare routes. Scope and selection stay URL-backed in the hash.
- **Legacy routes** (lib/legacyRoutes.ts): `/?case=` to Compare with spec/pair/q/k, `/search`
  to Cross-compare, invalid or missing cases to Cases with a prompt, `/case` to `/`. Old case
  hashes need no redirect (module id = hash tab).
- **Reference migration**: Cases (CasesHome) and Case > Overview (CaseOverview).
- **Specs**: e2e/redesign-shell.spec.ts; existing specs updated where the UI moved (tabs became
  section-nav links, Overview panels moved to their modules, Reuse and Writing features renamed,
  the bench moved to /compare).

Decisions:

- The case location stays in the hash, so every bookmark keeps working and module agents keep
  `go()`; the shell, not each module, owns it now.
- Overview keeps only the brief, progress, pending review, resume, exhibits and activity. The
  comparison map, questions and people moved to Analysis > Authorship; the ER/AI panels moved
  to Findings, Connections and Analysis (route-map.md).
- Recent activity and the Reports export record are hidden during an ER07 review session: the
  history can name withheld analyses.
- Dark mode is opt-in (Settings > Preferences); light stays the default.
- The Cases column counts message files (the API's n_files), labelled as such.

Known gaps:

- Hosted screens keep their old internals (their own headings, the bench's "Back to the case"
  bar, Evidence's own detail pane instead of the shell inspector) until their module agents
  migrate them.
- InvestigationPanel still shows lead prose claims (brief item 12); the Findings agent must gate
  them with WithheldInterpretation.
- Evidence Conversations and Files views are registered but unlisted until Evidence has a view
  key that does not change the shared type scope.
- `/workspace?case=` and `/report/<job>` are kept as they are, under the global bar.
