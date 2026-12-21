# W7 gap 6: Windows and Apple exported artifacts (experimental)

Wave 7 row "6 · Windows and Apple exported artifacts" (LE07/LE05). Branch `w7-artifacts`.
Everything here is EXPERIMENTAL and labelled that way in the payload and the UI.

## What was built

- **Three read-only byte parsers**, one format each, in `packages/core/ryuzaki_core/ingest/`:
  - `plist_parse.py` (`plist-parse-1`): Apple property lists. Binary `bplist00` (trailer, offset
    table, every object type including length continuation, 16-byte ints, UIDs, UTF-16BE
    strings) and XML (expat directly, so each element keeps its byte offset). In XML, entity
    declarations and external entities are refused and never expanded. Only UTF-8 is read;
    anything else gets `unsupported_encoding`.
  - `regf_parse.py` (`regf-parse-1`): one exported primary registry hive (`regf`). It reads the
    base block (checksum, sequence numbers, last-written FILETIME), hive bins and cells, then the
    `nk`, `lf`/`lh`/`li`/`ri` and `vk` records and `db` big data. Unallocated cells are listed by
    offset and signature with status "unallocated, status unknown".
  - `mft_parse.py` (`mft-parse-1`): a separately documented NTFS `$MFT` export (raw entries, as
    forensic tools export the `$MFT` file). It applies fixups to a private copy of each entry,
    reads entry headers and attribute headers, `$STANDARD_INFORMATION` and `$FILE_NAME` times
    (kept as separate sets), the `$FILE_NAME` parent, namespace and name, and `$DATA` residency
    and sizes.
  - `exported_common.py` holds the shared entry and error builder, FILETIME/Apple conversion and
    work budget. `exported_artifacts.py` picks the format from the magic bytes, never the
    filename, and computes the bounded byte window.
- **Contract** (new module, no existing schema edited): `schemas/exported_artifacts.py` with
  `ExportedArtifactPayload`, `ParsedEntry`, `RawField`, `TimeField`, `ParseIssue` and
  `ExportedArtifactBytes`.
- **Routes** (`apps/api/ryuzaki_api/exported_artifacts.py`, one import line in `app.py`):
  - `POST /v1/cases/{case_id}/exhibits/{file_id}/artifact-parse {snapshot_id?}` returns an
    `exported_artifact_parse` AnalysisResult with `observed_fact`, `no-store`, bound to the
    snapshot. Status is `partial` with reasons `parse_errors`, `budget_exhausted` or
    `list_truncated`. An unrecognised file gets 422 `unsupported_format` with a visible reason.
  - `POST /v1/cases/{case_id}/exhibits/{file_id}/artifact-bytes {entry | error | offset}` returns
    at most 4 KiB of the stored bytes around the target, plus that entry's decoded value. It is
    recorded as `content_viewed` (kind `exported_artifact_bytes`; ids, hash and offsets only)
    before anything is returned. If the audit write fails it returns 500 with no bytes.
  - ER07: both routes are refused during a review session
    (`tests/w1_g_api/test_review_sessions.py`).
- **UI**: an "Exported artifact" tool under Inspector > Examination tools (EXPERIMENTAL notice;
  Widen offered). It is shown for unsupported exhibits named `*.plist`, `*.bplist`, `*.hve`,
  `*.hiv`, `*.dat`, `SYSTEM`/`SOFTWARE`/`SAM`/`SECURITY`/`DEFAULT` or containing `MFT`. The
  tables are Header fields, Parse errors and Entries (kind filter, path search). Each entry
  shows its byte span, value location, typed value or "withheld" with byte count and digest, and
  stored times (raw value, basis, UTC). Each entry and error has a "Bytes" button that opens the
  audited hex window with the span highlighted. Registry module `exported-artifacts` (Analysis,
  experimental). No new tab.

## Decisions

- **The source is never written.** The bytes come from the case store, are checked against the
  hash taken when the exhibit was added (409 otherwise) and are passed as immutable `bytes`.
  MFT fixups are applied to a `bytearray` copy of each entry. The byte view always shows the
  stored bytes. An API test hashes and stats every stored file before and after.
- **Typed and raw values are kept side by side.** Header and record fields carry offset, width,
  value and `raw_hex` (for numbers and flags). XML scalars keep `text_as_written`. Times carry
  the stored value (FILETIME integer, plist double, XML text), a named basis
  (`windows_filetime_utc`, `apple_absolute_2001_utc`, `iso8601_utc_as_written`) and a UTC
  instant. No zone or clock correction is applied.
- **Text and data are withheld from the listing.** Only the byte count and a 16-hex digest are
  listed. The decoded value appears only in the audited byte view. Structural names are listed:
  plist keys, registry key and value names, MFT file names.
- **States are what the format marks.** MFT entries are `in_use`, `not_in_use` (flag clear),
  `bad_signature` (`BAAD`) or `unknown_signature`. All-zero entries are counted in the header and
  not listed. Nothing is called deleted or recovered.
- **Registry transaction logs are not applied.** Unequal sequence numbers are reported as
  `sequence_mismatch`, and the bytes are read as they are.
- **Parse errors are data.** Each has a fixed code, a byte offset, an optional length and its
  entry. Where the format allows, the rest of the file is still read.
- **Resource budgets.** Each parse has a 2M-step budget and a nesting limit of 256. Binary plist
  visits are capped at 10× the object count (shared objects are listed wherever they are
  referenced). Listings stop at 5000 entries and 500 errors, with full counts and flags, and a
  byte window is at most 4 KiB.

## Fixtures and tests

- `scripts/make_exported_artifacts.py` writes `tests/fixtures/synthetic_only/exported_artifacts/`
  byte by byte, without sharing parser code, and records every offset in `expected.json`.
  - Known-answer files: binary plist, XML plist, registry hive and `$MFT` export. Both plists
    are read back with `plistlib`, an independent reader.
  - Malformed files: truncated and cyclic binary plists; an XML syntax error and an entity
    declaration; a hive with a bad checksum and sequence mismatch, a broken `nk` signature, and a
    truncated bin; an MFT with a fixup mismatch and with trailing bytes.
- `tests/lowlevel_artifacts/test_exported_artifacts.py` (40 tests):
  - pinned hashes and magic detection;
  - every known-answer offset, length, value, digest, decoded value and time (raw, UTC, basis,
    offset), plus agreement with `plistlib`;
  - offsets checked against raw bytes, MFT fixups applied to the copy only, and MFT states with
    both time sets;
  - each malformed file's error codes and offsets, with the input unchanged;
  - bounded random damage, a 2^40 shared-object plist that stops at the budget, and window bounds.
- `tests/w1_g_api/test_exported_artifacts_api.py` (5 tests): each format parses with oracle
  offsets, and no text appears in the result, audit or logs. Times keep their basis. The byte view
  is audited and decoded, an error opens at its offset, and the source is never written. Error
  codes are covered.
- `apps/web/e2e/case-exported-artifacts.spec.ts` (2 tests, live API, ports 27xx):
  - plist offsets, values and time basis; text withheld until "Bytes", which shows the decoded
    value with a highlight;
  - hive value, key time basis and unallocated cell; no sideways scroll at 1280 px; no new tab;
  - MFT states and both time sets; the fixup error row opens its bytes at the oracle offset in
    entry #2.

## HANDOFF gate not met

Only synthetic known-answer fixtures have been checked. The plan's acceptance ("known-answer and
malformed export fixtures preserve bytes, locations, time basis and parse errors without writing
source changes") is met on these fixtures. LE13's independent parser comparison on real,
lawfully supplied exports (for example against libplist/plistutil, regipy or libregf, and
MFTECmd or analyzeMFT) has not been run, so the tool stays experimental.

## Known limits

- **Plist:** XML plists must be UTF-8. NSKeyedArchiver UIDs are listed as integers and not
  resolved into objects.
- **Hive:**
  - Transaction logs (`.LOG1`/`.LOG2`) are not applied.
  - Security (`sk`) and class names are not decoded.
  - Unallocated cells are located, not carved.
  - `.reg` text exports are a different format and are not read.
- **MFT:**
  - Non-resident data runs are not followed, because the volume is not part of the export.
  - `$ATTRIBUTE_LIST` children are not merged.
  - `$INDEX_ROOT` and `$I30` entries are not parsed.
  - Entry size is taken from entry 0 (1024 or 4096 bytes).
  - SI/FN time differences are shown side by side, with no timestomping interpretation.
- **XML errors:** expat reports the byte index inside a bad tag (for example just after `</`),
  not always the tag's first byte. For a refused entity, it reports the index inside the
  DOCTYPE.
- **Exhibit size:** exhibits are capped by the existing 25 MiB artifact limit, and the whole file
  is held in memory. Very large hives or MFTs list their first 5000 entries.
- **UI offer:** the section is offered by file name only. Any other file name gets no section.
  A matching name whose bytes are not a supported format gets the `unsupported_format` reason.
