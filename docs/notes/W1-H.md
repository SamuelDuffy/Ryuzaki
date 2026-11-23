# W1-H — Web UI against mocks

## What was built (apps/web only)
- `/` landing: explains style comparison is not identity detection; links to `/compare` and to demo mode.
- `/compare` (live, real API): two panels (paste or upload TXT/JSON, 1 MB form limit),
  client-side speaker listing with a required explicit speaker choice for multi-speaker JSON,
  permission acknowledgment, preflight quality screen (`POST /v1/parse-preview` per side),
  job creation + status polling with exponential backoff, then `/compare/report/[jobId]`.
- Report page: decision (glyph + text, never colour alone), abstention reason, calibrated score
  (shown as "Unavailable" when null; when present it is shown with its calibration population),
  component table with explicit semantics labels ("uncalibrated similarity (not a probability)" /
  "uncalibrated distance (not a probability)"), quality A/B with warnings, limitations,
  model versions, and a "Delete uploads and report" button with in-page confirmation
  (`DELETE /v1/comparisons/{job_id}`).
- Demo mode: only under `/demo/compare` (explicit link/toggle). `app/demo/layout.tsx` renders a
  "DEMO FIXTURE" badge on every demo screen. `DemoApiClient` (in-browser mock) accepts only the
  bundled synthetic examples (inputs are read-only in demo). Demo reports are always INCONCLUSIVE,
  `calibrated_score` is null, and the single numeric component value is tagged
  "demo fixture value, not a result". Message/token counts in demo quality cards are counted from
  the synthetic text; windows/sufficiency/warnings are fixture values and labelled as such.

## Typed client
- `npm run gen:api` (`scripts/gen-api.mjs`) runs openapi-typescript on `../api/openapi.json`,
  falling back to `lib/api/openapi.provisional.json` when that file is absent. Output:
  `lib/api/schema.d.ts` (generated, committed); `lib/api/types.ts` aliases it.
- The provisional spec is hand-written from outline 12.1-12.5 and mirrors
  `textstyle_core/schemas/reports.py` (QualityReport, ComponentScore, ComparisonReport).
  Request/response shapes for parse-preview, comparisons and status are W1-H's guesses.

## MUST change at merge with W1-G
1. Run `npm run gen:api` once `apps/api/openapi.json` exists, then `npm run lint`.
2. Reconcile any differences in schema names (`types.ts` aliases), the parse-preview contract
   (assumed: `{format, content, selected_speaker}` -> `{upload_id, speakers, selected_speaker, quality}`),
   the comparison request (outline 12.2 shape), `JobStatus` and error body (`{detail}`).
3. Delete `lib/api/openapi.provisional.json` and the fallback branch in `scripts/gen-api.mjs`.
4. Set `NEXT_PUBLIC_API_BASE_URL` (default `http://localhost:8000`); W1-G must allow CORS for the web origin.

## Tests
- `npm run lint` (eslint + tsc), `npm run build`.
- `npm run test:e2e`: Playwright (chromium) against a production build on port 3107:
  full demo flow (speaker selection, keyboard consent, preflight, report semantics labels,
  delete), insufficient-input INCONCLUSIVE path, and a check that `/compare` shows no demo badge or fixtures.

## Deps added (dev only)
`@playwright/test` 1.65.1, `openapi-typescript` 7.13.0. No runtime deps, no external fonts/CDNs.

## Known limits
- Live mode is untested end to end (no API yet); only the demo flow is covered by e2e.
- Demo jobs live in browser memory: reloading a demo report URL shows "not found".
- No upload-delete route exists in 12.1, so "Cancel and discard inputs" on the preflight screen only
  clears client state; server-side uploads from parse-preview rely on API retention.
- No analysis cancel button (route exists in 12.1; not wired). No JSON/HTML report download yet.
- Date range / sample preview from outline 10.2 not shown; preflight shows only what QualityReport carries.
