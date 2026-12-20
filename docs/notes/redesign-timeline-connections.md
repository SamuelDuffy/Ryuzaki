# Redesign: Timeline and Connections

Lane `timeline-connections`, branch `redesign-timeline`, into `redesign`.

## What moved where

| Before (hosted panel) | Now |
| --- | --- |
| `cases/TimelinePanel`, `TimelineMixed`, `Histogram`, `Heatmap`, `EventCompare`, `LatencyTable` | `components/case/timeline/` (`TimelineView` and its parts) |
| Clocks (BT01) and Reconstruction (Phase 08) rendered at the bottom of the Timeline | Only in Analysis > Clock reconciliation and Analysis > Event reconstruction. The Timeline links to each once, in the line under the chart. |
| `cases/CommunicationsPanel`, `EgoView`, `ContactsSection` | `components/case/connections/CommunicationsView`, `EgoView`, `Contacts` |
| `cases/DependenciesPanel`, `DependencyGraph`, `DependencyTables` | `components/case/connections/DependenciesView`, `DependencyGraph` |
| `cases/CorrelationPoolPanel` | `components/case/connections/PoolView` |

The old files are deleted; the registry entries for `timeline`, `communications`, `dependencies`
and `pool` load the new views, and their wrappers are gone from `components/case/hosted.tsx`.

## Timeline

- One panel with the bucket size, the zone and range basis, the time policy, the time-status line
  (counted, explicit, assumed clock, outside the range, undated), the chart with its type lanes
  and the experimental reconciled lane, and the brush line. Then **Dated records**, then
  **Undated records** as its own table below, which states the predicates that cannot apply to
  it (range, zone, time policy) and the ones that do (exhibits, accounts, types).
- Every record row is the shared selection (`m` / `x`): click or arrow keys open it in the
  inspector (reference with Copy reference and Open in Evidence, time in the display zone and
  UTC with the assumed mark, how the time is known, placement in the combined timeline, source,
  actions: Show its bucket, Count assumed times, List undated, Clear filters). Enter, a double
  click or the row's icon opens it in Evidence (the audited view). Reload and Back keep it.
- The brush (drag or Shift+Arrow) lists its records; **Use as date range** (or `R`) writes the
  shared scope's `from`/`to`, which Evidence and every module then read.
- The display zone is display only: `Timestamp` relabels every time; `datetime` is unchanged.
- Weekday × hour (grid or labelled list), Event comparison (windows and per-exhibit coverage as
  tables) and Turn latency (a conversation row opens its transitions in the inspector) follow.
- Shortcuts (listed in `?`): `C` focus the chart, `U` the undated list, `R` use the brush as the
  date range.

## Connections

- **Communications**: focus account and edge types in a toolbar; edge-type availability with
  reasons; focus facts; a **Relationships** table (type, direction, account, count, records,
  first and last time, time notes) that is the keyboard path; a row opens the inspector with the
  observed relationship, its basis ("observed in the exhibits ... not an association or
  identity finding"), shared conversations and the supporting records (each opens in Evidence).
  The one-hop diagram is a second, hideable view of the same edges. **Examiner assertions** (the
  case record's account links, examiner or unconfirmed suggestion, with basis) are a separate
  panel and never drawn as edges. Contacts and calls are labelled tables.
- **Sources and derivatives**: counts, graph, declare form and rules in one panel; nodes in a
  table whose rows open the inspector, which splits **Computed relations** from **Declared by
  you** (withdraw is there). Graph hover/focus and the selected row stay in sync.
- **Other cases**: pool state, join/move/leave form, members table (a row opens the inspector).

## Decisions

- The Clocks lane: the Timeline no longer mounts `ClocksPanel`, so its lane is handed over by a
  small in-memory store, `lib/clockLane.ts` (per case, this page only, never stored; a reload
  starts with no lane, as before). The Analysis module view (`components/case/clocks/ClocksPanel`
  default export, from the analysis-media lane) passes `onResult` into it, so the "Timeline lane"
  policy control is shown there. Policy
  ("this visit" / "saved declarations") is still chosen in Clock reconciliation; going back to
  that module starts a new visit (its state is per mount, as it was).
- The brush commits to the shared scope only on an explicit action. The scope's range is whole
  days in the display zone (`from`/`to`); an hour-level brush therefore widens to its days. A
  sub-day shared range would need a scope contract change (shell owner).
- Two record lists are read: the dated selection and the undated list, each paged by 50.

## Shared files touched (additive)

- `components/ui/DataTable.tsx`: optional `rowAttrs` (data-* attributes per row) for test hooks.
- `components/case/hosted.tsx`: removed this lane's wrappers.
- `components/case/clocks/ClocksPanel.tsx` (analysis-media lane): `ClockLane` now comes from
  `lib/clockLane`, and `ClocksView` publishes its lane there. The re-export
  `components/cases/ClocksPanel.tsx` is removed (its only importer, the old TimelinePanel, is gone).
- `lib/modules/registry.ts`: this lane's entries (views, summaries).
- Specs whose UI moved: case-timeline, case-timeline-mixed, case-clocks, case-clocks-followups,
  case-reconstruction, case-communications, case-dependencies, case-correlation,
  case-integration, full-site-review. New: `e2e/redesign-timeline-connections.spec.ts`.

## Known gaps

- Contact rows have no inspector: Enter or the row action opens the source in Evidence.
- The Event reconstruction module still says "Mark in Timeline": it sets the shared selection, which
  the Timeline shows when opened (the Analysis lane may want to rename it).
- `ScopeSidebar` and `CoverageDeclarations` are shell-owned and unchanged.
- `harbour-review-demo` 6-8 failed once at its reload step (Evidence review state), after the
  Timeline pivot it checks had passed; not in this lane's files.
