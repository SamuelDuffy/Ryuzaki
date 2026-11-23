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

## Integration (INT-WEB)
Web client switched from the provisional spec to the real API (`apps/api/openapi.json`, W1-G + INT-API).
- `npm run gen:api` now reads only `../api/openapi.json`; `lib/api/openapi.provisional.json` and the
  fallback in `scripts/gen-api.mjs` are gone. `types.ts` aliases the real schemas (enums are inline in
  the spec, so `Decision`/`ScoreSemantics`/`JobState`/`InputFormat` are derived from fields).
- `HttpApiClient`: multipart bodies (`file` for parse-preview; `file_a`, `file_b`, `speaker_a`,
  `speaker_b` for comparisons; `model_profile` left at the API default), `credentials: "include"` for
  the `textstyle_session` cookie, `ErrorResponse` parsing. Errors show `message` plus
  `(request ID: …)` (falls back to the `X-Request-ID` header when the body is not an ErrorResponse).
  Reports are read from `ReportResponse.report`; job id, generated time and deletion deadline are shown.
- Flow is now: input (paste/upload, pasted text sent as `collection_a.txt|json`) -> speaker selection
  from the server's parse-preview (single speaker auto-selected, multi-speaker requires a choice) ->
  synchronous `POST /v1/comparisons` (201) -> report. The client-side speaker parser was removed; the
  API's parser is authoritative. Quality (windows, sufficiency, warnings) is shown on the report only,
  since parse-preview returns no QualityReport. The status-poll loop stays only for non-terminal states.
- Per-file limit is now 2 MiB (the API's 413 limit); non-.txt/.json uploads are rejected client-side.
- Removed/changed UI for missing features: no cancel (a note explains comparisons run in one request);
  "Cancel and discard inputs" is now "Discard inputs" (client-only; the API keeps no parse-preview
  files); "Delete uploads and report" is now "Delete report" (the API stores no raw uploads).
- Quality card shows the optional `n_total_messages`, `unique_words`, `n_conversations`,
  `time_span_seconds` (and `ComponentScore.n_messages`) as sent, or "unavailable" when null/absent.
  Warning codes are mapped to readable text via a copy of core `WARNING_TEXT` in `lib/semantics.ts`;
  unknown codes are shown verbatim. Parse-preview counts are labelled as eligible messages.
- Demo client uses the same real types and `File` inputs; fixtures are `DemoExample` objects
  (TXT `[ts] speaker: text` + JSON). Rules kept: DEMO FIXTURE badge on every demo screen,
  `calibrated_score` null, the one raw score tagged "demo fixture value, not a result", synthetic text
  only. Unique words / time span are counted from the synthetic text; `n_conversations` is null
  ("unavailable") in demo; windows/sufficiency/warning codes are fixture values and labelled so.
- Tests: demo e2e updated; new `e2e/live-api.spec.ts` stubs the API with Playwright routing to check
  multipart field names, 201 handling, `ReportResponse` unwrapping, optional-stat rendering, warning-code
  mapping and ErrorResponse message + request_id display.
- Manual smoke (not committed): API from this branch on :8000 (INT-API, CORS for localhost:3000),
  `next start` on localhost:3000, Playwright driving `/compare` with
  `tests/fixtures/synthetic_only/chats/conv_cooking_00.txt` vs `conv_cooking_01.json`:
  parse-preview 200 x2, comparisons 201, report 200 (INCONCLUSIVE, insufficient input under the
  20 msg / 256 token / 2 window gate, warnings rendered as text, optional stats populated), delete 204,
  reload -> 404 shown as "Resource not found. (request ID: …)". The session cookie worked cross-port.

### Known limits
- The web origin and API host must be same-site (e.g. both `localhost`) for the SameSite=Lax session
  cookie to be sent; `127.0.0.1` web vs `localhost` API will lose the session.
- `WARNING_TEXT` is duplicated in the UI; keep it in sync with core (or have the API return text).
- `X-Request-ID` header fallback only works if the API exposes it via CORS `Expose-Headers`.
- The synthetic chat fixtures have about 6 messages per speaker, so the real smoke test always ends
  INCONCLUSIVE; a scored (component-bearing) live report was only checked with stubs.
