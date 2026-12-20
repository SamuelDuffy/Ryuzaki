# file-triage: type discrepancies and known-file hash sets

Lane brief (wave 4): close two competitor gaps, Autopsy's Extension Mismatch Detector and
Belkasoft-style hash sets, inside the existing Evidence tab. There is no new tab.

## What was built

- **Detector (`packages/core/ryuzaki_core/file_checks.py`).**
  - `detect_type(bytes)` is deterministic and versioned (`ryuzaki-signatures` v1). It reads the
    content only, never the filename.
  - It tries a fixed table of byte signatures in order. Most are leading prefixes: PNG, JPEG,
    GIF, TIFF, gzip, 7z, RAR, OLE2, SQLite, ELF, ID3, Ogg and FLAC. A few need more than a prefix:
    - RIFF forms (WebP, WAV, AVI);
    - PDF (`%PDF-` within the first 1 KiB);
    - ZIP, refined to DOCX, XLSX or PPTX by its member names;
    - PE (needs its `PE\0\0` header);
    - ISO BMFF `ftyp` brands (MP4, QuickTime, M4A, HEIC, AVIF);
    - BMP (its size field must equal the file size).
  - If no signature matches, a file that is entirely UTF-8 with no control characters is
    "plain text". Anything else is not identified.
  - `check_type` compares the detection with what the file claims: its filename extension and,
    for an attachment, the media type the source declares. The result is `consistent`,
    `mismatch`, `undetermined` (no signature identifies the content), `no_claim` (no claim the
    table recognises) or `not_read` (the bytes are not in the case).
  - A claim the table does not know (`.bin`, `application/octet-stream`) is listed but not
    judged.
  - `parse_hash_set` reads the documented CSV format:
    - a header row with a `sha256` column; NSRL-style `"SHA-256"` is also accepted;
    - an optional `file_name`, `FileName` or `name` column;
    - other columns are ignored;
    - `#` comment lines and blank lines are skipped;
    - a UTF-8 BOM is allowed.

    One bad hash refuses the whole file. The error gives the line number, never the value. A set
    holds at most 100,000 hashes, and the file is limited by the upload limit (2 MiB by default).
- **Contract (`schemas/file_checks.py`, new module).** It defines `FileChecksResult`
  (`AnalysisResult`, `observed_fact`) with one `FileCheckItem` per exhibit and per attachment.
  Each item carries:
  - its `FileTypeCheck`: detector and version, method, signature id, detected type and label,
    claims, and status;
  - its `HashSetMatch`es: set id, name, version, disposition, and the file name the set gives;
  - for an attachment, the RP06 attachment id, its parent record and its link to an imported
    message.

  Validators keep the status honest: a mismatch must have a disagreeing recognised claim, and
  `not_read` holds only when there is no method. No Phase 01 contract was touched. The
  context-reader `SourceAttachment` dataclass gained one field, `file_type`, the detection of a
  MIME part's decoded bytes.
- **API (`apps/api/ryuzaki_api/file_checks.py`).**
  - `GET /v1/cases/{id}/file-checks?snapshot_id=` covers every exhibit (message or not) and
    every attachment the context readers list. It returns `no-store`, and 409 when the snapshot
    has changed.
  - `GET`, `POST` and `DELETE /v1/cases/{id}/hash-sets[/{set_id}]`:
    - **Import** is multipart: the CSV, a name, a version and a disposition (`known_good` or
      `flag`).
    - **Storage** is `<case>/hash_sets.json` (0600, written atomically under the case lock). It
      expires with the case.
    - **Duplicates** (same bytes, name, version and disposition) get 409 `hash_set_exists`. A
      case keeps at most 20 sets.
    - **Audit.** `hash_set_imported` and `hash_set_removed` record the set id, disposition, hash
      count and the CSV's SHA-256. They never record the set name or any filename. If the trail
      write fails, the file is restored.
  - **Filter.** `GET /artifacts?file_check=` takes `type_mismatch`, `hash_flagged` and
    `hide_known_good`:
    - the first two combine with OR;
    - `hide_known_good` then removes rows whose exhibit matches a known-good set;
    - a message row matches through its linked attachments.

    The filter binds the cursor, together with the hash-set config. The review Shift-range
    (`ReviewRangeScope.file_checks`) resolves inside the same filter, so bulk review, Export
    selected and Build exhibit act on the rows the table shows.
- **Web (Evidence tab only).**
  - **Sidebar section "File checks".** It sits in the `ScopeSidebar` `sections` slot, beside
    Review. It has three checkbox rows with file counts, in the same style as the review facets,
    kept in the URL key `fc`.
  - **"Hash sets (n)" fold.** It lists each set (name, version, use, hash count) with a Remove
    button, and has the import form (CSV, set name, version, use).
  - **Table column "File checks".** It is shown once the case has a mismatch or a hash match. It
    uses short plain labels in the same style as the Notes column: `Type mismatch`,
    `Attachment type mismatch`, `Flag set`, `Attachment in flag set` and `Known good`. The
    cell's title holds the full note, for example `claims .jpg, content PNG image`. The first
    version put the full note in the cell, which wrapped into a narrow column at 1280 px, so the
    detail went to the title and the pane.
  - **Between 1101 and 1360 px the labels move into Notes** (follow-up `file-checks-narrow`; see
    "Layout at 1280 px" below). The same breakpoint range as the full-site review's narrow
    Evidence table.
  - **Detail pane "File checks" section.** There is one labelled table per file (the exhibit,
    then each of a message's attachments). Its rows are Content type, Claimed, Result, Method
    (signature id and detector version) and Hash sets (with the set's version and the name the
    set gives).
  - **Shared read.** One `GET /file-checks` per case, workspace epoch and hash-set change serves
    the sidebar, the column and the pane.

## Decisions

- **Claims and the detector.**
  - **Mismatch means a recognised claim disagrees with identified content.** Unidentified
    content, unread bytes and unknown extensions never produce a mismatch. A wrong guess
    therefore cannot appear as a finding.
  - **Text is one family.** UTF-8 text cannot be told apart reliably by its bytes (CSV, JSON,
    mbox, HTML). A text extension or declared `text/*`, JSON, XML or `message/rfc822` type
    therefore agrees with "plain text". A `.jpg` holding plain text is still a mismatch.
  - **ZIP and OOXML.** A `.zip` accepts DOCX, XLSX and PPTX, because they are ZIP containers. A
    `.docx` that is a plain ZIP is a mismatch.
  - **Exhibit claims are the filename extension only.** The upload's declared Content-Type is
    not kept by the case store (outside this lane). An attachment also has its MIME part's
    declared type.
  - **No caching.** File checks are computed per request, because the bytes are already hashed
    on read and the detection is cheap. The artifacts route computes them only when a
    `file_check` filter is set.
- **Hash sets.**
  - **They are per case.** They are reference data kept with the case, deleted with it, and
    never uploaded or looked up anywhere. The e2e spec checks that every browser request stays
    on 127.0.0.1.
  - **Exhibit matches use the recorded SHA-256.** An exhibit matches on its SHA-256 as the case
    recorded it, the snapshot's. If the bytes go missing, the match stays and the type check
    becomes `not_read` (`partial`, reason `source_unavailable`).
  - **Known-good files are not hidden by default.** Hiding evidence must be an explicit choice.
    "Hide known good" is a filter that is off until ticked, and it is visible in the URL.
  - **The audit does not hold set names.** The set name is examiner metadata, shown in the UI,
    and it follows the trail's rule of no names.

## Known limits

- **Layout at 1280 px (fixed in `file-checks-narrow`).** The first version put the "File
  checks" column past the table's right edge at 1280 px with the detail pane open, so it was
  reached only by the table's own scroll box. Owner decision: nothing may hide evidence.
  - **1101-1360 px:** the column (header and cells) is hidden with CSS, and the Notes cell
    carries the same labels after its own notes, in the same muted dot-separated style. The
    labels' title holds the full note (hover). Below 1101 px the detail pane goes under the
    table, which then has room for the column, so it stays.
  - **Wider:** the column shows, and the copy in Notes is hidden.
  - **Screen readers:** both copies are in the DOM, but the unused one is `display: none`, so it
    is out of the accessibility tree. Each label is heard once, in whichever cell shows it, with
    the same hidden semicolon between notes as the other notes.
  - **How:** `ArtifactColumn` gained an optional `headClassName` (additive), so a column can be
    hidden at some widths with its header. `columns()` in `EvidencePanel.tsx` takes an optional
    extra Notes content; `fileCheckNotes` in `FileChecks.tsx` supplies it.
  - **Limit:** this covers the default columns. With a search active, the RP04 search columns
    are added too; that layout was not measured here.

- **Attachments.**
  - Only MIME attachments of email exhibits have bytes. Telegram and Discord attachments are
    `referenced` or `not_included`: they show `not_read`, with their claims, and have no hash.
  - An embedded `message/rfc822` part has no decoded bytes, so it is `not_read`.
  - An attachment whose parent is ambiguous or not imported has no table row. It still appears
    in the `GET /file-checks` payload, but neither the table nor the filter reaches it.
- **Filter.**
  - The `file_check` filter acts at exhibit and message level. "Hide known good" hides only
    exhibits. A known-good attachment is labelled, not hidden, because its message is the row.
  - The sidebar counts are files (exhibits plus attachments), not table rows.
- **Detector.**
  - The signature table is deliberately small. Formats outside it read "not identified". MP3
    without an ID3 tag and legacy Office subtypes inside OLE2 are not identified.
  - Adding a signature means bumping `FILE_TYPE_DETECTOR_VERSION`.
- **Hash sets.**
  - Only SHA-256 is matched: no MD5 or SHA-1 columns, which full NSRL RDS sets mostly carry.
  - A real RDS export is far larger than the 2 MiB upload limit. This lane targets curated
    subsets.

## Tests

- `tests/test_file_checks_core.py` (31 tests) covers:
  - every signature, including the OOXML refinement and broken ZIPs;
  - text versus nothing;
  - extension parsing;
  - every status;
  - the contract validators;
  - both CSV dialects and each refusal.
- `tests/w1_g_api/test_file_checks.py` (17 tests) runs against the synthetic fixture
  `tests/fixtures/synthetic_only/file_checks/` (built by its `make_fixture.py`). Its hand-written
  `expected.json` covers:
  - **The fixture files.** A PNG named `.jpg`, a ZIP named `.pdf`, a text file in the
    known-good set, an unidentifiable `.bin`, and an mbox whose `gate-photo.jpg` attachment is a
    PDF and whose `map-scan.png` is in the flag set.
  - **What is checked.** Every item's detection, claims and matches; the coverage counts; the
    snapshot pin; a missing source (`partial`); the import, duplicate and removal, audited
    without names in the trail or logs; malformed sets; and each table filter combination.
  - **Cursor and range.** The cursor binding, and a review Shift-range resolved inside the
    filter.
- `apps/web/e2e/case-file-checks.spec.ts` (live API, 5 serial tests) covers:
  - the column text, the "Type mismatch" filter (server-side, URL `fc`) and the detail pane's
    detected, claimed, result and method;
  - attachments of a message;
  - importing both sets through the sidebar form, and the flag and hide-known-good filters;
  - the set name and version in the pane, and removal;
  - no sideways scroll;
  - every request staying on 127.0.0.1;
  - the history events.

  - at 1280, 1440 and 1920 px with the detail pane open: no sideways overflow of the page or of
    any table scroll box; every label visible, inside the table's box, with its full note as
    the title; exactly one accessible cell per row naming the label; the "File checks" header
    absent at 1280 and shown wider.

  With `RP_GALLERY=<dir>` it writes `file-triage-*.png`.

## Screenshots

There is no new visual pattern. The sidebar rows reuse the review facet rows, the pane tables
reuse the record cells table, and the column reuses the Notes style. The gallery shots
(`file-triage-mismatch.png`, `file-triage-hash-sets.png`, `file-triage-known-good.png`,
`file-triage-labels-{1280,1440,1920}.png`) are written when `RP_GALLERY` is set.

The narrow-width fix, on the synthetic fixture with the detail pane open:

- Before, 1280 px: the "File checks" column is cut off at the table's right edge ("Type mis",
  "Known g").
  ![Before, 1280 px](../figures/file-checks-narrow-before-1280.png)
- After, 1280 px: no column; "Type mismatch" and "Known good" follow the other notes.
  ![After, 1280 px](../figures/file-checks-narrow-after-1280.png)
- After, 1440 px: the column is back and Notes does not repeat the labels.
  ![After, 1440 px](../figures/file-checks-narrow-after-1440.png)
