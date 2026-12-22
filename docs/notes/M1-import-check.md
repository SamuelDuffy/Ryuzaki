# M1: representative export import check

Row: competitor gaps "Foundation · Representative export import" (S), demo milestone M1. Branch
`w7-import-check`.

## Format chosen: WhatsApp text export (Android, "Export chat", without media)

- **Representative.** Examiners most often receive chat evidence as a user-made chat export. WhatsApp
  is the most common one, and its text export is lawful to obtain from the device owner. It is
  already a supported reader (`import_whatsapp`, intake type "Chat (whatsapp)").
- **It exercises what M1 needs to prove.**
  - The source unit is a line, so "open the exact original at its cited row" has one unambiguous
    answer: a line range plus a byte range of the kept file.
  - Real exports carry everything the acceptance clauses ask about:
    - system notices with no sender (skipped);
    - text pasted above the first header (unknown);
    - multi-line messages;
    - media placeholders and deletion notices (parsed, but excluded from analysis);
    - zoneless device-local times, with a day order that has to be inferred;
    - decomposed Unicode (stored bytes that differ from the parsed NFC view).
- **Not picked:**
  - Discord/Telegram JSON: their positions are JSON paths, so a jump needs a JSON-position
    locator first.
  - The SMS-backup XML: it is experimental and unsupported in intake (BT07).
  - Email: MIME decoding means the parsed text is far from the stored bytes.

## Fixture (synthetic, authorized)

`scripts/make_whatsapp_import.py` writes `tests/fixtures/synthetic_only/whatsapp_import/`. The
generator is seeded and deterministic.

- `WhatsApp Chat with Harbour Night Shift.txt`: 111,780 bytes. It covers six weeks of a fictional
  night-shift group: 1,697 lines, 1,500 messages and 8 senders (2 added later, 1 leaves).
  - 10 system notices, including the encryption notice.
  - 184 continuation lines.
  - 57 `<Media omitted>` lines and 27 deletion notices.
  - 2 lines pasted above the first header.
  - One header dated 31 November, which has no valid time.
  - One header cut short mid-line, which the importer silently joins to the previous message.
  - 6 messages whose sender name is stored in NFD.
- `PTT-20261121-WA0007.opus`: a voice note handed over with the export. It has an Ogg header
  followed by seeded noise, and no reader exists for it.
- `WhatsApp Chat with Dock Office.txt`: a second export re-saved as Windows-1252, so it is not
  UTF-8.
- `expected.json`: the oracle, computed from what the generator wrote, not from a parser. It holds
  the line classes, counts, exclusions, the malformed lines and one jump target (row 777, lines
  892–894, bytes [57962, 58075) and their SHA-256).

## What was built

### Contract (generic, for FF01 and FF06 to reuse)

`packages/core/ryuzaki_core/schemas/import_check.py`, a new module. No existing schema was edited.

- **Source unit.** Each format adapter declares its unit (`line`, `record` or `row`). Every unit
  of the stored file falls into one of four outcomes:
  - `parsed` (`n_parsed` items);
  - `skipped`, read and deliberately left out;
  - `unknown`, not read as anything;
  - `malformed`, damaged or impossible, kept as read and never repaired.
- **Counts.** Each outcome has per-reason counts (`*_reasons`, fixed codes). `unit_classes` holds
  the adapter's own classes and must sum to `n_source_units`. `excluded` holds analysis exclusions
  by eligibility reason.
- **Three checks:**
  - `units_balance`: the classes add up to the units;
  - `importer_agrees`: the items rebuilt from their units equal the importer's items;
  - `manifest_agrees`: the manifest counts the same items.
- **Status per exhibit:** `reconciled`, `mismatch`, `unsupported`, `not_covered` or
  `unavailable`, each with a fixed reason. Intake items that never became exhibits are listed as
  `PendingIntakeItem` (name, state, failure code, digest).
- **`SourceSpan`:** the unit, a 1-based inclusive start and end, and a half-open byte range
  (null when bytes cannot be placed).
- **`ImportSourceView`:** the original source jump. It returns the cited units plus two context
  units either side, decoded as stored, the span, the SHA-256 of the cited bytes and
  `view_differs`.
- **To add an adapter**, register it in `ADAPTERS` in `apps/api/ryuzaki_api/import_check.py`
  under its importer name, with its format id, revision, time basis and a scan function that
  returns the counts, the issues and a unit map.
  - The source route currently assumes a line map, so a record-unit adapter (UFDR/AXIOM) needs
    its own unit lookup there.
  - That is a small additive change. The contract already allows it.

### Core

`ingest/whatsapp_lines.py`.

- `scan_whatsapp(bytes)` classifies every line using the importer's own header and sender
  patterns and its day-order rule.
- It keeps exact byte offsets for UTF-8 files (with or without a BOM, and with CRLF, CR or LF
  line ends). A UTF-16 file keeps its line numbers but gets no byte offsets.
- It observes `unreadable_timestamp` and `damaged_header` lines.
- `agrees_with_importer` rebuilds every message and checks it against the importer: sender,
  time, text and the unparsed count.

### API

`apps/api/ryuzaki_api/import_check.py`, hooked in with one import line in `app.py`.

- `GET /v1/cases/{id}/import-check`
  - Builds on the manifest's snapshot. Returns metadata only and records nothing.
  - The response is `no-store`.
- `POST /v1/cases/{id}/import-check/source {ref | unit}`
  - A message `ArtifactRef` goes through `resolve_ref`, so the usual codes apply: a ref from
    another case, a deleted or changed revision, or a ref out of range.
  - A `unit` must carry the exhibit's current sha and revision.
  - Each view is recorded as `content_viewed`, kind `import_source`, with the unit range and row.
    The record holds no text. If it cannot be written, the route returns 500 and no text.
- ER07: both routes are refused during a review session. They are classified in
  `test_review_sessions.py`.

### UI

- **Evidence > Import check** (registry module `imports`, hash tab `imports`; URL keys `ie`, `iu`
  and the shared `m`). It shows:
  - an exhibits table with status and source-line, parsed, skipped, unknown and malformed counts;
  - "Not added as exhibits" for intake items, with their reason;
  - for the open exhibit: format facts (time basis, day order, byte offsets, SHA-256), the three
    checks, a lines-by-class table, a parsed-messages-by-use table, and the listed lines with
    "Open line N";
  - the inspector "Original lines": positions, the digest and the stored lines.
- The Evidence message inspector has an "Original lines" link for WhatsApp messages. It is one
  additive block in `ItemInspector.tsx`.

## Tests

- `uv run pytest tests/w1_g_api/test_import_check.py`: 10 tests.
  - Line classes, the jump target's bytes and digest, and parity with the importer all match the
    oracle.
  - Parity also holds with CRLF, CR, BOM and UTF-16 input.
  - A tampered parse is detected.
  - The API reconciles the fixture through intake. The voice note is unsupported and the Latin-1
    export fails with `not_utf8`.
  - The jump is exact and audited (no text in the trail), and it is identical from a new app over
    the same case directory.
  - Unit jumps, stale revisions, out-of-range refs, the unsupported exhibit and other formats
    (`not_covered`) are covered.
- `uv run pytest tests/w1_g_api/test_review_sessions.py`: ER07 classification.
- `E2E_PORT=2200 npx playwright test e2e/case-import-check.spec.ts` runs against a live API the
  spec owns. It covers:
  - import through the intake UI;
  - reconciliation, with counts compared to the oracle and to the manifest;
  - the listed reasons;
  - the jump from the Evidence message inspector;
  - restarting the API, reopening the case from the cases list and repeating the jump, with the
    same lines, bytes and digest, and the same URL.

## Known limits

- **One adapter.**
  - Other readable formats show `not_covered`.
  - iOS WhatsApp exports use the same importer patterns, but the fixture covers Android only.
  - Locale variants that the importer does not read are counted as continuation or unknown lines,
    not parsed. A header-like line is flagged as `damaged_header`.
- **`damaged_header` is a review prompt, not a verdict.** A real message line that starts with a
  date is flagged too.
- **Message spans keep what the importer consumed.** That includes blank continuation lines
  before the next header.
- **The source jump is capped at 60 cited lines.** Each line is cut at 2,000 characters.
- **The issues list is capped at 500.** `n_issues` gives the full count.
- **The jump target in the e2e is reached by its message reference.** The test does not scroll
  1,500 rows to find it.
