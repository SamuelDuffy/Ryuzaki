# LOWLEVEL: read-only SQLite inspection (experimental)

Wave 4 lane (competitor gap: Belkasoft X, Physical Analyzer low-level views). Branch
`sqlite-inspection`. Everything here is EXPERIMENTAL and labelled so in the API payload and the UI.

## What was built

- **Byte parser** `packages/core/ryuzaki_core/ingest/sqlite_pages.py` (version `sqlite-pages-1`).
  It follows the published SQLite file format: the 100-byte header, b-tree pages (table and index,
  interior and leaf), cells, the local/overflow payload split and overflow chains, record headers
  (storage classes only), `sqlite_master`, the freelist (trunks and leaves), freeblocks and the
  unallocated gap of each b-tree page, and the WAL (header, frames, salts, cumulative checksums in
  either byte order). It never imports `sqlite3` (a test checks the AST) and runs no SQL from the
  evidence. Every chain is bounded and every offset bounds-checked; a damaged page is listed as
  unreadable. 300 random-damage runs raise nothing but the fixed `SqliteFormatError`.
- **Two states.** The main file alone, and the main file overlaid with the latest committed frame of
  each page (what a SQLite reader sees). Rows are compared by table and rowid:
  `allocated`, `changed_in_wal`, `added_in_wal`, `absent_after_commit`.
- **Contract** (new module): `schemas/sqlite_inspect.py` (`SqliteInspectPayload`,
  `SqliteInspectResult`, `CaseSqliteInspectResponse`, `SqlitePageView`). No existing schema edited.
- **Routes** (`apps/api/ryuzaki_api/sqlite_inspect.py`, one import line in `app.py`):
  - `POST /v1/cases/{case_id}/exhibits/{file_id}/sqlite-inspect {snapshot_id?, wal_file_id?}`:
    a `sqlite_inspection` AnalysisResult (`observed_fact`, payload `experimental`), `no-store`,
    snapshot-bound, scope = the database exhibit plus the named WAL. Metadata only: rows carry
    storage classes, a length and a 16-hex digest, never values. Status `partial` with reasons
    `pages_unreadable`, `freelist_damaged`, `wal_unusable`, `list_truncated`.
  - `POST /v1/cases/{case_id}/exhibits/{file_id}/sqlite-page {source: db|wal, page | frame, wal_file_id?}`:
    one page's bytes (hex) and its region map (header, cell pointers, each cell with its rowid,
    freeblocks, gaps, trunk header, overflow pointer). Recorded as `content_viewed`
    (kind `sqlite_page`, file id, hash, page, frame; no bytes) before it is returned; 500 and no
    bytes if the audit trail can't be written.
  - Codes: 404 `exhibit_not_found` / `page_not_found` / `frame_not_found`, 409
    `source_unavailable` / `snapshot_changed`, 422 `not_sqlite` / `unreadable_header` /
    `wal_is_database` / `wal_required` / `page_required` / `frame_required`.
- **UI**: an "Inspect" section (EXPERIMENTAL tag) inside the existing artifact detail pane, shown for
  unsupported exhibits whose name ends `.db`, `.db3`, `.sqlite`, `.sqlite3` or `.sqlitedb`
  (`components/cases/SqliteInspect.tsx`, `SqlitePageBytes.tsx`, one hook in `ArtifactDetail.tsx`).
  A "WAL file" select (proposed from `<name>-wal`, changeable), then labelled tables: Schema, Rows
  with byte offsets (table and state filters), WAL frames, Unallocated space, Freelist pages, Pages.
  Every row has a "Hex" button that opens the page bytes with the cell, freeblock or gap
  highlighted. No new tab.

## Decisions

- **Verified copy, not SQLite.** The bytes are read from the case store and checked against the
  SHA-256 kept when the exhibit was added (409 otherwise); the parser works on that in-memory copy.
  The result records `file_sha256` of the database and the WAL, the parser version and
  `sql_executed: false`.
- **Status words are only what the format proves.** Freeblocks and non-zero gaps are
  `unallocated_status_unknown` ("Unallocated, status unknown"); freelist pages are
  `possible_remnants`, offsets and a non-zero byte count only. Nothing is ever called "deleted" or
  "recovered": the closest statement is `absent_after_commit` (the main file has the rowid; the
  table's b-tree in the latest committed WAL state does not), with the frame that now carries the
  row's old page. The deleted fixture row (rowid 3) appears only as a freeblock.
- **WAL frame states** follow SQLite's reader: `committed`, `after_last_commit` (valid but no
  commit follows; SQLite ignores it), `salt_mismatch` (an earlier WAL generation),
  `checksum_invalid`, `after_invalid` (SQLite stops at the first invalid frame). `current` marks the
  frame a reader sees for its page; `compare` says whether the frame's page differs from the main
  file's.
- **The WAL is the examiner's choice.** The file format does not link a WAL to its database, so the
  API takes `wal_file_id` and never guesses; the UI only pre-selects `<name>-wal`. A WAL of another
  page size, or with a bad header checksum, is reported and not used.
- **Schema SQL is shown** (structure, not message content). Row values only appear inside the
  audited hex view.
- **Observation class `observed_fact`**: offsets and states are read from the bytes, nothing is
  estimated.
- **ER07 review sessions**: both routes are refused while a blinded review session is active
  (they read the whole exhibit, not the session view), like BT02 video timing.
- Lists are capped at 2000 entries each, with full counts and truncation flags.

## Fixtures and tests

- `scripts/make_sqlite_inspect.py` writes `tests/fixtures/synthetic_only/sqlite_inspect/`
  (`harbour-chat.db`, 8 pages of 512 bytes; `harbour-chat.db-wal`, 4 frames) byte by byte, so every
  offset in `expected.json` is where the writer put the bytes. It shares no code with the parser.
  It then opens temporary copies with the real `sqlite3` library: `integrity_check` is `ok` and the
  rows read back match, with and without the WAL. Content: an interior table page, an overflow
  row, a freed row left as a freeblock, a freelist trunk and leaf (with an old page image), two
  committed uncheckpointed frames (row added, row changed, row removed), an uncommitted frame and a
  stale-salt frame. All text is synthetic.
- `tests/lowlevel_sqlite/test_sqlite_pages.py` (12): pinned bytes; no `sqlite3` import; header,
  roles; exact cell, freeblock, freelist, frame and WAL-cell offsets (also cross-checked from the
  raw bytes); row states; region map; damaged inputs; random damage; and a differential test on a
  database the real library wrote in a temp dir (multi-level table, index, overflow, deletes,
  uncheckpointed WAL) where the parser's main and current rowid sets equal the library's.
- `tests/w1_g_api/test_sqlite_inspect_api.py` (6): inspection with and without WAL, metadata only
  (no row text in the response, the audit trail or logs), snapshot and format errors, unusable WAL,
  audited page view with exact bytes and regions.
- `apps/web/e2e/case-sqlite-inspect.spec.ts` (2, live API): offsets and states from the oracle in
  the tables, Hex highlights the oracle's cell and freeblock range, filters, no sideways scroll at
  1280 px, no new tab; no-WAL run; the `-wal` exhibit gets no Inspect section.

## Known limits

- Rows are listed for rowid tables only. WITHOUT ROWID tables and indexes are walked for page
  ownership, not listed as rows.
- Values are never decoded in the inspection; reading them means opening the audited hex view.
- No carving: freeblocks, gaps and freelist pages are located, not parsed into candidate records.
- The comparison is main file versus latest committed state; intermediate commits are not each
  diffed (a row changed twice shows its final state; the frame list shows every frame).
- The freelist is read from the main file only (a WAL that rewrites page 1 or the trunk is not
  re-walked for the freelist). Pointer-map pages (auto-vacuum) are listed as "Not reached".
- No rollback-journal (`-journal`) support and no `-shm` reading (the WAL index is rebuilt from the
  WAL itself, as SQLite does on recovery).
- The UI offers Inspect by file name; the API checks the SQLite header and returns `not_sqlite`
  otherwise. Exhibits are capped by the existing 25 MiB artifact limit; the parser holds the whole
  file in memory.
- Pages show 16 bytes per line; a 64 KiB page is 4096 lines in a scrolling box.

## New visual pattern

The page byte view (hex dump with an offset column, ASCII column and a tinted highlight) is new.
Before: the detail pane of a `.db` exhibit showed only Type, Bytes, SHA-256 and "No reader
supports this file". After: screenshots `lowlevel-sqlite-inspect.png` and `lowlevel-sqlite-hex.png`
from the e2e run (`CASE_SHOTS`); they were shared with the owner in the lane report, not committed.
