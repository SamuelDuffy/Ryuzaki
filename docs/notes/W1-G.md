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

## Integration (INT-API)
Supersedes the "TEMPORARY: parser" section and the placeholder quality-gate limit above.

- **Parser**: `TemporaryChatParser`, the `ChatParser` protocol and `create_app(parser=...)` are
  gone. `textstyle_api/parsing.py` is now a thin adapter over core: `.txt` -> `txt_chat`,
  `.json` -> `json_chat` (`ingest.parse`, `ParseConfig.max_bytes` = the API file limit).
  `txt_single` is not exposed because the current request shapes have no field to name its
  speaker. Reported parser version: `textstyle-core-ingest-1+regex-v1` (`PARSER_VERSION`;
  core has no version constant, so the API owns it).
- **Errors**: core `ParseError` -> 422 `unusable_content`, message `"<field>: <reason> (<core
  detail>)."`. Reasons: `not_utf8`, `invalid_json`, `json_not_array`, `invalid_json_item`,
  `binary_content`, `too_large`, `too_many_messages`, `unreadable`. Core details hold
  positions only. JSON items with a bad shape now reject the file (core behaviour) instead of
  being counted as unparsed.
- **Preview**: per-speaker counts use core `classify` (the rule set `prepare_corpus` uses) and
  `count_tokens` (`regex-v1`). `n_messages` and speaker counts are ELIGIBLE messages;
  `excluded_reason_counts` cover all speakers. Speakers come from `list_speakers` (exact names,
  never merged); speakers with no eligible message (SYSTEM, bots) are left out. Order: most
  messages first, ties in first-appearance order. A warning is added when timestamps fail to parse.
- **Comparisons**: speaker must match a parsed name exactly (else 422 `speaker_not_found`).
  Each side goes through `prepare_corpus` (style view); the `QualityReport` comes from core
  `assess_quality` with `n_total_messages`, `unique_words`, `n_conversations`,
  `time_span_seconds` filled from `CorpusStats`. A speaker whose messages are all excluded
  gets an INCONCLUSIVE (`insufficient_input`) report rather than an error. Quality warnings are
  now core codes (`very_few_messages`, ...; text in core `WARNING_TEXT`).
- **Quality gate config**: `Settings.quality` (core `QualityConfig`, defaults 20 messages /
  256 tokens / 2 windows: provisional, not validation-selected). The API's own 10/50/8
  placeholders are gone. The mock scorer is corpus-level: `n_windows=0`, `n_messages` set.
- **Demo**: examples now use personas p01/p02 (p00 writes too little to pass the core gate).
- **CORS**: `Settings.cors_origins` (default `http://localhost:3000`), credentials allowed,
  methods GET/POST/DELETE, `X-Request-ID` and `Location` exposed. Outermost middleware.
- **Tests**: `tests/w1_g_api/test_edge_cases.py` runs every W1-A edge-case fixture through
  `/v1/parse-preview` (exclusion counts, exact speakers incl. the three `Rina Vell` variants),
  checks comparisons never merge name variants, the new quality stats, and CORS. Existing
  tests that need a sufficient corpus now use 48 messages per speaker (core thresholds).
- `openapi.json` did not change.

### Known limits (integration)
- Form-field speaker names are matched as sent; JSON speaker names are NFC-normalized by core.
  A client sending a non-NFC name will get `speaker_not_found`.
- The masked view and `known_names` masking are not used by the API yet (style view only).
