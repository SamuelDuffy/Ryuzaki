# RP10 fix: image region dropped under load

## Cause
`RegionPick` in `apps/web/components/cases/RedactEditor.tsx` kept the drag in progress only in
React state. `onPointerMove` and `onPointerUp` read `drag` from the closure of the last committed
render. Pointer moves are continuous events, so React renders them later, in a scheduler task.
On a busy main thread, Chrome runs queued input before that task. The pointer-up handler then saw
a stale `drag`: either the gesture's start, which made the region too small, or `null`, which
dropped the region. The "Regions to redact" table then had 0 rows (case-redaction.spec.ts, the
first `toHaveCount(1)` in the image test).

## Fix
The drag in progress now lives in a ref, and the handlers read the ref. The state only mirrors
the ref so the box being drawn is rendered. Nothing else changed.

## Regression
`image: a region drawn faster than the page renders is kept whole` dispatches pointerdown, two
pointermoves and pointerup in one task, so React can't render in between. It asserts one row with
the exact drawn box. It failed (0 rows) before the fix and passes after it.

## Verified
- `case-redaction.spec.ts --repeat-each=20 --workers=2`: 80/80 passed.
- Full mocked suite plus case-redaction (both projects at once, `--workers=4 --repeat-each=3`):
  every redaction test passed. `case-reuse-anchor.spec.ts` failed 2 of 3 times because of an extra
  reuse refetch. That is a separate flake in a different component and is not fixed here.

## Limits
The regression uses synthetic PointerEvents (pointerId 1, mouse). It reproduces the
handler-ordering race, not Chrome's input scheduling itself.
