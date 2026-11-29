# Case workspace mock (frontend first step), 2026-11-29

## What was built
- `apps/web/app/mock/workspace`: a clickable mock of the case workspace's first screen on a
  **synthetic** case (fictional accounts, counts and hashes). Not wired to the API; Compare runs
  nothing and no result or metric is shown.
- The question as a sentence: "Was [Questioned] written by the writer of [Known], or by someone
  else?" Both sides start empty (never pre-paired: an anchoring/bias risk the examiner review
  flagged).
- Pre-comparison checks mirror the deployed profile `profile-luar-2c424d74`: same register on
  both sides, >= 10 known, >= 5 questioned, 25 used per side (SMS 50), IRC/chat band at >= 100
  known and >= 10 questioned. Rules live in `apps/web/lib/demo/caseWorkspace.ts` and must come
  from the profile once wired.
- File pool (exhibits E1-E6 covering usable, uncalibrated and unimported files) and a detail
  panel: format, register, what the calibration means, the sampling rule, cleaning, SHA-256,
  time added, and per-account message-count bars with threshold ticks.
- The existing pages moved into the route group `app/(classic)/` (URLs unchanged) so the new
  screen can own its full-width layout. Font: `@fontsource-variable/schibsted-grotesk` 5.3.0
  (OFL), self-hosted so offline builds keep working.
- Same design as a private Design artifact: https://claude.ai/artifact/NvSuPvH2va7b1iZcawrzvu

## Review
Three blind reviewers (visual, forensic-examiner usability, WCAG 2.2 AA) used Playwright
screenshots at 1440/1024/768/390, plus dark and forced-colours modes. Fixed: the pre-paired
opening, a disabled Compare with no reason, dead ends (register mismatch now says why and where
to look, the phone backup gets extraction advice), contradictory sampling numbers, unlabelled
bars, no provenance, duplicate side assignment (now moves; Swap added; a second press
deselects), hidden accounts, focus clipped on the filters, forced-colours states, 3:1 control
borders, header focus colour, the Compare status not announced, the heading outline, dark mode,
and mobile jump-to-details.

## Tests
`e2e/workspace-mock.spec.ts`: opens empty; register mismatch blocks; chat band enables;
move-not-duplicate; under-10 can't be known; uncalibrated file explains. All 7 e2e tests,
lint and build pass.

## Known limits
- Mock data and rules are hard-coded; no upload, import, preview or audit trail yet.
- Register per file is asserted by the fixture, not by the register gate.
- Not done (backlog): message preview, alias linking, audit log, export of the setup.
