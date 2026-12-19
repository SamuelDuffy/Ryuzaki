# RP01–RP05 implementation architecture (baseline origin/main 031c5c0)

I read everything on origin/main without writing to the repo. I also read the in-flight BT01 worktree (`.claude/worktrees/agent-ace4c7003a47d4c3c`, branch `bt01-clocks`, uncommitted).

## 0. Facts the design depends on

- **Base snapshot.** `CaseSnapshot.sources` is built from `case["files"]` only (`evidence_events.case_snapshot`). `snapshot_id` is the digest of the `SnapshotSource` dumps. If a field is added to `SnapshotSource`, `EvidenceScope` or `AnalysisResult`, every existing snapshot_id and result_id changes, and exports then read `result_changed`. **Rule for all lanes: add no fields to the hashed Phase 01 contracts.** Wrap them in new contracts instead.
- **Message routes and `ChatFormat`.** `_load` marks any importer outside `ChatFormat` as `source_unreadable`. If a non-message exhibit is put in `case["files"]`, every message module turns `partial`. `CaseFileOut.preview` (`ParsePreviewResponse`, which includes speakers) is also mandatory there.
- **BT01's current shape (uncommitted).** It stores `case["device_logs"]` (separate from `files`) and adds `exhibit_ids(case)` as a shared label space. Its routes are `POST /device-logs` and `GET /device-records`. It builds a **separate** `device_snapshot()` and has `DeviceRecordRef{case_id, file_id, file_sha256, parse_revision, source_row≥2, native_record_id?, native_time}`. Its docstring already plans to "be absorbed as the record kind". RP01 must replace the second snapshot with the single manifest snapshot.
- **Search terms in URLs.** Uvicorn access logs are not redacted for non-`textstyle_api` loggers. A search term in a URL query string would reach the logs, so **search must be POST with a JSON body**.
- **Storage limits today.** Per-file limit is 2 MiB. Request limit is `2*max_file_bytes+64KiB`. `max_case_files` is 100. There is no background job framework. `_write_atomic` replaces the target, so it does not refuse to overwrite.
- **Local SQLite.** uv's Python 3.11.16 ships SQLite 3.53.1, with FTS5, the trigram tokenizer and `contentless_delete` (≥3.43) available.
- **No API helper exported.** `lib/api/client.ts` keeps `request()` private, and `api` is one object literal, which makes it a merge hotspot.

## 1. RP01: artifact contract

**New shared contract file:** `packages/core/textstyle_core/schemas/artifacts.py`, exported from `schemas/__init__.py`. RP01 is the only owner of this file and of `evidence.py`. `evidence.py` is not changed. `EvidenceEvent.source_locator: str|None` stays, documented as superseded.

```text
ARTIFACT_SCHEMA_VERSION = "artifact-v1"
ArtifactKind = Literal["message","record","image","document","video","audio","unsupported"]
LocatorKind  = Literal["whole","message","record","page","image","video_frame","audio_range"]

class Point(_Frozen): x: int = Field(ge=0); y: int = Field(ge=0)         # original pixel grid, origin top-left
class Polygon(_Frozen):
    points: tuple[Point, ...] = Field(min_length=3, max_length=64)       # validator: inside width/height at resolve time

class WholeLocator(_Frozen):   kind: Literal["whole"] = "whole"          # the exhibit itself (unsupported, file-level notes)
class MessageLocator(_Frozen): kind: Literal["message"] = "message"; row_index: int = Field(ge=0, le=10_000_000)
class RecordLocator(_Frozen):
    kind: Literal["record"] = "record"
    record_index: int = Field(ge=0, le=10_000_000)        # reader ordinal: the identity
    source_line: int | None = Field(default=None, ge=1)   # 1-based start line in original bytes (line formats)
    native_record_id: str | None = Field(default=None, max_length=300)
    native_time: str | None = Field(default=None, max_length=64)   # as written (BT01 lossless)
class PageLocator(_Frozen):   kind: Literal["page"]="page"; page_index: int = Field(ge=0); region: Polygon | None = None
class ImageLocator(_Frozen):  kind: Literal["image"]="image"; region: Polygon | None = None   # None = whole image
class VideoFrameLocator(_Frozen):
    kind: Literal["video_frame"]="video_frame"; stream_index: int = Field(ge=0)
    pts: int; time_base_num: int = Field(gt=0); time_base_den: int = Field(gt=0); region: Polygon | None = None
class AudioRangeLocator(_Frozen):
    kind: Literal["audio_range"]="audio_range"; stream_index: int = Field(ge=0)
    sample_start: int = Field(ge=0); sample_end: int; sample_rate: int = Field(gt=0)     # half-open, validator start<end
SourceLocator = Annotated[Union[WholeLocator, MessageLocator, RecordLocator, PageLocator,
                                ImageLocator, VideoFrameLocator, AudioRangeLocator], Field(discriminator="kind")]

class DerivativeRef(_Frozen):          # RP04 OCR / RP07 preview / RP10 redaction plug in here
    derivative_id: str = Field(pattern=DIGEST_ID_PATTERN)
    kind: Literal["text_ocr","text_transcript","preview","redacted"]
    derivative_sha256: str = Field(pattern=SHA256_PATTERN)

class ArtifactRef(_Frozen):
    case_id: str; file_id: str; file_sha256: str
    parse_revision: str                    # content revision of the reader (same meaning as MessageRef)
    locator: SourceLocator
    derivative: DerivativeRef | None = None   # a hit/anchor inside a derivative, never the original
    def artifact_id(self) -> str: return digest_id(self.model_dump(mode="json"))
    @classmethod
    def from_message_ref(cls, r: MessageRef) -> "ArtifactRef": ...   # locator=MessageLocator(r.row_index)
    def as_message_ref(self) -> MessageRef | None: ...                # only kind=="message" and no derivative
    def locator_key(self) -> str: ...  # URL form: m7 | r12 | p3 | i | v0.9000 | a0.0-48000 (regions never in URL)

FieldStatus = Literal["provided","absent_in_source","unsupported_by_reader","unknown"]
class FieldCapability(_Frozen): name: Literal["time","account","conversation","native_id","reply",
                                  "text","dimensions","location","pages","streams"]; status: FieldStatus
class ReaderCapabilities(_Frozen):
    reader: str; reader_version: str; locator_kinds: tuple[LocatorKind, ...]; fields: tuple[FieldCapability, ...]

ExhibitState = Literal["readable","unsupported","source_missing","source_inaccessible","source_changed","source_unreadable"]
class ManifestExhibit(_Frozen):
    source: SnapshotSource                 # unchanged Phase 01 type (importer = reader name)
    artifact_kind: ArtifactKind; media_type: str | None; n_bytes: int
    state: ExhibitState; capabilities: ReaderCapabilities
    n_artifacts: int | None                # None when not readable
    native_namespace: str                  # "exhibit:E7": Phase 01 decision 4 holds for every kind
class CaseManifest(_Frozen):
    schema_version: Literal["manifest-v1"]; case_id: str; snapshot: CaseSnapshot; exhibits: tuple[ManifestExhibit, ...]

ResolveStatus = Literal["ok","ref_other_case","source_deleted","source_unavailable",
                        "revision_incompatible","locator_unsupported","locator_out_of_range"]
```

**Readers.** New file `packages/core/textstyle_core/ingest/artifact_readers.py`. Each reader has a name, a version and a probe. Its `parse_revision` is `digest_id({reader, reader_version, declaration_sha256, ARTIFACT_PROJECTION_REVISION})`, the same recipe as `projection.parse_revision`. Message exhibits keep the existing `parse_revision()` exactly, so every existing MessageRef and snapshot_id is unchanged.

| Reader | What it covers |
| --- | --- |
| `image_png` | Stdlib IHDR probe: magic bytes, width and height. No decoding and no dependency. JPEG SOF can follow later. |
| `device_log_csv` | Adapts BT01's `read_device_log`. |
| `unsupported` | Whole locator only. Keeps the hash and size. |

**Storage.** Message exhibits stay in `case["files"]` (no compatibility break). Every non-message exhibit goes in `case["artifacts"]`: `{file_id, filename, added_at, reader, sha256, n_bytes, media_type, declaration?}`. Legacy `case["device_logs"]` entries are read as `reader=device_log_csv` (read compatibility only, no rewrite). Bytes stay at `files/<E#>.bin`, and the label space is shared through BT01's `exhibit_ids`.

**One snapshot.** `case_snapshot()` = files plus artifacts, sorted by exhibit number. A message-only case gives the same snapshot_id as today. Message routes (`load_scope`) load only message exhibits: non-message exhibits are not listed in `sources`, are not unreadable, and contribute zero events. A scope `file_id` that names a non-message exhibit is allowed and contributes nothing (not a 422). Adding an image correctly makes every pinned module stale (409), which is the existing "exhibit added" rule. BT01's `device_snapshot`/`check_pin` are replaced by `case_snapshot`.

**Invalidation and case-crossing.** One function in `apps/api/textstyle_api/case_manifest.py` resolves a ref. Every route that takes a ref uses it, in this order:
1. `case_id` mismatch → 422 `ref_other_case`, without looking the other case up.
2. Exhibit gone → 409 `source_deleted`.
3. `(file_sha256, parse_revision)` ≠ current → 409 `revision_incompatible`.
4. Bytes unreadable → 409 `source_unavailable`.
5. Locator kind not in `capabilities.locator_kinds` → 422 `locator_unsupported`.
6. Row, page, PTS or sample out of range, or polygon outside the dimensions → 404 `ref_not_found`.

The same bytes, reader version and declaration always give the same refs. A reader-version bump or declaration change gives a new `parse_revision`, so old refs fail and RP05 anchors show as stale; they are never migrated silently.

**API routes (RP01):**
- `GET /v1/cases/{id}/manifest` returns `CaseManifest` (`no-store`).
- `POST /v1/cases/{id}/artifacts/resolve {ref}` returns `{status, exhibit, artifact_id}` with metadata only.
- `POST /v1/cases/{id}/exhibits` (multipart plus an optional reader and declaration) is the single-file add for non-message files. RP02 wraps it. The audit event is `case_file_added` with `reader` and `artifact_kind`.

**Mappings.**
- `MessageRef` ⇔ `ArtifactRef(locator=MessageLocator)`, lossless, tested both ways. MessageRef stays the wire type of every message route and export.
- `DeviceRecordRef` ⇔ `RecordLocator(record_index, source_line=source_row, native_record_id, native_time)`.
- Location points (RP08) are records with a location capability, not a locator kind. Specialist analysis keeps `AnalysisResult`, and RP-era results put ArtifactRefs in their payload.

**RP01 tests** (`tests/w1_g_api/test_artifact_manifest.py`, `tests/test_artifact_schemas.py`):
- Reopening on a fresh app gives identical refs and manifest.
- Changed bytes or a changed declaration give `revision_incompatible`.
- A foreign case gives `ref_other_case`; the fixture `other-case` reuses labels.
- An out-of-range polygon is refused.
- An unsupported file keeps its hash.
- The snapshot_id of message-only cases is unchanged (pinned against today's value).
- Message modules are not `partial` when an image is present.
- The BT01 ref round-trips.
- No text appears in logs.

**Fixture:** `tests/fixtures/synthetic_only/harbour_mixed/`, generated by `scripts/make_harbour_mixed.py` and byte-checked like the others:
- `E7-gate-camera.png`: deterministic zlib-built PNG, 320×240.
- `E8-door-controller.csv`: a device log with a missing time, an unreadable time and a duplicate native id.
- `E9-unknown.bin`: unsupported.
- `expected.json`.

`harbour_demo` (E1–E6) stays pinned and untouched. `seed_demo_case.py` gets `--mixed`.

## 2. RP02: durable intake queue

**Layout** (inside the case directory, so it is deleted and expired with the case):

```
<case>/intake/<batch_id>/batch.json       # atomic rewrite after every transition (under CaseStore lock)
<case>/intake/<batch_id>/<item_id>.part   # receiving
<case>/intake/<batch_id>/<item_id>.bin    # stored, digest-verified, read-only (0400)
```

**Batch request:** `POST /intake/batches {items:[{client_name, size, sha256?, reader_hint?}]}`. Limits:
- At most 100 items and at most the case's remaining exhibit capacity.
- At most 3 open batches per case.
- Total declared bytes at most 200 MiB (setting).
- Per item: `max_file_bytes` for chat and text. New `max_artifact_bytes` (default 25 MiB) for image, PDF and media. Body-limit middleware is set per route.

**Item states and transitions:**
```
pending_upload → receiving → stored → probing → {needs_mapping | needs_declaration | ready}
ready → committing → committed(E#)
any pre-commit → failed(reason) | duplicate(of) | cancelled
```
- **Failure reasons** (fixed codes): `too_large`, `digest_mismatch`, `unreadable`, `not_utf8`, `invalid_json`, `type_mismatch_refused`, `label_unavailable`, `case_full`.
- **Unsupported types** are not failures. They become `ready` with reader `unsupported` and commit as exhibits, so no file is silently dropped.
- **Malformed input** of a recognised type becomes `failed:unreadable`, with bytes kept in staging. Retry is possible after a mapping or declaration, or the item can be committed as `unsupported`.
- **Batch states:** `open → processing → complete | complete_with_errors | cancelled | abandoned` (24 h idle → staging purged, audited).

**Upload and digests.** Upload is `PUT /intake/batches/{b}/items/{i}/content`, one file per request, streamed to `.part`, with SHA-256 computed while streaming. The browser sends `sha256` from WebCrypto. A mismatch with the client digest or the declared size gives `failed:digest_mismatch`. The type comes from magic bytes (PNG, JPEG, PDF), then the existing `refine_format`. If the extension disagrees, the item is flagged `type_mismatch` and the magic bytes are trusted.

**Commit and originals.** Commit is two-phase and idempotent:
1. Write intent `committing{E#}` to batch.json.
2. Link or copy `.bin` to `files/E#.bin` with `O_CREAT|O_EXCL`. An existing target refuses: a new `_write_new` helper in cases.py. This is the guarantee that originals are never overwritten.
3. Write case.json.
4. Audit `case_file_added` (plus `intake_batch_id`, `intake_item_id`).
5. Mark the item `committed`.

If the audit fails, roll back as `add_file` does today.

**Restart.** `IntakeRunner.recover()` runs at app start and lazily on case access:
- `receiving` → delete `.part`, back to `pending_upload`. Resume means the client re-sends only that item; a GET of the batch shows what is missing.
- `probing` → `stored` (deterministic re-run).
- `stored` → re-hash; a mismatch gives `failed:digest_mismatch`.
- `committing` → if `E#.bin` matches the hash and case.json has the entry, finish as `committed`. If the bin exists but the entry does not, finish the commit. If the bin is missing, go back to `ready`.

The runner is one worker thread per app, processing items sequentially by `step()`. Tests drive `step()` directly and recreate the app over the same `cases_dir` to simulate a kill. A `slow` test SIGKILLs a uvicorn subprocess halfway.

**Duplicates.** The same SHA as an existing exhibit (files or artifacts) or as an earlier item gives `duplicate{of: "E3" | item_id}`. It is not committed unless the examiner chooses "Add as separate exhibit", which is audited.

**Collisions.** A display-name collision (same `client_name`, different bytes) commits both and flags `name_collision:[…]`. Filenames are never used in paths. Labels are assigned only at commit, under the lock, as the next free label. A requested label that is taken gives `needs_label`.

**Cancel.** Pending, stored and ready items become `cancelled` and their staging is removed. An item mid-probe checks the cancel flag before commit. Committed exhibits remain (use the normal delete).

**Audit events:** `intake_batch_opened`, `intake_item_stored` (sha, bytes, detected type), `intake_item_failed` (code), `intake_item_duplicate`, `intake_batch_cancelled`, `intake_batch_abandoned`. No names or values. The client name is kept in batch.json only, like `filename`.

**Wire types:** `transport_intake.py` with `IntakeBatchOut` and `IntakeItemOut`. Intake state is API transport, not a shared contract.

## 3. RP03: Evidence tab becomes the artifact table

**Decision:** the **Evidence tab generalizes**. The tab id stays `evidence` and the label stays "Evidence"; there is no new tab. `/evidence/events` and `/evidence/message-view` stay byte-compatible, because Timeline, Reuse, Communications, Writing features, Style change and export depend on them.

**Route:** `GET /v1/cases/{id}/artifacts`.
- **Parameters:** the same scope parameters as events (`file_id*`, `account_ref*`, `start`, `end`, `undated`, `snapshot_id`, `limit≤200`, `cursor`), plus `kind*` (ArtifactKind) and `has*`/`lacks*` (FieldCapability names).
- **Scope:** `ArtifactScope{base: EvidenceScope, kinds, has, lacks}` with its own digest (`EvidenceScope` is not touched).
- **Response:** `ArtifactsPage{snapshot, scope, sources: [ArtifactSourceStatus], rows: [ArtifactRow], n_in_scope, next_cursor, facets, coverage: AnalysisResult(feature="artifact_coverage", observed_fact)}`.
- **Rows:** `ArtifactRow{ref: ArtifactRef, artifact_id, kind, timestamp: Timestamp, account?: AccountRef, account_label?, native_id?, native_id_status: unique|duplicate|absent, missing: tuple[field names], dimensions?, event: EvidenceEvent | None}`. For messages, `event` is exactly the events-route object. A test checks that the message rows of `/artifacts` equal `/evidence/events` in order and content.
- **Order:** undated last, then UTC, then exhibit number, then locator ordinal. Images and records with no time are kept in the undated group.
- **Cursor:** reuses `_encode_cursor`, `cursor_position` and `check_availability` (bound to snapshot, ArtifactScope digest and availability).
- **Facets** are computed over the whole scope, not the page:
  - `n_exhibits`, `n_rows`;
  - per kind (computed with the kind filter removed, so the counts stay visible);
  - per exhibit;
  - per time status;
  - `missing{field: count}` and `unsupported{field: count}`.
- **Projection cache:** reuse the Phase 02 projection cache pattern (metadata only, re-hash on hit).

**Native detail and audited content.** `components/cases/ArtifactDetail.tsx` has one renderer per kind:
- **Message:** the existing `EvidenceDetail` with "Open message", unchanged.
- **Record:** metadata (native time as written, native id, source line, time status). Declared label or cell values are content and come only through the audited view.
- **Image:** dimensions and hash. "Show image" calls `POST /artifacts/content {ref}`. It audits `content_viewed kind=artifact_image` before returning bytes, sends `no-store`, `nosniff` and `CSP: sandbox`, and is allowlisted to PNG/JPEG. The browser shows it through an object URL that is dropped on reselect. Regions are drawn as SVG with `viewBox` = original pixels, so a polygon maps exactly.
- **Unsupported:** hash, size, detected type and the reason.

`POST /artifacts/view {ref}` is the audited text and metadata view for records. Message refs are delegated to the existing message-view.

**Source pivot.** "Show in source" keeps the shared scope and sets `f=<file>` with the row selected. "In Timeline / Communications" (messages) uses `messageParam`. A detail ref outside the current scope shows "Outside the current filters · Clear filters". The table, detail and pivot read one `loc.scope` plus `x`, which is the acceptance condition "same filters govern all three".

**URL and sidebar.**
- New shared key `k` (kinds, pattern `^(message|record|image|document|video|audio|unsupported)(,…){0,6}$`) and module key `x` (`^E\d{1,4}\.[0-9a-f]{32}\.(m\d{1,7}|r\d{1,7}|p\d{1,5}|i|v\d{1,2}\.-?\d{1,15}|a\d{1,2}\.\d{1,12}-\d{1,12})$`). `m` is kept for messages, so old links still work.
- Message-only modules, when `k` excludes `message`, show "This view reads messages; the type filter excludes them", never wrong counts.
- `ScopeSidebar` gets an "Evidence types" facet section with counts. Exhibit rows show non-message exhibits ("PNG image 320×240", "Device log · 41 records", "Unsupported"), read from the manifest that `CaseView` loads into `Workspace.manifest`.

**Shared table component:** `ArtifactTable.tsx`. It takes a `columns` prop (array of column descriptors) and an optional `selection` model, so RP04 and RP05 add columns and a toolbar from their own files. It keeps the roving tabindex, the `data-ref="E1:3"` attribute for messages (existing specs) and `aria-selected`.

## 4. RP04: indexed case search

**Index technology:** per-case SQLite FTS5 at `<case>/index/search.sqlite` (dir 0700, file 0600, WAL, `PRAGMA secure_delete=ON`).
- Two **contentless** tables (`content=''`, `contentless_delete=1`): `w` (unicode61, `remove_diacritics 0`) for terms, phrases and Boolean queries, and `g` (trigram) for patterns.
- `docs(rowid, artifact_id, file_id, file_sha256, parse_revision, field, match_source, derivative_id)`.
- `sources(file_id, sha, parse_revision, derivative_id, index_revision)`.

**Retention.** The index lives inside the case directory, so `_remove`/`purge_expired` delete it with no extra code. A test checks the file is gone after delete and after expiry.

**Revisions.**
- Every query first compares `sources` with the manifest. Stale or missing sources are re-indexed (bounded by the case limits) and reported per source as `indexed | reindexed | unavailable`.
- Exhibit delete and derivative revoke delete their rows right away (contentless delete, then `secure_delete` and `wal_checkpoint(TRUNCATE)`).
- `INDEX_REVISION` bump means a full rebuild.
- Optional build at intake commit (RP02 hook) to warm the index.

**Text exposure.**
- The index file holds tokens derived from case content and stays inside case storage, under the same local, retention and permission rules as the original bytes. Nothing derived leaves it.
- Results carry metadata, `field`, `match_source` (`original:text` | `original:field:<name>` | `derivative:text_ocr`), and spans as UTF-16 offsets against `view_sha256`, or a polygon for OCR words. They never carry snippets.
- Context is shown only through the audited view (`content_viewed kind=search_context`, plus `n_shown`).
- Search is POST only (see section 0). Queries are never logged.
- The audit records `search_run{search_id, query_sha256, query_length, n_hits}`.

**Grammar.** A hand-written parser; user text is never passed to MATCH.
```
or := and ("OR" and)* ; and := unary ("AND"? unary)* ; unary := "NOT" atom | atom
atom := term | "\"phrase\"" | "(" or ")" | field ":" atom | "~" glob
```
- **Limits:** query ≤ 500 characters, ≤ 32 leaves, depth ≤ 4, phrase ≤ 12 tokens, no pure-negative query.
- **Fields:** an allowlist of field names from the manifest's capabilities.
- **Glob:** `*` and `?` only, ≤ 4 wildcards, ≥ 3 contiguous literal characters (needed for trigram). The trigram index gives candidates, which are verified with a linear-time non-backtracking glob matcher. Regex is refused.
- **Compilation:** every token becomes a double-quoted FTS5 string with quotes escaped.
- **Errors:** 400 `invalid_query` / `pattern_refused` with position and code only; the query is never echoed. Other refusals: 404 for expired or deleted cases, 422 `search_other_case` for a `search_id` from another case.

**Search runs and breadcrumbs.**
- Each run is stored as `search_runs(search_id = digest{query, scope, facets, sort, snapshot_id, index_revision})` in `search.sqlite`, the last 200 kept.
- `DiscoveryBreadcrumb{search_id, query (case storage only), scope, facets, sort, snapshot_id, index_revision, rank}` is stored there too. RP05 attaches it to a bookmark or note, and RP09 exports it.
- The URL holds `s=<search_id>` only. Reload calls `GET /search/runs/{id}`. Saved queries are `sq=<id>`: examiner text kept in case storage and audited as a hash, like notes.

**Facets:** counts by kind × match_source and by exhibit and field, plus `n_hits` and `n_artifacts_hit`.

**Scope reuse.** The search request takes the shared scope (`f`, `a`, dates, `k`). The hit set feeds the artifact route (`search_id=` filter), so the Evidence table becomes the result list with a "Hits" column (field, source, span count). Other modules show "Search applies to Evidence" until RP11.

**OCR derivative provenance.** There is no OCR engine, so RP04 implements the derivative store:
- `POST /artifacts/derivatives` uploads a sidecar JSON (`{source ref, method, engine, engine_version, words:[{text, polygon}]}`).
- Then `…/approve` (audited) and `…/revoke` (audited, removes it from the index).
- Only approved derivatives are indexed. Hits carry `derivative{id, method, engine, engine_version, approved_seq}` and map to `ImageLocator(region)`.

**Committed-file rule (CLAUDE.md rule 4).** Planted terms live only in `tests/fixtures/synthetic_only/harbour_mixed/` (a sidecar `E7-ocr.json`, an E8 record label, and a new small E10 chat). The oracle is `search_expected.json`. **Tests and specs read the terms from the fixture and never embed them literally.** A test greps caplog, the audit file and responses for every planted term.

**UI.**
- `CaseSearchBar.tsx` is a global search input in the case header (above the tabs, visible on every tab). It has a saved-query menu and a syntax help popover. Enter goes to `#evidence?s=…`.
- `SearchFacets.tsx` adds a "Search" section to the sidebar.

## 5. RP05: review state and annotations

**Storage:** `<case>/review/review.sqlite` (0600, WAL; examiner records, not derived, deleted with the case). Tables:

| Table | Columns |
| --- | --- |
| `items` | `artifact_id` PK, `ref_json`, `state`, `rev`, `updated_at` |
| `tags` | `artifact_id`, `tag_cf` (casefolded), `tag`, `tag_id` = digest |
| `bookmarks` | `artifact_id`, `breadcrumb_json?` |
| `notes` | `note_id`, `anchor_json`, `body`, `rev`, `created`, `updated`, `deleted` |
| `ops` | `op_id`, `action`, `selection_sha256`, `artifact_ids_json`, `n_req`, `n_applied`, `n_conflict`, `at` |

- **Review states:** `reviewed`, `needs_follow_up`, `not_relevant`. A missing row means `unreviewed`.
- **Note anchors:** `ArtifactRef` (region polygon or page), plus an optional `span{view_sha256, start, end}` for message text.
- **File tags** stay in case.json (F10) and **case notes** keep `notes_revision`. Neither is migrated.
- **Shared contract:** `ReviewAnchor` lives in `schemas/artifacts.py`, because RP09 and RP10 consume it. RP01 adds it.

**Concurrency and bulk.**
- Every mutation carries `expected_rev` per item, or 0 for new items.
- `POST /review/bulk {action, items:[{ref, expected_rev}] ≤ 500 | range:{anchor_id, focus_id, scope, search_id?, snapshot_id} ≤ 5000}`.
- Inside one SQLite transaction: valid items are applied; stale items are `conflict(current_rev)`; `revision_incompatible` and `not_found` are listed per item.
- The audit `review_bulk_applied{op_id, action, selection_sha256, n_*, tag_sha256?}` is written before COMMIT; a failure means ROLLBACK and 500.
- Single edits use the same path with one item. A stale single update gives 409 `review_conflict`.
- Notes get the `_check_notes_base`-style 409. Tag cleaning reuses `_clean_tags`.

**Server-resolved ranges.** A Shift-range across unloaded pages is resolved on the server by position in the pinned snapshot and ArtifactScope order. The response returns the resolved ids and `op_id`. `GET /review/ops/{op_id}` reopens the exact selection, and the URL key `op=`. `GET /review/history?artifact_id=` merges `ops` with audit entries.

**Original bytes untouched.** Review is not part of the snapshot. A test hashes `files/` and the manifest before and after a bulk operation. Anchors whose revision is gone are listed as "stale anchor" and resolved by the RP01 function.

**UI on the shared table.**
- A checkbox column is added through `columns`, with `useRangeSelection.ts` handling click, Shift-click, Space and Shift+Arrow.
- `ReviewToolbar.tsx` sticks above the table when anything is selected: "N selected · Reviewed · Follow-up · Not relevant · Tag… · Bookmark · Clear", with partial-failure feedback in a live region.
- The detail pane has a "Review" section: state, tags, bookmark, notes with anchors, and "Note on this region/span".
- The sidebar has `ReviewFacets.tsx` with state counters, bookmarked and tag filters. URL keys: `rv`, `bm=1`, `tg=<tag_id>` (a digest, never the label text), `op`.
- **Shortcuts:** `r` reviewed, `u` follow-up, `x` not relevant, `b` bookmark, `t` tag, `n` note, `]`/`[` next and previous unreviewed, `?` help. They are inactive in inputs, and every action also has a toolbar button.

## 6. Parallel lanes and file ownership

**Ordering:** RP01 (and BT01 rebases onto it) → RP02 ∥ RP03 → RP04 ∥ RP05.

**Generated files** (`apps/api/openapi.json`, `apps/web/lib/api/schema.d.ts`) are never hand-merged. Whoever merges second rebases and regenerates.

| Lane | Owns (create or edit freely) | Shared edits allowed (exact scope) |
| --- | --- | --- |
| RP01 | `schemas/artifacts.py`, `schemas/__init__.py`, `ingest/artifact_readers.py`, `api/case_manifest.py`, `api/transport_artifacts.py` (manifest wire), `scripts/make_harbour_mixed.py`, `fixtures/synthetic_only/harbour_mixed/*` (except `search_expected.json`), tests listed above, `docs/notes/RP01.md` | `cases.py`: `artifacts` storage, `exhibit_ids`, `_write_new`, delete covers artifacts, `_CASE_EVENTS` plus **all RP02/RP04/RP05 audit event names and `CaseEvent` fields reserved now**. `evidence_events.py`: `case_snapshot`/`load_scope` only. `app.py`: one import. `seed_demo_case.py`: `--mixed`. `client.ts`: `export` on `request`. BT01 `device_logs.py`: swap `device_snapshot` for `case_snapshot` (coordinate with the BT01 owner; if BT01 merges first, RP01 does it, otherwise BT01 rebases). |
| RP02 | `api/intake.py`, `api/transport_intake.py`, `web/components/cases/IntakeQueue.tsx`, `intake.module.css`, `web/lib/api/intake.ts`, `AddExhibit.tsx`, `tests/w1_g_api/test_intake*.py`, `e2e/case-intake.spec.ts` | `settings.py`: `max_artifact_bytes`, batch limits. `body_limit.py`: per-route limit. `app.py`: one import and `recover()` at startup. `ScopeSidebar.tsx`: the existing `add` slot only, no layout edits. |
| RP03 | `api/artifacts_routes.py`, `transport_artifacts.py` (pages and facets), `web/components/cases/ArtifactTable.tsx`, `ArtifactDetail.tsx`, `ImageView.tsx`, `RecordView.tsx`, `EvidencePanel.tsx`, `EvidenceDetail.tsx`, `ScopeSidebar.tsx`, `workspace.ts`, `lib/caseScope.ts`, `lib/evidenceView.ts`, `web/lib/api/artifacts.ts`, `e2e/case-artifacts.spec.ts`, `case-evidence.spec.ts` (selector updates) | `CaseView.tsx`: manifest load into the workspace. `caseScope.ts`: also lands the reserved keys `s`, `sq`, `rv`, `bm`, `tg`, `op` with the patterns above, so RP04 and RP05 never touch it. `ScopeSidebar` exposes a `sections` slot. `ArtifactsPage` gets `search: SearchFacets \| None` and `review: ReviewFacets \| None`, typed as `dict \| None` placeholders replaced by RP04 and RP05. |
| RP04 | `api/search.py`, `api/search_index.py` (or `packages/core/textstyle_core/search/{grammar,glob,index}.py` for the pure parts), `api/derivatives.py`, `transport_search.py`, `web/components/cases/CaseSearchBar.tsx`, `SearchFacets.tsx`, `searchColumns.tsx`, `web/lib/api/search.ts`, `fixtures/.../harbour_mixed/search_expected.json`, `E7-ocr.json`, `E10-*.json`, tests, `e2e/case-search.spec.ts` | `artifacts_routes.py`: the `search_id` filter, one block. `cases.py` `delete_file`: one index-drop call. `CaseView.tsx`: one line for `<CaseSearchBar/>`. `EvidencePanel.tsx`: add `searchColumns`. `ScopeSidebar` `sections`: one line. |
| RP05 | `api/review.py`, `transport_review.py`, `web/components/cases/ReviewToolbar.tsx`, `ReviewFacets.tsx`, `ReviewDetail.tsx`, `useRangeSelection.ts`, `reviewColumns.tsx`, `web/lib/api/review.ts`, tests, `e2e/case-review.spec.ts` | `artifacts_routes.py`: the review-filter block. `ArtifactDetail.tsx`: one `<ReviewDetail/>` mount. `EvidencePanel.tsx`: the toolbar and `reviewColumns`. `ScopeSidebar` `sections`: one line. |

- **Conflict spots for RP04 and RP05** are the one-line blocks in `artifacts_routes.py`, `EvidencePanel.tsx` and `ScopeSidebar.tsx`. The second lane to merge resolves them.
- **Contract changes** after RP01 (any edit to `schemas/*.py`) are not made in-lane. Stop and report to the RP01 owner, per CLAUDE.md.
- **Every lane:** `make check`, its API tests, `docs/notes/RPxx.md`, and regenerated OpenAPI and TypeScript.
- **Regression run every lane must pass:** `e2e/case-workspace.spec.ts case-evidence.spec.ts case-export.spec.ts case-timeline.spec.ts` plus `tests/w1_g_api/test_harbour_demo.py test_evidence_foundation.py test_case_export.py`.

## 7. Playwright acceptance

Live API, synthetic data only, terms read from the fixtures.

- **RP01** (`case-artifacts-manifest.spec.ts`, small; RP01 is mainly API): seed the mixed case, then:
  - Timeline and Evidence for E1–E6 are unchanged and not `partial`, and the sidebar shows no unreadable sources.
  - Adding E7 through the API makes a pinned module stale; "Read the current exhibits" recovers.
- **RP02** (`case-intake.spec.ts`):
  1. Drop 6 files: PNG, device CSV, a duplicate of E1, a malformed JSON, two files with the same name and different bytes.
  2. Check the per-row type, digest prefix and state; the duplicate shows `duplicate of E1`, the name collision is flagged, and the malformed file reads `failed: invalid JSON` with Retry.
  3. Kill: restart the API process halfway (the helper in `liveApi.ts`), reload, and the queue resumes. A missing upload asks for that file only.
  4. Committed exhibits open in Evidence while the bad item is still failed.
  5. Cancel the remaining batch; the history shows intake events with no names.
- **RP03** (`case-artifacts.spec.ts`):
  1. Tick the kinds Image and Record in the sidebar; the counts match `expected.json`.
  2. Page with "Show more", reload: same rows, same totals, the `x=` selection restored without a content fetch.
  3. The undated group contains the E8 missing-time rows and E7.
  4. The missing and unsupported field counts tile.
  5. Show the image (audited, the history has `artifact_image`) and check the SVG region overlay.
  6. "Show in source" keeps `from`/`to`/`a`; a ref outside scope shows the clear-filters note.
  7. Message rows are still identical to before.
  8. Keyboard: arrows and Enter.
- **RP04** (`case-search.spec.ts`):
  1. The header search runs a phrase from `search_expected.json`; the exact result set and spans match, with hits across E10 (original:text), E8 (original:field) and E7 (derivative:text_ocr, provenance label, region highlighted).
  2. Boolean and NOT; a glob within bounds.
  3. A pathological pattern is refused with a positional message and no echo.
  4. Save the query, reload with `s=`, the breadcrumb is shown.
  5. Revoke the OCR derivative: its hit disappears.
  6. A second case's `search_id` in the URL is refused.
  7. No query text in the URL, storage or history.
- **RP05** (`case-review.spec.ts`):
  1. Click row 3, Shift-click row 40 (across "Show more"), mark Reviewed. The toolbar reports 38 applied.
  2. Reopen the op (`op=`): same selection. The history shows the op.
  3. In a second page context, change one item; a bulk edit from the stale tab reports 1 conflict and the rest applied.
  4. Add a note anchored to an E7 region and a bookmark with a breadcrumb from search.
  5. Keyboard-only path: Space, Shift+Arrow, `r`, `]`, `?`.
  6. Exhibit hashes in the manifest are unchanged.

**Integrated demo** (`e2e/harbour-review-demo.spec.ts`; seed: harbour_demo E1–E6 plus harbour_mixed E7 PNG, E8 door CSV, E9 unsupported, E10 chat, E7 OCR sidecar):
1. Open the case and intake E7–E10 through the queue, including one deliberately bad file.
2. In the header search, find the planted phrase. The Evidence table filters to hits across message, record and OCR, with facet counts by type and source.
3. Open the E10 hit (audited text with the span marked).
4. Pivot to the E7 image hit: the region on the image, with OCR provenance shown.
5. Open the E8 door record with its native time as written.
6. Pivot to Timeline with the same scope and back.
7. Shift-select the supporting rows, mark Reviewed, bookmark them (the breadcrumb is kept), and add a note on the image region.
8. Reload: everything restored from URL ids.
9. The case history lists intake, views, search (as a hash) and review ops, with no text.
10. Delete the case: the index and review DB are gone.

## Critical files for implementation

- /Users/samduffy/Ryuzaki (origin/main) packages/core/textstyle_core/schemas/evidence.py: the hashed contracts; do not add fields.
- origin/main apps/api/textstyle_api/evidence_events.py: `case_snapshot`, `load_scope`, cursor helpers to reuse.
- origin/main apps/api/textstyle_api/cases.py: storage layout, `add_file`, `_write_atomic`, `_CASE_EVENTS`, `record_view`, `delete_file`.
- origin/main apps/web/components/cases/EvidencePanel.tsx, ScopeSidebar.tsx, workspace.ts, apps/web/lib/caseScope.ts: the shared table, sidebar, URL keys and `useLoad`.
- /Users/samduffy/Ryuzaki/.claude/worktrees/agent-ace4c7003a47d4c3c/packages/core/textstyle_core/schemas/clocks.py and apps/api/textstyle_api/device_logs.py: BT01's `DeviceRecordRef` and the separate snapshot RP01 must absorb.
