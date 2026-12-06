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

## Real files (added later the same day)
- "Add files" sends each file to the local API's `POST /v1/parse-preview` and turns the reply
  into a card: format, size, SHA-256, accounts with message counts, the date span and what was
  left out. No message text comes back. Unreadable files get a card that gives the server's reason.
- The API now reads real-world exports, not just the plain `.txt`/`.json` chat formats:
  - a `.txt` that looks like WhatsApp, or a `.json` from Discord or Telegram, is detected by
    content (`detect_format_from` in core);
  - `.mbox` and `.eml` are read as email in memory (`import_email_bytes` and `split_mbox`;
    tested to give exactly the same result as reading the file from disk).
  - The same formats now also work for `POST /v1/comparisons`. The preview adds `sha256`,
    `n_bytes` and each speaker's first and last message time.
- The kind of writing on an uploaded card is a guess from the format, and the card says so. The
  register gate still decides at comparison time.
- Tests: 3 new API preview tests (WhatsApp, mbox, Discord), 2 importer tests and 1 e2e test
  (with the preview API intercepted).

## Known limits
- The size rules are hard-coded in the web app, and the synthetic demo files sit alongside real
  ones. There's no case storage (a reload empties it), no message preview and no audit trail yet.
- Register per file is asserted by the fixture, not by the register gate.
- Not done (backlog): message preview, alias linking, audit log, export of the setup.

## Owner preference: v1 look restored (2026-11-29)
The owner preferred v1's look to the post-review version. Restored: manila exhibit tags with the
punched hole, dashed empty slots, round and diamond check markers, actions to the right of the
checks, light control borders, v1's filter pill, v1's proportions, no tick labels, Known before
Questioned, and no dark mode. Kept: opening empty (no pre-paired accounts), the reason when
Compare is blocked, real file intake, Swap, hidden accounts, the detail rows, the wording, and
the invisible accessibility fixes (focus visibility, screen-reader labels, forced colours).
Lesson: blind reviewers' visual opinions don't override the owner's taste. Apply functional and
accessibility findings; show visual changes before adopting them.

## Rules from the profile and a real Compare (F4, F5), 2026-11-29
- `GET /v1/models/{profile}/rules` serves each calibrated kind of writing's calibration
  population, minimums, sampling caps and size bands, read from the bundle
  (`LuarPipeline.rules()`); it returns 404 for the mock. On the deployed profile it gives exactly the
  values the mock had hard-coded.
- The workspace loads these rules on start and says where they came from. If the service is
  off it uses a labelled built-in copy and Compare explains why it can't run.
- Compare sends the two uploaded files (kept in the tab only) with the chosen accounts to
  `/v1/comparisons` with the calibrated profile, then opens the report. Demo files can't be compared
  (they have no messages) and say so.
- **Bug fixed:** the web client never sent `model_profile`, and the API defaults to `mock`, so
  comparisons through the web UI were scored by the placeholder even when LUAR was loaded. The
  client now asks `/v1/models` and uses the first calibrated profile. A test checks this.
- Verified for real: deployed profile, two synthetic WhatsApp files, Compare, report
  (SUPPORTS, log10 LR 2.07, NUS SMS population). Both files were written in the same synthetic
  style, so this only shows the wiring works; it says nothing about accuracy.
