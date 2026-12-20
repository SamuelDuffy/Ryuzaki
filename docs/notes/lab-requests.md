# Lab requests: first vertical slice of lab operations

Brief: `docs/roadmap/lab-and-examination.md` (LE01 intake/lab dashboard, LE03 retention, LE04
automation) and the Guardian Forensics, Magnet AUTOMATE and Axon Evidence rows of
`docs/roadmap/competitive-landscape.md`. Base: `origin/rename-to-ryuzaki`, then `origin/main`.

## What was built

- **Examination requests, modelled apart from evidence** (`ryuzaki_core.schemas.lab`, new module):
  `ExaminationRequest` has the requester, the question, linked exhibit labels, priority
  (urgent, high, normal, low), due date, state, assignee, revision and its state history.
  - States: submitted, accepted, assigned, in progress, returned, closed.
  - The allowed steps and the role labels that may take each one are data in
    `ryuzaki_core.lab.TRANSITIONS`. Closing needs a reason code; `completed` is allowed only
    after the results were returned. Assigning needs an assignee; unassigning clears it.
  - Every change needs the revision it was made on (409 `lab_request_conflict` otherwise).
  - A linked exhibit deleted later is reported as `missing_exhibits`; the request is kept.
- **Lab queue** (`GET /v1/lab/queue`): every request of every case on this computer, in queue
  order: open requests first (then returned, then closed, which are hidden unless
  `include_closed`), overdue first, then priority, due date (none last) and submission time.
  It returns counts by state, overdue and unassigned counts, and throughput counts over every
  run.
  - A case in an ER07 review session is listed with its question, requester and assignee
    withheld, and with its session-view name. Its request routes answer 409 like every other
    case route during a session.
- **Processing runs reuse the RP02 intake queue.** A run is one intake batch registered against
  a request in progress (`POST .../runs {intake_batch_id}`).
  - Explicit inputs: the batch's items with their declared size and SHA-256. A batch with an
    item that has no declared digest is refused (422 `run_inputs_undeclared`). A batch can be
    one run only (409 `batch_in_use`).
  - Status, item outcomes, committed exhibit labels and throughput counts (inputs, committed,
    failed, duplicate, cancelled, bytes declared and committed, attempts, elapsed time once
    finished) are read from the batch every time. Nothing is copied from the queue.
  - Retry history: `attempts` keeps the initial attempt and every retry with the items it
    covered. Each item's failure codes, oldest first, come from the audit trail
    (`intake_item_failed`). Retry re-probes the failed items through `IntakeRunner.retry`.
  - Cancel cancels the batch; exhibits already committed stay.
- **Retention policy per case** (`GET|PUT /v1/cases/{id}/retention`): basis (statutory, court
  order, agency policy, consent, other), reference, optional retain-until date, an export rule
  and a sharing rule (allow, warn, refuse), and the declaring role (lab manager or custodian).
  Each declaration is a new revision; earlier ones are kept. The response says what the policy
  does to export and sharing now, and flags a case whose deletion date falls before the end of
  the declared retention period.
- **Enforcement** (`lab.enforce_retention`, one call at the top of each route):
  - Export: `POST /cases/{id}/exports` and `POST /cases/{id}/redactions/{d}/export`.
  - Sharing: `POST /cases/{id}/exhibit-packages`.
  - `refuse` answers 409 `retention_refused`. `warn` answers 409 `retention_ack_required`
    until the request is sent again with `?retention_ack=true`. After the retain-until date
    both are refused (`retention_period_ended`). No policy: unchanged behaviour.
  - Each refusal, each unacknowledged warning and each acknowledgement is recorded
    (`retention_enforced` with action, outcome, rule code and policy revision) before anything
    is built.
- **Audit**: `lab_request_submitted`, `lab_request_updated`, `lab_request_transitioned`,
  `lab_run_started`, `lab_run_retried`, `lab_run_cancelled`, `retention_declared` and
  `retention_enforced`. They carry ids, states, role labels, codes and counts. The requester,
  question, assignee and policy reference go in as SHA-256 only. They show in the case history
  with their own sentences, and each request page lists its own trail entries.
- **UI**: a "Lab" entry in the site navigation (beside Cases).
  - `/lab`: counts line and the labelled "Lab queue" table, one request per row, with links to
    the request and to the case workspace. "New request" registers one (case, requester,
    priority, due date, question, exhibits from the case manifest).
  - `/lab/{case}/{request}`: the request's facts with exhibit links into the case workspace
    Evidence tab, the next steps as buttons that name the role they are recorded under,
    priority and due date edits, "Processing runs" (start a run from files; runs table and one
    items table per run with the failure history; Retry failed, Cancel), "Retention policy"
    (current revision, what it does now, declare a new revision, revisions table) and "Request
    trail".
  - "Export selected" and "Build exhibit" in the case workspace show the refusal or warning.
    A warning offers "Acknowledge the warning and download (recorded)".

## Decisions

- **Storage** is inside the case directory (`<case>/lab/requests.json`, `<case>/lab/retention.json`),
  so requests and policy are deleted and expired with the case, and the cross-case queue reads
  each case. No `case.json` field was added.
- **Contracts**: the stored types are a new module, `schemas/lab.py`. No existing schema module
  was edited and no hashed Phase 01 contract changed. Wire types are in `transport_lab.py`.
  `CaseEvent` gained optional fields for the new events, which is additive.
- **Role labels** (requester, lab manager, examiner, custodian) are declared labels, checked
  against the transition table and recorded in the trail. They are not authorization
  (single-user tool; multi-tenant auth is out of scope).
- **Export versus sharing**: a case export and a redacted-copy export are "export"; an exhibit
  package (material packaged for another party) is "sharing". An ended retention period refuses
  both: material past its period is due for disposal, not release.
- **The acknowledgement** is a query parameter, so no existing request body changed.
- **Run status** maps the batch state: open = awaiting input, processing = running, complete =
  succeeded, complete with errors, cancelled, abandoned.
- **Visual pattern**: the Lab pages reuse the cases-page panels and the intake queue's table
  style (labelled tables, one item per row, text-link actions, no chips or stripes). The page
  is new, so there is no "before". Screenshots: `lab-queue.png`, `lab-request-runs.png`,
  `lab-retention.png` (written by the e2e spec when `CASE_SHOTS` is set).

## Known limits

- No custody events, transfers, receipts or inventory whereabouts (rest of LE01). No holds,
  purge review or restore (LE03), and no idempotency keys or job API beyond intake (LE04).
- A run is an intake run only. Other processing kinds have nowhere to run yet.
- Retry re-reads failed items as they are. A failure that needs a field mapping or a
  declaration is still fixed in the case workspace's intake queue.
- The queue reads every case's files on each request. This is fine for a local lab but is not
  indexed.
- `retain_until` refuses release after the date but deletes nothing; case deletion still
  follows the case's own `retention_days`.
- Role labels can be chosen freely by whoever uses the tool. They record intent, not identity.

## Tests

- `tests/test_lab_rules.py`: transition table, retention decisions (including the last day of
  the period), run-status mapping and contract invariants.
- `tests/w1_g_api/test_lab.py`: full lifecycle with roles in the trail and no free text in the
  trail or logs; transition rules and stale revisions; validation and missing exhibits; queue
  order across two cases with overdue, priority and due date; a run over a real intake batch
  with one committed and one failed item, a retry with two failures in the history, queue
  throughput and cancel; undeclared inputs refused; export refusal and its record; the warning
  and acknowledgement; sharing refusal (exhibit package and redacted-copy export) and the end of
  the retention period; request text withheld from the queue during a review session.
- `tests/w1_g_api/test_review_sessions.py`: the new case routes are classified (refused during a
  session).
- `apps/web/e2e/lab-requests.spec.ts` (live API): the request lifecycle through the UI with a
  processing run and a retry, ending in the queue and the case workspace; the retention refusal
  in the workspace's "Export selected", and the warning acknowledged.

## Fix: retry history read as one snapshot (main CI, 2026-12-20)

Main CI failed `lab-requests.spec.ts:69` after #86 (which touched no lab code). A read built the
run's failure history from the audit trail first and read the intake batch after. When the
intake worker failed the retried item in between, the response showed the item failed again,
its history with one failure, and the run no longer running, so the page never read it again.
Locally the worker usually finished first or later, so the spec passed; on the CI runner it
landed in the gap every time. The lab reads (request, list, queue) now take the audit trail and
the batches under the store lock, the same lock the worker holds while it writes a failure's
audit entry and the batch. `test_retry_history_matches_the_item_state_when_the_retry_fails_during_a_read`
runs the worker in that gap and fails without the fix. The spec was right and is unchanged.
