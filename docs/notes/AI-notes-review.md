# AI-NOTES: evidence-first review of case notes

Brief: the "Evidence-first review of case notes" section of
[agent-investigator.md](../roadmap/agent-investigator.md). Base: `origin/main` (PR #100). Built
on AI-1 jobs, LeadDraft v2 and AI-3 review, and works with the deterministic baseline. A model
agent (lane `ai-model-agent`) plugs in through the same interface.

## What was built

- **Contract**: a new module, `packages/core/ryuzaki_core/schemas/investigation_notes.py`. No
  existing contract was edited. It defines:
  - `EvidencePassFreeze`: the job, snapshot, authorized exhibits, agent, search scope (each query
    as SHA-256), run status, tool-call log hash, and per lead its draft digest, cited refs and
    contrary refs. `freeze_digest` covers all of it except `frozen_at`. The validator refuses a
    freeze whose digest does not match its content.
  - `NotesAuthorization`: purpose (`reconcile_with_notes`), role (`case_examiner`), sources
    (case notes, artifact notes, findings, hypotheses) and exhibits.
  - `PriorRecordRef`: kind, id, revision, in-scope refs, content SHA-256 and an optional
    character span. It has no text field.
  - `ReconciliationRow`: state, basis, the lead and its refs, and the prior record and its refs.
    Validators make sure the basis matches the state, that every comparison names both sides,
    and that a `not_addressed` row names exactly one side.
  - `NotesToolCall` and `NotesReconciliation`.
- **Pass 1** is AI-1's `POST .../run`, unchanged except that it now ends by freezing
  (`investigations.freeze_evidence_pass`). The freeze is stored in the job's record, and the
  `investigation_job_run` event carries `freeze_digest`.
- **Pass 2** is built from these pieces:
  - `investigation_notes_tools.py`: `NotesTools`, with `prior_records(sources)` and
    `notes_search(query, sources)`. It returns ids, refs, hashes and offsets, never a snippet.
    Before any read, each call checks, in order:
    1. the budget;
    2. the phase: the stored record must hold the freeze this pass was opened on, re-read on
       every call;
    3. the purpose: the stored authorization must equal this one, for this case, job, purpose
       and role, and within the job's exhibits;
    4. the source scope;
    5. the snapshot pin.

    Records are cut to the authorized exhibits.
  - `investigation_reconcile.py`: the `ReconcilingAgent` protocol, `BaselineReconciler`,
    `LocalModelReconciler` and the runner. The local model reconciler accepts loopback only and
    needs a pinned revision. With no bound runtime it fails as `agent_unavailable`, with no
    fallback.
  - Routes in `investigation_notes.py`:
    - `GET .../investigations/{job}/notes-review`;
    - `PUT .../notes-authorization`;
    - `POST .../reconcile`, which runs once.

    The reconcile route has four refusals, all 409:
    - `evidence_pass_not_frozen`;
    - `evidence_pass_changed`, when the stored drafts no longer match the freeze;
    - `notes_not_authorized`;
    - `reconciliation_already_run`.

    A wider exhibit set is 422 `notes_scope_too_wide`. After the reconciliation the
    authorization is fixed. The routes are refused during an ER07 review session and are
    classified in `test_review_sessions.py`.
  - Audit events: `investigation_notes_authorized` and `investigation_notes_reconciled`. They
    hold ids, sources, per-state counts and digests, and never a query, note text, finding text
    or lead text. Each has a history sentence in `caseHistory.ts`.
- **Baseline rules** (deterministic, refs and hashes only):
  - The lead's query is searched again over the pinned evidence, giving the matched set M, and
    in the authorized notes.
  - Each structured prior record is then compared with the lead:
    - it cites two or more of the lead's originals that share one content hash: **contradicted**
      (`copies_counted_independent`);
    - it shares a citation and also cites a contrary record: **contradicted**
      (`cites_contrary_record`);
    - it shares a citation: **already recorded** (`shared_citation`);
    - it cites a matching record the lead did not cite: **independently supported**
      (`other_matching_record`).
  - A note containing every query term: **already recorded** (`note_mentions_query`).
  - A lead with no match: **not addressed** (`no_prior_record`).
  - A record no lead matched: **not addressed** (`no_evidence_finding`).
- **UI**: under Findings > Leads, the selected job now shows:
  - "Evidence pass (frozen)": frozen time, digest, snapshot, exhibits, search scope by hash,
    leads frozen, "Notes: Unreachable during this pass", and whether the stored leads still match
    the freeze.
  - "Reconciliation with notes": an authorization form (purpose stated, source checkboxes,
    exhibits), then "Reconcile with notes", the authorization facts with per-state counts, and
    the row table.

  Selecting a row (URL key `nr`) opens the inspector with three sections:
  - the comparison and its reason;
  - the evidence side: the lead through `WithheldInterpretation`, plus refs that open in
    Evidence;
  - the prior record: its kind, id and revision, "Open the record" (finding, hypothesis, the
    note's artifact, or the case notes page), and its refs.

  The component is `components/case/findings/NotesReconciliation.tsx`. It uses existing
  classes and components only, with no new CSS. The registry entry gains the `nr` state key and
  the spec.
- **Anchoring pilot (design only)**: `docs/protocols/notes-anchoring-pilot.md` and the synthetic
  fixture `tests/fixtures/synthetic_only/notes_anchoring_pilot/design.json`. It crosses four note
  conditions (absent, sparse, complete, deliberately incorrect, with the planted errors labelled)
  with two arms (evidence first, and a notes-first control) on six reserved seeds. No study was
  run and no result is reported (`results: null`).

## Decisions

- **The brief's states are used.** The roadmap says "unresolved" and the brief says "not
  addressed". The brief was followed, and "not addressed" is defined as "the accessible notes
  lack a match", as the roadmap defines an unrecorded lead.
- **Not-addressed rows go both ways.** A prior record that no lead matches is also listed (one
  side only), so the reviewer can see which notes the evidence pass did not reach. It is not
  called a missed lead, which needs independent adjudication.
- **The freeze is enforced server-side, per call.** It is not just a matter of never handing
  the agent the notes object: a tools object created early still reads nothing until the stored
  freeze exists. The test injects a pass-1 agent that tries this.
- **The authorization can be given before the run.** Notes still stay unreachable until the
  freeze.
- **The authorization lives on the job record, not on `InvestigationJob`.** AI-1's contract
  stays frozen.
- **Role is recorded and checked**, but the app has one user and no principals, so it cannot
  tell people apart (the same limit as ER07 and AI-3).
- **The case notes document cites no artifact.** It is reached only through `notes_search` and
  is never a "not addressed" record by itself.

## Known limits

- The baseline rules are weak:
  - "contrary" is AI-1's co-temporal non-match;
  - copy detection needs equal content hashes;
  - note matching is whole-word terms.

  They locate agreement for the reviewer and establish nothing. Contradictions written only in
  note prose (no refs) cannot be found without reading text, which is a job for a model agent.
- A note edited after reconciliation is not flagged. The reconciliation keeps
  `prior_records_digest` and each record's revision and content hash for comparison.
- Deletion of derived data and canaries in outbound traffic and telemetry are not covered
  beyond what this pass stores: hashes and offsets only. The canary test covers responses, the
  audit trail and logs.
- A job run before this change has no freeze and cannot be reconciled ("Not frozen": run a new
  job).
- The pilot needs a variant generator, a notes-first harness and adjudication tooling. None is
  built.
- No HANDOFF research gate applies. Nothing here computes a metric.

## Tests

- `tests/test_investigation_notes_schemas.py`:
  - the digest names the content, not the time;
  - authorization rules;
  - every row needs its sides;
  - prior records have no text;
  - unfinished runs keep no rows.
- `tests/w1_g_api/test_notes_reconciliation.py` (Harbour demo). The fixture fails on message
  text, the canary note text or the query in the audit trail, the logs or any notes-review
  response. It covers:
  - a stable freeze digest, the same across reads and across jobs apart from the job id, and
    untouched by reconciliation; an edited draft gives `evidence_pass_changed`;
  - notes unreachable in pass 1: no notes methods on the evidence tools, a canary query finds
    nothing, an injected pass-1 agent gets `refused_phase` four times, and reconciling before
    the run gives `evidence_pass_not_frozen`;
  - purpose authorization required: the purpose must be stated and correct, the scope cannot be
    wider than the job's, and a forged or wider authorization, an unauthorized source and
    out-of-scope records are refused or left out. An injected pass-2 agent cannot widen; once
    run, the authorization is fixed and the reconciliation runs only once;
  - each state and basis, including copies (unit-level `_compare`);
  - a snapshot change gives `snapshot_changed` with no rows;
  - an unbound local model fails explicitly.
- `tests/test_notes_anchoring_pilot_fixture.py`: the design is crossed, the selectors are valid,
  and there is no message text and no results.
- `apps/web/e2e/case-notes-reconciliation.spec.ts` (live API, 1280 px):
  - the frozen pass is shown;
  - the API refuses before authorization;
  - authorize, then reconcile;
  - an "Already recorded" row opens the inspector with the interpretation withheld and both
    sides' refs;
  - a reload keeps the row;
  - the authorization is fixed;
  - no sideways scroll.

  Screenshots are written with `RP_GALLERY=<dir>` (`NOTES-authorize`, `NOTES-reconciled`,
  `NOTES-inspector`).

Commands: `uv run pytest tests/w1_g_api/test_notes_reconciliation.py
tests/test_investigation_notes_schemas.py tests/test_notes_anchoring_pilot_fixture.py`;
`E2E_PORT=1900 E2E_API_PORT=1910 npx playwright test e2e/case-notes-reconciliation.spec.ts`.
