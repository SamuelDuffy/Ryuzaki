# Phase 01 — Case evidence foundation

## Outcome

Open one saved case, select a reproducible evidence scope, and follow a result to its original exhibit and message. Establish the shared contracts once so timeline, reuse, style change, and relationships can run on the same case. The MVP is one local synthetic case, one paginated evidence view, and one case analysis tab with compatible read access. Add persistence for expensive derived results only when a feature demonstrates a need.

## Current implementation

Baseline inspected at `69836b2`. Check for newer work before creating missing components.

- `POST /v1/cases/{id}/files` in [`cases.py`](../../apps/api/textstyle_api/cases.py) uses the existing parse preview to validate an upload and stores the original bytes, format, SHA-256, file identifier, and approved field mapping. `CaseStore` keeps `case.json` and per-exhibit `.bin` files under the case directory. Defaults and limits come from [`settings.py`](../../apps/api/textstyle_api/settings.py). [`compose.yaml`](../../compose.yaml) binds the API and web to loopback.
- [`parsing.py`](../../apps/api/textstyle_api/parsing.py) refines text and JSON formats and supports approved CSV/JSON/JSONL mappings, native chat formats, and email. [`parsers.py`](../../packages/core/textstyle_core/ingest/parsers.py) defines `RawMessage.index`, `timestamp_utc`, `conversation_id`, `source_message_id`, and `reply_to`. Discord, Telegram, and email adapters retain some native IDs. Current indexes are parsed ordinals. `select_speaker` in [`selection.py`](../../packages/core/textstyle_core/ingest/selection.py) filters and normalizes authored text and builds scorer IDs. It does not propagate reply links into score messages. [`Message`](../../packages/core/textstyle_core/schemas/data.py) supports a reply field, so derive relationship evidence from the import projection before scoring filters. Display names alone cannot prove account continuity across exports.
- `/case/[id]` uses [`CaseView`](../../apps/web/components/cases/CaseView.tsx) and already has a Case Map, comparison list, links, and case navigation. `/workspace?case=…` opens the files and review surface, `/` is the Bench, and `/report/[jobId]` is the comparison report. Keep a single case entry point. Put analysis tabs or links in the saved case view and route message evidence to the existing case workspace inspection flow. Use the existing API client in [`client.ts`](../../apps/web/lib/api/client.ts).
- [`account_sample.py`](../../apps/api/textstyle_api/account_sample.py) demonstrates the content-view audit: verify case/file access, append `content_viewed` with exhibit, hash, and count, then return text. The case file download is separate. [`audit.py`](../../apps/api/textstyle_api/audit.py) stores hash-chained records and provides a verifier. These controls assume a trusted local operator. Keep new routes case-bound and exclude network exposure from this phase.

## Shared contracts

The names below are proposals for the foundation owner to finalize in [`schemas/`](../../packages/core/textstyle_core/schemas), with API request and response wiring in [`transport.py`](../../apps/api/textstyle_api/transport.py). Keep existing scoring contracts compatible. Record accepted fields and reasons in the phase note. Parallel feature implementers should request shared changes through the owner.

| Contract | Minimum fields and behavior |
| --- | --- |
| `CaseSnapshot` | `case_id`, opaque `snapshot_id`, sorted source entries with `file_id`, byte SHA-256, importer identifier, `parse_revision`, and approved mapping digest. Canonicalize before hashing and include any metadata version a result consumes, such as reviewed links. An unrelated case note edit leaves the base snapshot usable. A relevant source change makes new requests resolve a new snapshot. |
| `MessageRef` | `case_id`, `file_id`, `file_sha256`, `parse_revision`, `row_index`. `row_index` means `RawMessage.index`, not a source byte offset. It is stable for matching bytes and the same parse revision. Preserve native message ID and source locator separately if the importer exposes them. Resolve a reference against the selected case and exact source revision before returning text. |
| `AccountRef`, `ConversationRef` | Case-local opaque refs with an explicit origin namespace. Use native account/conversation IDs only when the adapter can establish their namespace. Fall back to an exhibit-scoped key. Store labels separately from IDs. Preserve reviewed account links as assertions with basis and provenance. |
| `Timestamp` | `utc`, status `explicit`, `assumed`, or `unknown`, plus a reason for assumptions or missing values. Offset-based time is explicit. Apply a timezone to ambiguous local time only with recorded import policy or examiner input and account for DST ambiguity. Keep the original displayed timestamp in restricted evidence review where available. The viewer timezone only changes formatting. |
| `EvidenceScope` | `case_id`, `snapshot_id`, `file_ids`, `account_refs`, optional half-open UTC range `[start, end)`. Normalize selections, bound scope and pagination, and give undated items an explicit path outside dated bins. Treat refs as selectors within the authorized case. |
| `EvidenceEvent` | Message ref, account ref, optional conversation ref, timestamp, importer evidence kind, any resolved reply ref with provenance, and text eligibility/exclusion metadata. Keep the original event and its scoring eligibility distinct. Support unknown or unresolved optional fields. |
| `AnalysisResult` | Envelope with `schema_version`, feature name/revision, snapshot, scoped request and config digest, status (`ready`, `partial`, `insufficient`, or `unavailable`), stable reasons, coverage counts, result ID, and evidence refs. A feature owns its typed payload. Explicitly distinguish observed facts, derived measurements, algorithmic candidates, and examiner assertions. Include unit and denominator with aggregates. |

For span evidence, use zero-based half-open Unicode code-point offsets against the exact reviewed string plus a declared view (`source` or `parsed`) and the view digest. Normalization can move offsets. Define the conversion to JavaScript display indices in one tested helper. Report unresolved spans without rendering highlights against different text.

## Implementation order

1. Add a synthetic fixture under `tests/fixtures/synthetic_only/` for two same-case exhibits, a second unrelated case, a mapped input, repeat display names, an explicit reply, duplicates, and explicit, assumed, and missing dates. Pin fixture timezones, scope, and expected refs. Verify deterministic refs across reopen. Leave source-native identifiers absent where the adapter has no support.
2. Build one case-backed import projection on the existing parse path. Read approved mappings from the saved exhibit. Resolve replies only in confirmed namespaces with a unique target, retain ambiguous or missing targets as unresolved, and collect coverage before scoring filters discard context. Avoid an unbounded response or full text transfer. Preserve the legacy score corpus and file preview behavior.
3. Add proposed `GET /v1/cases/{case_id}/evidence/events` for bounded metadata pages and an opt-in message view route using resolved `MessageRef`. Reuse case lookup and source byte validation. Use stable sorting with a source-ordinal tiebreak, cursor tied to the snapshot and normalized query, and the repository's API error envelope. Distinguish an unavailable source or incompatible revision from empty results. Audit the view before returning a snippet with `Cache-Control: no-store`.
4. Wire the Case View to the scoped metadata page, one timeline-ready result panel, and evidence drill-down. Keep date, exhibit, and account selections visible. Preserve keyboard navigation and stable selected refs on reload when the source revision still exists. Cover loading, empty, partial, expired, stale snapshot, and unavailable states. Use generated API types.
5. Add coverage and an export boundary. Export the case snapshot/version, method and scope, structured results, provenance and reasons, and the audit event reference where applicable. Use deterministic canonical serialization, no copied text by default, and export only explicitly selected results. Reuse T05 when implementing portable verification and replay. Treat a missing exhibit after explicit deletion or retention expiry as unavailable.

## Storage and lifecycle

- Use the existing case directory and single-process case-store lifecycle. Keep the initial projection in memory or rebuild on request within measured caps. If a derived index later needs disk, version its format, write atomically with restrictive permissions, bind it to the snapshot, and remove derived data when its source or case is deleted or expired. Check final snapshot validity before publishing a background result. Prefer a bound case-local file over a new shared database in the first slice.
- Treat display labels, parsed text, hashes, and results as case-sensitive data. Restrict labels and text to authorized case views with bounded fetches. Keep body text, query fragments containing text, unapproved entity values, and thumbnails out of URLs, logs, analytics, traces, and default exports. Render user content as text and avoid store-wide or browser persistent caches. The audit event records metadata and hashes suited to the existing retention model. Log event types and reason codes, with no raw names or evidence text.
- Record import, metadata changes, content views, and export through existing audit/history primitives. Keep system observations separate from examiner judgments. Project older cases additively at read time and explain when a source capability is unavailable. Carry old refs only while they resolve to identical evidence. Avoid silently reinterpreting old results through a new parser, timezone, or model.

## Worked example — Harbour Dispatch

Use one invented case across phases. E1 is a short dated dispatch export with `harbour-desk` and `tide-replies` and one explicit reply. E2 is a later export with a display label also seen in E1, an exact repeated dispatch message, and one message with no date. Put native IDs in fixtures where the format supports them. These are fixture facts. Compute actual counts and differences from the records in tests.

1. Import E1 and E2 with the shared projection. Resolving a ref opens the approved source view. Repeated labels in different namespaces stay separate unless the fixture provides a reviewed link.
2. Timeline shows dated messages in the selected range and makes the undated record separately discoverable. An examiner can select two windows for a within-account comparison using only a verified account scope.
3. Style change reports the measured feature shift and usable sample coverage, or records insufficient writing. The reuse view points to both identical dispatch messages, and the rerun can record a declared exclusion for copied material. Neither observation establishes account compromise, a change in writer, nor direction of copying without corroboration.
4. The graph shows the explicit reply edge with its evidence ref. Co-presence and unresolved links have their own traceable states. An examiner can record a hypothesis about the observed activity without replacing the underlying facts.
5. Export the selected observations with source refs, scope, revisions, coverage, and their classification as source facts, measurements, or hypotheses. A separate Bench run can reference known and questioned writing without treating the activity export as authorship evidence.

## Readiness gates from the coding handoff

The tasks below are tracked in [tasks.md](../tasks.md). Use this table to decide when to build on existing work. Only the evidence reference, scope, and privacy slice above gates descriptive prototypes.

| Task | Current baseline and application |
| --- | --- |
| T01 | Cross-compare has an exploratory caveat and a “same writer more likely” legend. Resolve T01 before exposing pair LRs or rank language in new analysis tabs. |
| T02 | Bench preselects accounts via URL. The profile, genre, and mapping provenance are not pinned through the handoff. Keep the comparison spec distinct from the general evidence scope and finish T02 before using analysis selections for a reproducible Bench run. |
| T03 | Register/AI gates and case validation exist. The inspected checkout lacks the proposed four-state coverage contract. Use explicit descriptive coverage now and finish profile applicability before new calibrated decisions. |
| T04 | Interactive and printable reports exist. Align material coverage and LR terms before adding new calibrated content to export. A descriptive export stays separate. |
| T05 | Case history, input hashes, and audit verification exist. A complete manifest and deterministic case replay remain separate work. Reuse digests and canonicalization now, and gate claims of replayability on T05. |
| T06 | Synthetic fixtures, demo docs, and smoke benchmark exist. Add this fixture to the next one-command demo once the product path and offline bootstrap can both be exercised. |
| T07 | Existing eligibility, pooling deduplication, and case review give a starting point. Consolidate overlap and provenance checks before analyses claim independence of compared samples. Leave the production AI gate unchanged. |
| T08 | Prior closed-set artifacts exist. The proposed fresh held-out candidate protocol remains research. Phase 05 uses observed interactions and has no dependency on candidate screening. |
| T09 | Cross-compare already has `plan_only` and a downstream pair cap. Its repeated per-account preparation is unrelated to the new metadata projection. Share a single-pass preparation implementation only when semantics match. |
| T10 | CI runs `make check` and repository Playwright specs exist. Add synthetic coverage for the new case analysis route. Gate release of the full replay workflow on the targeted end-to-end CI lane. |

## Verification and handoff

```sh
uv run pytest tests/w1_b_ingest tests/w1_g_api/test_cases.py tests/w1_g_api/test_case_history.py tests/w1_g_api/test_account_sample.py tests/w1_g_api/test_field_mapping.py tests/w1_g_api/test_meta_routes.py
uv run python -m textstyle_api.openapi_export
(cd apps/web && npm run gen:api)
(cd apps/web && npm run test:e2e -- e2e/workspace-cases.spec.ts e2e/workspace-mapping.spec.ts e2e/case-map.spec.ts)
make check
```

Add targeted tests for cross-case and cross-revision refs, duplicated native IDs, deterministic pagination, audit failure with no returned text, late result completion after deletion, permission/file lifecycle, stable ref reopening, and a mapped synthetic upload through Case View. Check that legacy case history, report rendering, and comparisons still work. Record the schema, commands, outcomes, and supported import capabilities in `docs/notes/01-foundation.md`.
