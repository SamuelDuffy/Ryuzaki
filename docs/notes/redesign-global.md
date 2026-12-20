# Redesign: global destinations (Processing, Settings) and their polish

Lane `global`, branch `redesign-global`, into `redesign`.

## What moved where

- **Global frame** (`apps/web/components/global/`): Processing and Settings share one layout
  with the case shell's interaction model: a collapsible left navigation (Up/Down between
  links, `[` collapses it), the workspace with a breadcrumb row, and the shared inspector pane
  (`InspectorProvider`/`InspectorPane` from the design system) on the right. Old paths stay the
  destinations, so bookmarks keep working (`/lab`, `/research/*`, `/about`).
- **Processing** (`components/processing/`, replaces `components/lab/`):
  - Requests (`/lab`): the queue of every case in queue order, a plain count line (open,
    overdue, unassigned, run throughput), filter by text and state, Show closed, the selected
    request in the inspector, `n` new request, `/` filter, Enter opens. The New request form is
    on the design system (aligned fields, proportional font, exhibits named by file).
  - A request (`/lab/<case>/<R>`): Request panel (facts, next steps as buttons with the role they
    are recorded under, priority and due date), Retention policy beside it, Processing runs (a
    DataTable with a progress bar; the selected run's items below with declared digest, stage,
    exhibit link and failure history; Retry failed is the primary action), Request trail.
  - Runs (`/lab/runs`, new): every run of every request, filter "Needs attention", retry from
    the row or the inspector, Enter opens the request. Runs are read per request (no new API).
  - Intake (`/lab/intake`, new): the RP02 intake queue of every case, one file per row: case,
    batch, file, size, type from magic bytes, stage with its failure reason, exhibit link.
    Retry, Add unread, Use next label, Add as separate exhibit and Cancel apply here; a stage that
    needs the examiner's input (field mapping, declaration, the file chosen again) links to the
    case ("Resolve in case"). A case whose intake cannot be read (an ER07 review session) is
    named as not shown.
- **Settings** (`components/settings/SettingsPages.tsx`, moved from `components/shell/`):
  Preferences (theme, density, display zone, keyboard), Storage and retention (cases folder,
  space used, retention default and limit, purge rule, intake and upload limits, retention of
  each case), Models and tools (model profiles with score semantics and calibration population;
  optional local tools with availability, what turns each on, and what still works without
  it), Deployment (version, build id and whether it is pinned, audit trail persistence, intake
  worker, service address, accounts: not available), Methods and validation (the six research
  pages, each a nav item), About.
- **Methods and validation**: the research pages run inside the Settings frame with a
  breadcrumb; `app/(classic)/research.css` brings their type, panels, tables and controls onto
  the tokens; the workbench's study cards are now one study per row; the EXPERIMENTAL label on
  Method failures is the outlined treatment. No number, source path or data flow changed: every
  figure still names its file under `artifacts/`.
- **About**: rebuilt on panels and labelled tables (no hero, no answer cards); its figures and
  their source comment are unchanged and now show `artifacts/analyses/w4a_apply-*`; the
  how-to-use steps describe the case-first flow.
- **Legacy entry**: `/workspace?case=` and `/report/<job>?case=` get an entry bar (Cases > case >
  Case record | Reports > Comparison report) with "Return to the case" or "Return to the
  case's reports"; an invalid or missing case is named as such. Nothing is redirected; the
  report view itself stays with the analysis-text lane.
- **Owner review fixes**: (a) Cases counts Exhibits (every kind, `n_exhibits`), with the message
  files as secondary detail; (b) Overview's exhibit table names non-message exhibits from the
  manifest's `exhibit_files`, never the media type; brief item 1 (the hidden run file input was
  a 1440 px box: now `hidden`); brief item 10 (hash-set import form: one column, full-width
  design-system controls, a file button with the chosen name, one primary Import).
- **Cases follow-ups**: `/` focuses the filter and `n` opens New case.

## Backend (additive)

- `CaseSummary.n_exhibits` (message files plus every other exhibit); `n_files` unchanged.
- `GET /v1/settings/effective` (`ryuzaki_api/system_settings.py`, `effective-settings-v1`):
  read-only storage, retention, limits, tools and deployment facts. No case content, file name
  or secret: a configured endpoint is reported as configured, never by its URL.
- Tests: `tests/w1_g_api/test_effective_settings.py`, one test added to
  `test_exhibit_files_and_transcodes.py`. OpenAPI and `schema.d.ts` regenerated.

## Shared files touched (additive, minimal)

- `components/ui/DataTable.tsx`: uses the `rowAttrs` prop added by the analysis-media lane (my own `rowData` dropped in the merge).
- `components/ui/Icon.tsx`: glyphs `requests`, `intake`, `refresh`, `storage`, `model`, `server`.
- `app/globals.css`: the legacy element defaults (`select`, `textarea`, search and text inputs,
  file inputs) are wrapped in `:where()` (zero specificity) so a design-system class such as
  `.input` wins. Before this, a search box in a FilterBar took 15 px type and 8 px corners and
  every `.input` select was forced to full width. Hosted legacy screens keep the defaults.
- `components/cases/FileChecks.tsx` (item 10 only) and `components/case/overview/CaseOverview.tsx`
  (fix b only). `components/shell/SettingsNav.tsx`, `SettingsPages.tsx` and
  `settings.module.css` were removed: Settings now has its own frame.

## Decisions

- Processing and Settings are left-nav destinations like a case, not top tab bars: the same
  keyboard model, the same inspector, and room for Methods and validation's six pages.
- Runs and Intake are read across cases in the browser (the queue, then each request or case)
  instead of a new aggregate API; fine for one computer, revisit for a shared deployment.
- Nothing in Settings is changed through the API: the effective values name the setting or
  environment variable that controls them.

## Known gaps

- "Conversational benchmarks" has no page or API on main, so nothing is listed for it.
- Brief item 9 (retention warning acknowledgement as the primary action) lives in Evidence's
  Export selected, not in this lane; the request page's retention box was tightened only.
- Accounts and roles are labelled unavailable (single-examiner deployment).
- The research pages keep their own components inside (restyled, not rebuilt on DataTable).
