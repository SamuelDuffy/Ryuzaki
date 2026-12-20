# Redesign: evidence inspector

Lane `inspector`, branch `redesign-inspector`, into `redesign`.

## What moved where

- The selected item's detail no longer sits in Evidence's own 19rem / 16rem column (the cramped
  ~265 px pane of brief item 2). It renders into the shell's right-hand Inspector through
  `components/case/inspector/ItemInspector.tsx`, which replaces `ArtifactDetail.tsx` and
  `EvidenceDetail.tsx` (deleted). The Evidence lane's `EvidenceView` (#95) renders
  `ItemInspector` in place of its `<Inspector>` + `ArtifactDetail` block; its own state (opened
  message, Enter-to-open, pivots, OCR pick) is passed in unchanged.
- One layout for every kind (message, record, image, video, document, unsupported file):
  1. Header: kind and reference ("Message · E2 row 1", "Record 4 · E8"), exhibit and file name;
     Widen, Collapse, Close.
  2. Identity and provenance: kind, the reference with Copy reference (and Open in Evidence
     outside Evidence), exhibit, account, time through the one `Timestamp` formatter with its
     basis, row or SHA-256; the "outside the current filters" notice; Go to (Show in source,
     In Timeline, In Communications, Find matches for this message).
  3. Sections, always in this order, each with a HelpTip: Content (message text / record /
     image / file) > Search matches > Thread > Mentions > Review > File checks > Examination
     tools > Redaction > Seen in other cases > Hypotheses. A section is shown only when it
     applies to the item.
- Sections collapse (heading toggle) and the choice is remembered per viewer in local storage
  (`ryuzaki.inspector.section.<id>`: ids only, never content). Review is not collapsible: the
  review toolbar's `t` and `n` keys put focus in it.
- **Every section** (Connections, Analysis, Findings and any view without its own record
  inspector): the shell mounts
  `SelectionInspector` in `ModuleHost`. When the location carries a selection (`m` or `x`) it
  reads that one row (`GET /artifacts?item=…`, metadata only) and shows the same ItemInspector
  beside the module's view; "Open message" there is the same audited view. A module that puts
  its own content in the inspector always wins (`fallback` content). Evidence declares
  `ownInspector: true` in the registry and renders ItemInspector with its listed row.
  Module lanes can now open an item beside their view with `go({ merge: messageParam(ref) })`
  (or `{ x }`) instead of pushing to Evidence.
- Wide mode: the inspector head has Widen / Narrow (shortcut `w`, remembered per viewer). In wide
  mode the pane is `min(1080px, 100vw - nav - 420px)`. Examination tools that need width (SQLite
  pages, video timing) also offer "Widen" on their section.
- Shortcuts (listed in `?`): `w` widen or narrow, `o` open the selected item's audited view,
  `]` collapse or expand (shell).

## Brief items fixed

- 2: SQLite Inspect lives in the inspector (380 px default, resizable to 720, wide mode up to
  1080); its EXPERIMENTAL chip is now the outlined `ExperimentalNotice` with its gate sentence.
  Parser comparison, Timing map and Sector check get the same treatment.
- 3: "Seen in other cases" has no inner scroll box (the 18rem `max-height` cut off the last row);
  the table runs at full length.
- 11: the Thread "Go to" column is 4.75rem and never wraps; the mention mark is a tint with an
  underline (current: stronger tint, 2px underline) instead of a box-shadow ring that read as a
  focus ring.
- Times in Review (breadcrumb, notes) and Mentions history now go through `Timestamp` (zone
  always shown) instead of `toLocaleString` / sliced ISO strings.

## Backend (additive)

- `GET /v1/cases/{id}/artifacts?item=<file>.<rev>.<locator>` (repeat, up to 20): only those rows,
  every other filter still applies and the cursor is bound to the set. Bad keys answer 400
  `invalid_item`. ER07 blinding is unchanged (the route is filtered as before). Tests in
  `tests/w1_g_api/test_artifacts_routes.py`; `openapi.json` and `schema.d.ts` regenerated.

## Shared files touched (additive)

- `components/ui/Inspector.tsx` + css: `widenable`, `fallback`, `useInspectorState().wide/setWide`;
  `InspectorSection` gains `id`, `help`, `meta`, `collapsible`, `defaultOpen`, `testId`. Existing
  callers (Overview) unchanged.
- `components/ui/Icon.tsx`: `widen`, `narrow`, `video`, `record`, `bookmark`.
- `components/shell/ModuleHost.tsx`: one line mounting `SelectionInspector`.
- `lib/modules/types.ts` (`ownInspector?`), `registry.ts` (set on `evidence`).
- `components/case/evidence/EvidenceView.tsx`: only the inspector call site and its imports.

## Audited viewing, ER07, redaction

Unchanged: content still opens only through the audited routes and is held in component memory
for the current selection; nothing text-derived reaches the URL or storage. Redaction (RP10) keeps
its editor, leakage checks, approve/export/revoke; it is listed only for kinds it supports.

## Known gaps

- Timeline (#92) renders its own record inspector (placement, bucket, Open in Evidence), which
  wins over the shell's selection inspector there. Folding its placement facts into ItemInspector
  (an extra section) would give Timeline the same audited open, review and sections; left to the
  Timeline lane to avoid editing its merged view.
- `e2e/case-lead-send-to-review.spec.ts` (from main) expects Investigation on Overview; it now
  lives in Findings > Leads. Not this lane's spec.

- Evidence still owns the opened-message state and Enter-to-open; `useOpenedMessage` in
  `components/case/inspector/useItem.ts` is ready for the Evidence lane to adopt.
- Other modules still push to Evidence on "Open"; switching them to open beside the view is a
  one-line change per module for their lanes.
- Image comparison side by side is not built (no comparison view exists yet); wide mode is where
  it would go.
- Sub-components (Review, Mentions, Redaction, tools) keep their older internal controls
  (review.module.css buttons) inside the new frame; their visual polish is a follow-up.
