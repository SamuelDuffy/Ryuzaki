# Lab custody, holds and jobs: LE01 custody, LE03 holds, LE04 jobs view

Brief: the next slices of `docs/roadmap/lab-and-examination.md` after `docs/notes/lab-requests.md`.
Branch `lab-custody`, from `origin/main`. Role labels are recorded, not authenticated
(multi-user auth stays out of scope). No research output, score or model is involved: this lane
has no HANDOFF gate.

## What was built

### LE01 custody (append-only, hash-chained)

- **Contracts** (new modules): `ryuzaki_core.schemas.custody` (`CustodyEvent`,
  `CustodyItemState`), rules in `ryuzaki_core.custody` (seal, chain check, fold, append checks).
- **One log per case**, `<case>/lab/custody.json`. Every fact is an appended event:
  `registered` (description, kind, linked exhibits and requests, received from, holder, location,
  condition), `transferred` (from, to, time, reason, condition, location), `received` (the
  receipt acknowledging one transfer, condition on receipt), `relinked` (exhibits and requests)
  and `corrected` (supersedes an earlier registration, transfer or receipt; the superseded event
  stays). An item's holder, location, condition, links and status (in custody, awaiting
  receipt, returned) are folded from its events.
- **Append-only**: each event carries `prev_sha256` and its own `event_sha256`; the write is
  refused if the stored prefix would change; the API reports `chain_intact` and the problems,
  and the lab view counts cases whose chain is broken. Every change names `base_seq` (the log
  length it was made on), else 409 `custody_conflict`.
- **Checks**: a transfer's "from" must be the current holder (`from_not_current_holder`); a
  transfer awaiting receipt blocks the next one (`receipt_pending`); a receipt acknowledges only
  the pending transfer; times are never in the future or before the item's last event;
  exhibits and requests must exist in the case.
- **Routes**: `GET /v1/cases/{id}/custody[?exhibit=E1]`, `POST .../custody/items`,
  `.../items/{C}/transfers|receipts|links|corrections`, `GET /v1/lab/custody` (every case,
  awaiting receipt first; description, holder and location withheld for a case in an ER07
  session).
- **Audit**: `custody_item_registered`, `custody_transferred`, `custody_received`,
  `custody_relinked`, `custody_corrected` with ids, codes, role labels and counts; the
  description, parties and locations as SHA-256 only.

### LE03 holds, purge and restore

- **Contracts**: `ryuzaki_core.schemas.lifecycle` (`LifecycleEvent`, `LegalHold`,
  `PurgeManifest`), rules in `ryuzaki_core.lifecycle`. The per-case lifecycle log
  `<case>/lab/lifecycle.json` is append-only and hash-chained like the custody log: `hold_placed`,
  `hold_released`, `expiry_deferred`, `purged`, `restored`.
- **A hold blocks every deletion**: `DELETE /cases/{id}`, `DELETE /cases/{id}/files/{f}`, the
  purge (409 `legal_hold_active`, each refusal audited as `deletion_blocked`) and retention expiry
  (skipped). An unreadable lifecycle log counts as a hold.
- **Nothing is deleted silently**: a case with a lifecycle record (held at any time, or
  restored) is never deleted by expiry; when its retention ends it is recorded once
  (`retention_expiry_deferred`) and shown as "due for purge". A case that never had one still
  expires as before (F3 behaviour, unchanged and audited as `case_expired`).
- **Purge**: `GET .../purge-scope` lists what would be removed by area (originals, derivatives,
  indexes, intake staging, lab records, case records) with a digest of every file's path, size
  and SHA-256. `POST .../purge` needs that digest (409 `purge_scope_changed` if the case changed
  since), the case name typed again, a reason code and a role label; it is refused while held or
  while an intake batch is open. The case moves to `<cases>/_purged/<id>/` with a manifest.
- **Restore** (`POST /v1/lab/purged/{id}/restore`): only when every file matches the manifest
  (missing, changed and unexpected files are counted; a refusal is audited as
  `case_restore_refused`). **Destroy** (`.../destroy`) erases a purged case, confirmed by name
  and recorded first.
- **Routes** also `GET|POST /v1/cases/{id}/holds`, `POST .../holds/{H}/release`,
  `GET /v1/lab/holds` (every case's holds and expiry, and the purged cases).

### LE04 jobs view (no new engine)

- `GET /v1/lab/jobs`: every RP02 intake batch of every case, listed once; a batch a lab run
  wraps is listed as that run. Status in the run vocabulary, item counts, attempts, created,
  last change, finished and elapsed time; `offset`/`limit`. Intake retries are now counted per
  item (`retries`) so a plain batch has attempts too.

### UI

- Processing navigation gains **Jobs** (`/lab/jobs`), **Custody** (`/lab/custody`) and
  **Holds** (`/lab/holds`), built from the design system (labelled DataTables, one item per row,
  FilterBar, inspector, HelpTip; no chips or stripes; times through `Timestamp` with the zone).
- Custody: counts line (items, awaiting receipt, returned, broken chains), Register item (`n`),
  the item inspector with its state, the custody log (superseded entries marked) and Record
  transfer / Record receipt / Correct an entry. Deep link `/lab/custody?case=<id>&item=C1`.
- Holds: cases with holds and retention, the case inspector (holds with Place and Release, purge
  scope review, purge confirmed by the typed case name, lifecycle log) and Purged cases with
  Restore and Destroy (both confirmed by name).
- Jobs: read-only table with status filter; Enter opens the request or Intake.
- The case's evidence inspector gains a **Custody** section (last, collapsible): the items linked
  to the exhibit with holder, location and status, and a notice when a legal hold blocks
  deletion. The case history describes every new event.

## Decisions

- Custody, holds and jobs are lab-wide Processing pages (like Requests and Runs), not case
  registry modules; the case side is the inspector section. No registry entry was added.
- Purge moves rather than deletes, so a restore can verify parity; only Destroy erases.
- The audit entry is written before the lifecycle event (a trail failure changes nothing). A
  purge records `case_purged`, then appends `purged` to the case's log, then moves the folder.
- `CaseEvent` gained optional fields (additive). New contracts are new modules; no Phase 01
  contract changed.

## Known limits

- Roles are labels anyone can choose. Destroy is not gated by a separate operational credential
  (LE03 asks for that once access control exists, LE02).
- The purged area holds full copies until destroyed; there is no backup target or expiry for it.
- Holds block case, exhibit, expiry and purge deletions. Other removals inside a case (a revoked
  derivative, a deleted hypothesis matrix or finding) are examiner records, not evidence, and are
  not blocked.
- Intake batch attempts are counted from this release on; older batches show 1.
- Custody parties are free text; nothing checks that a named person exists.
- The lab views read every case's files per request (not indexed), like the lab queue.

## Tests

- `tests/w1_g_api/test_custody_holds.py`: intake to return with transfer, missing receipt,
  receipt and a correction preserving history; stale `base_seq`, wrong holder and future time
  refused; the log file is append-only and an in-place edit breaks the chain; links checked and
  filtered by exhibit; a hold blocks exhibit delete, case delete, purge and expiry (each refusal
  recorded) and a released case still waits for a purge; purge needs the reviewed scope and the
  name, restore refuses a tampered copy and succeeds once it matches, destroy; an unheld case
  still expires; jobs list a batch and a run once. No marker text in the trail or logs.
- `tests/w1_g_api/test_review_sessions.py`: the new case routes are classified (refused during
  a session).
- `apps/web/e2e/lab-custody.spec.ts` (live API): custody register, transfer, receipt and
  correction through the UI and the evidence inspector's Custody section; hold, refused delete,
  inspector notice, release, purge after review, restore; the jobs list.

Commands: `uv run pytest tests/w1_g_api/test_custody_holds.py`,
`E2E_PORT=1207 E2E_API_PORT=1217 npx playwright test lab-custody.spec.ts lab-requests.spec.ts`.
