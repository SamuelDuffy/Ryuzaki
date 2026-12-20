# Redesign: analysis-media lane

Branch `redesign-analysis-media`, into `redesign`. Owns Analysis > Multimedia examination,
Event reconstruction, Clock reconciliation and Fragility.

## What moved where

| Before | Now |
| --- | --- |
| BT02 video timing, BT04 plane measure, BT05 sector check, RP07 image metadata: only in the Evidence detail pane | Also Analysis > Multimedia examination (`#media`), one module with four tools. `mt` picks the tool (video is the default), `x` the image or video, `mx` the record exhibit for the sector check. Tabs move with Left/Right/Home/End; keys 1 to 4 switch tools (listed in the `?` overlay). |
| Reconstruction panel at the bottom of the Timeline | `#reconstruction` (components/case/reconstruction). The Timeline keeps only a pointer panel ("Open in Analysis"): the inferred order is never part of the Timeline. |
| Clocks panel in the Timeline | Same component, now in components/case/clocks, mounted at `#clocks` and still in the Timeline (which passes `onResult` and gets the lane-policy control). components/cases/ClocksPanel.tsx is a re-export. |
| Fragility (hosted) | `#fragility` (components/case/fragility). |

## Layout (the lane pattern)

Every module: the outlined ExperimentalNotice with the gate sentence (from the registry entry, or
per tool / per run where status differs), a Setup panel with the examiner's declarations as one
`DeclForm` (labelled fields in a grid, fieldset legend, note, primary action first), Results panels
with captioned `DataTable`s, and the selected row's source in the shell inspector (Copy reference,
Open original). Shared pieces: components/case/examine (ExamParts.tsx, exam.module.css).

- Clock declarations (device-log form, reconciliation settings, saved declarations) and plane
  points all use the same form pieces; per-row anchor, place and reset inputs stay in the device
  records table (inline cell controls, never clipped).
- Fragility: a timeline run is descriptive; a plane-measurement run carries its own notice with
  the photogrammetry gate. Selecting a row opens its driving exhibit in the inspector.
- Image metadata is labelled Descriptive; the other three tools are Experimental with their gate.

## Brief item 8 (Reconstruction)

The time cell renders one `Timestamp` per line (`nowrap` on each instant; a range is two lines,
"after" / "before"), so no instant wraps. Decide controls are real buttons with a select in a cell
that grows; the table cells wrap instead of clipping at 1280 px. Every table sits under a panel
heading (Exports read, Observed and reconstructed, Reconstructed sequence, Possible duplicates,
Rows in a different order, Your decisions). Record details moved from an expanding sub-row into
the inspector; the selected record is the shared `m` key, so reload, Back and "Mark in Timeline"
agree.

## Shared changes (additive)

- `components/ui/DataTable.tsx`: `rowAttrs` (data-* per row) and key events from controls inside a
  cell are left to that control (typing a space in an input no longer toggles the row).
- `lib/caseScope.ts`: tab `media`; keys `mt`, `mx`, `rf`, `ck` (clock source row), `fr` (reserved
  for a fragility run).
- Shared media components (components/cases VideoTiming, MeasureTool, SectorCheck, ImageView): the
  "Experimental" chips became the outlined ExperimentalNotice with the tool's gate (from
  components/case/media/tools.ts); `ImageView measureOpen`, `SectorCheck open` props added. The
  Evidence detail pane keeps working unchanged otherwise.
- Removed: components/cases FragilityPanel, ReconstructionTables, ClockDeclarations, DeviceLogs
  (moved), fragility.module.css; hosted.tsx wrappers for Reconstruction, Clocks, Fragility.

## Specs

New: e2e/redesign-analysis-media.spec.ts. Updated where the UI moved (intent kept):
case-reconstruction (now `#reconstruction`, details in the inspector), case-clocks (source row in
the inspector, `ck` in the URL), case-sectors and case-video-timing (notice text, notice inside the
opened section).

## Known gaps

- The media tools' internals (VideoTiming, MeasureTool, SectorCheck tables) still use their own
  pre-redesign table CSS inside the new module frame; they are shared with the Evidence detail
  pane, so restyling them is a follow-up for whichever lane owns that pane last.
- The sector check runs from the first record of the chosen exhibit; its verdict box names that
  record, the checked-records table lists all of them.
- The fragility plan editor for several views is still API-only (as before).
- Route-map put Sector check under "Low-level examination"; per the lane assignment it lives in
  Multimedia examination.
