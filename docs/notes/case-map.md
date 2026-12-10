# Case page map: a stack of grids, one per pair of files

## Built
- `CaseMap` in `apps/web/components/cases/CaseView.tsx` replaces the SVG of curves with one small
  grid per pair of evidence files that were compared: the questioned file's accounts down the
  side, the other file's accounts across the top (same-file pairs included, self hatched). Each
  square is the latest answer with strength and "run N×"; a dash is not compared yet. A pooled
  comparison (known side of several accounts) appears under each account it pooled, marked
  "pooled with X (E2)". Grids holding a Supports come first. Files with more than 8 accounts show
  the compared ones first and fold the rest into "+ N other accounts, not compared".
- The grids form one full-width stack of `<details>`: each closed header reads "E3 Telegram
  compared with E1 Discord" with a tally (n Supports / Inconsistent / Inconclusive, n not
  compared). Grids holding a Supports start open, the rest closed; "Open all" / "Close all".
- e2e: `apps/web/e2e/case-map.spec.ts`.

## Decisions
- First attempt (one grid, people as columns) mixed three sources on one axis; per file pair keeps
  each axis to a single source, matching the Cross-compare page's file-against-file model.
- Side-by-side grids read as clutter; a single stack whose closed headers summarise each pair
  scales to many file pairs and still shows every pair at a glance (rejected: a gallery showing
  one grid at a time, which hides gaps and stops comparison).
- Results are still never chained or combined.

## Known limits
- The open/closed state is not remembered between visits.
