# W1-G — API service against mocks

## Built
FastAPI app in `apps/api/textstyle_api` (`create_app()` factory; `uv run uvicorn textstyle_api.main:app`).

| Method | Path | Success | Errors | Notes |
|---|---|---|---|---|
| GET | `/v1/health/live` | 200 | | process up |
| GET | `/v1/health/ready` | 200 | 503 | 503 if no model profile is loaded |
| GET | `/v1/models` | 200 | | one profile, `mock` (`is_mock: true`, uncalibrated) |
| POST | `/v1/parse-preview` | 200 | 400, 413, 415, 422 | multipart `file`; returns speakers + counts, no message text |
| POST | `/v1/comparisons` | 201 + `Location` | 400, 413, 415, 422, 500 | multipart `file_a`, `file_b`, `speaker_a`, `speaker_b`, `model_profile` (default `mock`); runs synchronously |
| GET | `/v1/comparisons/{job_id}` | 200 | 400, 404 | status (outline 12.3) |
| GET | `/v1/comparisons/{job_id}/report` | 200 | 400, 404 | `ReportResponse` wrapping core `ComparisonReport` |
| DELETE | `/v1/comparisons/{job_id}` | 204 | 400, 404 | |
| GET | `/v1/demo/examples` | 200 | | 3 `DEMO_FIXTURE` examples built from the W1-A generator |

Not built: `POST /v1/uploads/presign` (AWS, later) and `POST /v1/comparisons/{id}/cancel`
(jobs finish synchronously, so there is nothing to cancel yet).

- **Errors** (12.6): every error body is `ErrorResponse {code, message, request_id, details?}`.
  Request-shape errors are 400 (`malformed_request`); `details` carry only `loc` and `type`,
  never the submitted value. 422 = valid shape but unusable content (`unusable_content`,
  `speaker_not_found`, `unknown_model_profile`). Missing, expired and not-owned jobs all
  return the same 404 body.
- **Request IDs**: a well-formed `X-Request-ID` (`[A-Za-z0-9._-]{1,64}`) is echoed; otherwise
  one is minted. It appears on every response and in every error body and access-log line.
- **Sessions**: an opaque server-issued `textstyle_session` cookie (HttpOnly, SameSite=Lax).
  `SessionStore` is in memory, with a sliding session TTL and a fixed job TTL (both 1h).
  It takes an injected clock. Jobs die with their session.
- **Sizes**: 2 MiB per file (413). The request body cap is 2 files + 64 KiB. It is checked
  against Content-Length up front and counted while streaming, so chunked uploads are covered too.
  415 for extensions other than `.txt`/`.json` or an unexpected media type.
- **Scoring**: `compare()` calls the core `Scorer` protocol. `MockScorer` returns a word-set
  Jaccard labelled `uncalibrated_similarity`, version `mock-word-jaccard-0`. `calibrated_score`
  is always None. Every report is INCONCLUSIVE:
  `insufficient_input` (provisional gate: under 10 messages or 50 tokens on either side)
  or `no_validated_decision_policy` (no profile has a validation-derived threshold yet).
- **Log redaction**: a filter installed through the log record factory, so it applies to every
  record before any handler sees it. For `textstyle_api.*` loggers, str args become
  `[redacted]` unless wrapped in `SafeStr` (ids, route templates). For all loggers, exception
  messages are dropped and only the type and frames are kept. The test posts synthetic text
  with a unique marker (in message text, speaker names, filename, form fields and a scorer
  exception) and captures all loggers at DEBUG. It asserts the marker appears nowhere in
  the captured logs.
- **OpenAPI**: `apps/api/openapi.json` is committed. Regenerate it with
  `uv run python -m textstyle_api.openapi_export`. A test fails if it is stale. FastAPI's
  default `HTTPValidationError` 422 is stripped from the spec because validation errors
  are sent as 400 `ErrorResponse`.

## TEMPORARY: parser
`textstyle_api/parsing.py` (`TemporaryChatParser`, version `api-temp-parser-0`) is a stand-in
until W1-B lands. It reads only single-line `[YYYY-MM-DD HH:MM:SS] Speaker: text` TXT and the
`[{speaker, content, timestamp?}]` JSON. It doesn't handle system/bot/media/quote exclusion,
multiline TXT messages, other timestamp formats or language detection. Swap it via the
one-method `ChatParser` protocol (`create_app(parser=...)`).

## Decisions
- Response models reuse core `ComparisonReport`/`QualityReport`/`ComponentScore`. API-only
  envelopes (status, preview, models, demo, error) live in `textstyle_api/transport.py`.
- Comparison inputs are multipart files (paste can be sent as a Blob), since presigned
  uploads don't exist yet. Raw uploads are not kept; only the report is stored.
- Speaker-not-found errors don't echo the requested name.
- Job status uses 12.5 states. A sync job ends `INCONCLUSIVE` (or `COMPLETED` once a real
  decision policy exists).

## Known limits
- Single process, in-memory store: restarting loses everything, and scaling out needs
  shared storage.
- Scoring runs on the event loop. That's fine for the mock, but real models need a
  worker or threadpool.
- No idempotency (12.7), rate limiting (429), CORS or auth. The cookie is `Secure=False` by
  default (`Settings.cookie_secure`) so local http works.
- The quality-gate thresholds (10 messages, 50 tokens, 8 messages per window) are
  placeholders, not tuned values.
- Starlette prints a deprecation warning about `httpx` in its TestClient. It is harmless.
