# Gap 9: approval-aware automation and throughput (wave 7)

Plan row: `docs/roadmap/competitor-gaps.md`, "9 · Approval-aware automation and throughput",
extending LE01/LE04 (`docs/notes/lab-requests.md`, `docs/notes/lab-custody.md`).

## What was built

- **Job spec contract** (`ryuzaki_core.schemas.job_specs`, new module; rules in
  `ryuzaki_core.job_specs`). A `JobScope` is the scoped request: case, examination request, kind
  (`intake_files`, the only kind) and declared sources (flat file name, size, SHA-256). Its
  digest is the SHA-256 of its canonical JSON. `JobSpec` holds the scope, its digest, the
  approval (role label + the digest it approved), an invalidation and the single execution
  (idempotency key, intake batch, lab run). Validators keep the approval bound to the scope.
- **API** (`apps/api/ryuzaki_api/job_specs.py`), storage `<case>/lab/job_specs.json`:
  - `POST /v1/cases/{case}/lab/job-specs` submit (examiner or lab manager). The same scope
    again returns the existing spec.
  - `POST .../{spec}/approve {scope_digest}`: lab manager only; a different digest is 409
    `scope_digest_mismatch`. An approval binds exactly the scope it names.
  - `POST .../{spec}/check {observed}` and `POST .../{spec}/execute {idempotency_key, observed}`.
    A changed or missing source invalidates the spec for good (`source_changed`,
    `source_missing`); bytes received by intake that differ from a declared digest do the same
    (`received_bytes_differ`, found on every read and before every action), so skipping the
    runner's own check does not help. Invalidation cancels the execution's intake batch, so
    nothing more is committed under a stale approval.
  - Execute opens one intake batch (every source declared with its SHA-256) and registers it as
    a lab processing run on the request (`create_lab_run`, reused). The same key again is a
    resume (200, `replayed`); another key is 409 `spec_already_executed`; a key used by another
    spec of the case is 409 `idempotency_key_reused`; the request must be in progress.
  - `GET /v1/lab/job-specs`: every spec of every case for Processing > Jobs.
  - Audit: `job_spec_submitted`, `_approved`, `_invalidated`, `_executed`, `_resumed`,
    `_run_linked`, with ids, digests, counts, codes, role labels and the SHA-256 of the key.
    Never a source name. They show in the case history.
- **Local CLI** (`python -m ryuzaki_api.jobs_cli`): `submit DIR`, `approve`, `check DIR`,
  `run DIR [--key] [--retry-failed] [--wait]`, `status`. It hashes the files, executes, sends
  each file the execution still waits for, retries failed items through the lab run, and
  prints one JSON object (ids, states, counts, digests; no file names). The default key is
  derived from the spec and its digest, so re-running the same command resumes.
- **One committed output**: intake commits each item once (RP02 two-phase commit), the execution
  is keyed, and a resume reuses the same batch and run. Crash points are covered: a batch opened
  but not recorded is never uploaded to (intake abandons it); an execution recorded before its
  run was registered gets the run on resume (`job_spec_run_linked`).
- **Throughput** (`GET /v1/lab/throughput`, `apps/api/ryuzaki_api/throughput.py`), computed on
  each read: stage latency from the audit trail (upload, check and commit, end to end, approval
  wait), failures (intake failure codes, spec invalidations), counts (jobs by status, items by
  state, specs by approval state, executions and resumes) and review-queue metrics from the AI-3
  lead reviews (open, decided by outcome, promoted, invalidations, oldest open age,
  queued-to-first-decision). Each number carries its provenance (source, event names, records,
  cases, audit sequence range) and the response names the last trail entry read. Median and
  95th percentile by nearest rank; the 95th percentile is null below 20 samples, and an empty
  stage is `unavailable` with null values.
- **UI** (Processing > Jobs): a "Job specs" table (scope digest, approval with role and time,
  status, committed count, "Approve as lab manager") and four tables, "Stage latency",
  "Failures", "Counts" and "Review queue", each with a Source column. No new navigation.

## Decisions

- One spec, one execution. A changed source or a different key needs a new spec, which needs
  its own approval. This is what makes "one committed output" checkable.
- Review queue = the AI-3 lead review queue, the only explicit review queue on main. RP05 review
  states are tags, not a queue.
- Role labels are recorded, not authenticated (single-user tool; multi-user auth out of scope).
- Throughput counts only cases on this computer; a deleted case's trail entries are left out.
- The UI layout follows the existing Jobs page (labelled tables, text-link action, no chips or
  stripes). It adds panels below the jobs table, so the owner should look at the screenshots
  before adopting it.

## Known limits

- One job kind (`intake_files`). Other processing kinds have nowhere to run yet.
- The CLI reads each file into memory before sending it (bounded by `max_artifact_bytes`).
- If an execution's batch is abandoned (idle 24 h) or cancelled, the spec cannot run again;
  submit a new spec.
- Items that need examiner input (field mapping, declaration) leave the run awaiting input; the
  CLI exits 3 and the examiner finishes them in Intake.
- Throughput reads every case's files and the whole trail on each request (not indexed).
- Lead review metrics use the stored records; a review whose snapshot changed is reopened on
  its next read, not by this summary.

## Tests

- `tests/test_job_spec_rules.py`: digest binding, flat names, source comparison, nearest rank.
- `tests/w1_g_api/test_job_specs.py`: approval binding and roles; the CLI interrupted after the
  first upload and resumed twice (one batch, one run, two exhibits; another key refused); key
  reuse across specs and a request no longer in progress; resume registering a missing run;
  retry through the lab run; invalidation by a changed source, a missing source and bytes that
  differ at intake (batch cancelled, nothing committed); the lab list and throughput with exact
  latencies, provenance and sequence ranges. No source name in the trail, logs or lab responses.
- `tests/w1_g_api/test_review_sessions.py`: the new case routes are refused during a session.
- `apps/web/e2e/lab-automation.spec.ts` (live API and the real CLI): submit, approve in Jobs, run,
  resume, invalidation, throughput tables.

Commands: `uv run pytest tests/w1_g_api/test_job_specs.py tests/test_job_spec_rules.py`;
`cd apps/web && npx playwright test e2e/lab-automation.spec.ts --project=chromium-live --no-deps`.
