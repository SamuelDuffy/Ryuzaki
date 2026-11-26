# Signable report and audit trail (forensic chain of custody)

Built 2026-11-25 for the forensic-linguist / lawyer audience (owner's priority list item 3).

## What was built
- **Evidence identification.** `POST /v1/comparisons` hashes each uploaded file (SHA-256) and
  records its size, format, speaker and the number of messages used.
  - The report response (`ReportResponse.evidence`) and the document print these, so anyone
    can confirm which files were analysed.
  - New optional form fields `case_reference` and `examiner`.
- **Audit trail** (`apps/api/textstyle_api/audit.py`). One JSON line per event:
  `comparison_created`, `report_exported`, `comparison_deleted`.
  - Hash-chained: each entry holds the previous entry's SHA-256 and its own, so editing,
    removing or reordering a line is detected.
  - Written with fsync to `TEXTSTYLE_AUDIT_LOG`. A service that starts on a broken log
    refuses to extend it. If the trail can't be written, the comparison fails (no unaudited
    results).
  - **Never written:** message text. Subjects' speaker names appear only as SHA-256.
  - **Written:** file hashes, counts, versions, declared genre, decision, LR, report hash,
    case reference, examiner.
  - Entries outlive the auto-deleted jobs.
  - Without `TEXTSTYLE_AUDIT_LOG` the trail is in memory only, and the document says so in a
    banner.
- **Verifier:** `uv run python scripts/verify_audit_log.py <log> [--job ID]`.
- **Printable report**, at `GET /v1/comparisons/{id}/report/document`
  (`apps/api/textstyle_api/document.py`): self-contained HTML that the examiner saves as PDF.
  Sections:
  1. propositions H1/H2, with the reference population named;
  2. evidence (hashes, speakers, sizes, messages used, input quality, declared genre);
  3. result with the ENFSI-style verbal scale; the LR is not a probability of authorship;
  4. validation under the case's conditions (schema 1.2 table);
  5. method and versions;
  6. limitations;
  7. integrity (report SHA-256, audit entry SHA-256);
  8. examiner's declaration and signature block.

  Mock or unvalidated profiles get a "NOT A RESULT" banner. Every export is audited.
- **Web:** case reference and examiner inputs; an "Evidence and integrity" card with a link
  to the printable report (hidden in demo mode).

## Verified
- Tests: `tests/w1_g_api/test_audit_report.py` covers the hash chain, edit and removal
  detection, refusing to extend a broken log, continuing an intact log after restart, the
  document content, and that neither message text nor speaker names appear in the log.
- End to end with the real model (held-out SMS pair, 25×25, genre declared): SUPPORTS, log10
  LR +1.42, equal to the validated run to 1e-15. Document rendered; audit verifies.

## Known limits
- Hashing names is pseudonymisation, not anonymisation (common names can be guessed by
  hashing candidates). A keyed hash would need key management; not done.
- The audit log is a local file: tamper-evident, not tamper-proof. Someone with write access
  could rewrite the whole chain. Countermeasure: periodically anchor the latest
  `entry_sha256` somewhere independent (e.g. the case file).
- `code_version` is `textstyle-api <version>` unless `TEXTSTYLE_BUILD_COMMIT` is set; set it
  in deployment so a result can be tied to an exact commit.
- The document is HTML-to-PDF via the browser, not a signed PDF (no digital signature).
