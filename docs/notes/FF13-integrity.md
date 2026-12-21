# FF13: global integrity in the UI

Brief: `docs/roadmap/forensic-fundamentals.md` row FF13. Branch `ff13-integrity` from
`origin/main`. Builds on the audit trail (`audit.py`, `scripts/verify_audit_log.py`), the LE01
custody and LE03 lifecycle hash chains (`ryuzaki_core.custody`), the RP09 offline verifier
pattern (`exhibit_verify.py`) and `verify_artifacts.py` (unchanged: run artifacts are a separate
concern). No model, score or research output: no HANDOFF gate applies.

## What was built

- **One chain checker** (`apps/api/ryuzaki_api/integrity_verify.py`, standard library only, can
  be copied out). For the audit trail (JSON lines, numbered from 0) and the custody and
  lifecycle logs (`{"events": [...]}`, numbered from 1) it reports status (intact, broken,
  empty, unreadable), entries, the range checked, the head (number and SHA-256), the intact
  prefix (`intact_through_seq`) and every problem with its line in the file, the entry number
  and a code (`sequence`, `link`, `edited`). It reads raw JSON, so an edited file is reported,
  not refused with a 500. Parity tests: it agrees with `audit.verify_entries` and
  `ryuzaki_core.custody.verify_chain` on intact and altered logs.
- **Heads against other records** (`compare_head`): a log against a head attested elsewhere is
  `matches`, `extends` (newer entries are chained but not anchored, from entry N), `truncated`
  or `diverged`. Used three ways:
  1. the audit trail file against the head the running service last wrote
     (`AuditLog.head()`, new): a file cut back or replaced while the service runs is found;
  2. a case's custody log against the custody entries the audit trail recorded for it
     (`custody_event_id`): a custody log cut back is found with the missing event ids;
  3. any log against a **saved report** (the anchor), given back in the UI or to the CLI.
- **Report** (`integrity-report-v1`, wire types in `transport_integrity.py`): scope, result and
  one sentence per failure, persistence, every log check, the case's entries in the trail
  (count, first and last, checked through, digest of `[seq, entry_sha256]`), the originals
  (bytes re-hashed against the case record and the trail's `case_file_added`), the signed
  checkpoint (`unavailable` with its reason), the anchor comparison, the fixed `proves` and
  `does_not_prove` statements, and `report_sha256` over the canonical JSON of the rest.
- **Routes** (`integrity.py`): `GET /v1/integrity`, `POST /v1/integrity/check {anchor?}`,
  `POST /v1/integrity/package {anchor?}`, and the same under `/v1/cases/{id}/integrity`. GET is
  read-only; check and package are recorded as `integrity_checked` (scope, report SHA-256 in
  `export_sha256`, `integrity_result`, `n_failures`, `anchor_sha256`). The case routes are
  classified in `test_review_sessions.py` (refused during an ER07 session).
- **Package** (ZIP, fixed times): `report.json`, `VERIFY.txt` and the logs as stored:
  deployment: `audit.jsonl`; case: `custody.json`, `lifecycle.json` (the deployment trail holds
  other cases' entries, so it is supplied with `--audit-log`). Offline:
  `python -m ryuzaki_api.integrity_verify PACKAGE.zip [--anchor OLDER.json] [--audit-log …]`
  prints JSON checks and exits 0 or 1.
- **Persistence labels**: in-memory launch ("Not for examination"), local file, and a durable
  Compose path. `compose.yaml` now sets `RYUZAKI_LAUNCH_MODE=compose` and keeps cases on a
  `cases` named volume (`RYUZAKI_CASES_DIR=/cases` in the image); before this the Compose
  cases lived in the container layer and were lost on a rebuild. `docs/OFFLINE.md` updated.
- **UI**: Settings > **Integrity** (`/settings/integrity`, after Deployment, which links to it)
  and Case > Reports > **Integrity** (registry module `integrity`, hash tab `#integrity`). One
  shared view (`components/integrity/IntegrityPanels.tsx`): Result (with failures and the trail
  head), Persistence, Logs checked (one row per log: chain, entries, range, head, intact
  through, cross-check), a "Where the … fails" table per broken log, Originals (case), Check
  against a saved report (file input, result per log), Portable verification (Save report,
  Download verification package, the offline command), Signed checkpoints (unavailable) and
  What verification proves / does not prove, rendered from the report itself.

## Decisions

- The UI and CLI read the same fixed trust statements from the report, so the boundary text is
  written once (`integrity_verify.PROVES` / `DOES_NOT_PROVE`).
- Installation-level signed checkpoints are not implemented: they need a signing key the owner
  authorizes separately. The report states `unavailable` with the reason, never a placeholder.
- Saving a report records it in the trail after the report is made, so the saved head is the
  trail's head at the check; the next check shows the recording as an added entry ("extends").
- The deployment report attests every case's custody and lifecycle heads but packages only the
  audit trail; each case's logs are verified offline from that case's package.

## Known limits

- A hash chain is not a signature: someone with write access can rewrite a whole log and
  recompute every hash. Only a head kept elsewhere (a saved report stored apart) exposes that,
  and entries after the last such head are chained, not anchored. Stated in every report.
- The lifecycle log has no cross-check against the trail (its trail events do not carry an
  event id); its truncation is found only against a saved report.
- The audit-trail cross-check holds only while the service runs; after a restart the service
  re-reads the file's head, so a cut made while it was stopped needs a saved report.
- Verification reads every log and re-hashes every original per request (bounded by the
  case limits); the deployment view reads every case's logs.
- Purged cases (`_purged/`) are not listed.

## Tests

- `tests/w1_g_api/test_integrity.py`: original logs pass with a self-hashed report; parity with
  the existing checkers; an edited entry (exact line and entry), reordered entries, a removed
  middle entry, a truncated tail (service head and saved report), a truncated custody log
  (trail cross-check), a changed original, an unreadable log; saved report matches, extends,
  altered and wrong-scope anchors rejected; in-memory and Compose labels; the unavailable
  checkpoint; the case history event; case and deployment packages verified offline (pass,
  altered log fails, CLI with `--anchor` both ways). No marker text in reports or packages.
- `apps/web/e2e/integrity.spec.ts` (live API): Case > Reports > Integrity passes, report saved
  and package verified with the offline CLI; custody log truncated on disk (trail cross-check
  and saved report say so; the package fails offline against the saved report); an edited
  entry named exactly; Settings > Integrity lists the trail and the case's logs and its
  package verifies. Screenshots at 1440 and 1920 with `CASE_SHOTS=<dir>`.

Commands: `uv run pytest tests/w1_g_api/test_integrity.py`,
`E2E_PORT=4710 E2E_API_PORT=4720 npx playwright test integrity.spec.ts`.
