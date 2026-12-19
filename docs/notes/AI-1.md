# AI-1: scoped investigation job and deterministic baseline

Slice 1 of [agent-assisted investigation](../roadmap/agent-investigator.md), within the
boundaries of the [local AI deployment plan](../roadmap/local-ai-deployment.md) (item 4).

## What was built

- **Contracts** in a new module, `packages/core/ryuzaki_core/schemas/investigation.py`. No
  existing schema module was edited.
  - `InvestigationJob` is pinned to the case, `snapshot_id`, the authorized exhibit set, the
    `AgentSpec` (kind, version, and a model revision for local models), the tool schema version
    (`investigation-tools-v1`), the frozen `InvestigationBudget` (tool calls, records returned,
    bytes returned, wall ms) and the objective (question plus optional RP04 queries).
  - `InvestigationToolCall` is one log entry. It holds the tool, outcome, exhibits asked for,
    record and byte counts, the SHA-256 of the canonical parameters (a query is hashed) and a
    digest of the ordered result refs. It holds no text.
  - `InvestigationRun` holds the status, the inconclusive reason, the ordered tool-call log, the
    spend, `n_leads` and `leads_digest`.
  - `LeadDraft` has a question, scoped claim, observed facts (`ArtifactRef`s), uncertainty,
    supporting refs, contrary refs, an alternative explanation, a discriminator and a status of
    `draft` or `unresolved`. Its validators require that every ref belongs to the lead's case,
    that a draft cites observed facts and supporting refs, and that no ref both supports and
    contradicts. `draft_digest()` is there so AI-3 can invalidate a review when a draft changes.
    No field marks a draft as verified.
- **Read-only tools** (`apps/api/ryuzaki_api/investigation_tools.py`): `search`,
  `artifact_lookup`, `timeline` and `relationships`. They call the same code as the workspace
  routes: RP04 `_execute` (without storing a workspace search run), the Evidence table's
  `scope_rows`, and Communications `_view`. They read the case through `CaseStore.get`, so ER07
  blinding applies. Every call checks four things before any read, in this order:
  1. budget;
  2. case;
  3. pinned snapshot;
  4. authorized exhibits.

  Results are cut to the remaining record and byte budgets. There is no DB, filesystem or
  network handle and no write.
- **Agents** (`investigation_agents.py`):
  - `BaselineAgent` (`search-rules-v1`) is deterministic. For each query it runs search, then a
    lookup of up to 20 hits (taken round-robin over exhibits), then the timeline window around the
    dated hits (non-matching records there become contrary refs, with exhibits that have no hit
    listed first), then relationships of the account with the most hits. Matches with the same
    `view_sha256` are copies and count once. A lead is `draft` only when two or more distinct
    texts match; otherwise it is `unresolved`. If there are no hits, or no draft lead, the job is
    INCONCLUSIVE.
  - `LocalModelAgent` is the adapter for the same tools. It accepts loopback endpoints only and
    needs a pinned model revision. It is off by default
    (`Settings.investigation_model_endpoint` / `_revision`). No runtime ships with it: run with
    no `propose` binding, it fails explicitly (`failed` / `agent_unavailable`) and never falls
    back.
- **Routes** (`investigations.py`, `transport_investigation.py`):
  - `POST /v1/cases/{id}/investigations` creates a job.
  - `POST …/{job_id}/run` runs it once; a second call returns 409 `investigation_already_run`.
  - `GET …/investigations[/{job_id}]` returns jobs.
  - `GET …/{job_id}/leads` returns leads, labelled "Draft, not verified".

  Jobs are stored in `<case>/investigations.json` (0600, atomic, deleted with the case). Two
  events are audited, `investigation_job_created` and `investigation_job_run`. They record ids,
  versions, budget, counts, `objective_sha256`, `leads_digest` and `tool_calls_sha256`. They
  never record the question, a query or lead text.
- **UI** (`components/cases/InvestigationPanel.tsx`) is an "Investigation" section on the
  Overview tab, marked EXPERIMENTAL. It has a New job form (question, optional queries,
  exhibits) that creates and runs the job. Below that are the jobs table (one row per job:
  created, question, agent, exhibits, status and reason, tool calls of budget, records read,
  leads) and the selected job's leads table (lead, status "Draft, not verified" or "Unresolved,
  not verified", claim, supporting and contrary counts). A details fold per lead holds the
  uncertainty, alternative, discriminator and ref lists, and each ref opens in Evidence. It
  reuses the existing module and table styles and adds no CSS. Screenshots:
  `RP_GALLERY=<dir>` on the e2e spec (`AI1-new-job`, `AI1-leads`, `AI1-lead-details`).

## Decisions

- The baseline's lead text is a fixed template over metadata: exhibit ids, counts, UTC times,
  the query's hash prefix, and the account label the workspace already shows. It never quotes
  evidence. Every number in a lead comes from a tool result in the same run.
- "Contrary" in the baseline means co-temporal records that do not match, so they fail to
  corroborate the lead. The discriminator says so. It is a weak, rules-level notion, kept so that
  the slot is filled honestly. A model agent or the reviewer can do better.
- A changed snapshot drops all drafts from that run (`inconclusive` / `snapshot_changed`). A
  spent budget keeps the drafts made before it ran out (`budget_exhausted`).
- `leads_digest` includes the `job_id`, because each lead names its job. The determinism test
  compares two jobs' tool-call logs and leads with `job_id` removed.
- A job runs only once, so a rerun is a new job with its own pin. Reproducing a run means
  comparing the two logs.
- Two audit event names were added, to `cases._CASE_EVENTS` and `transport.CaseEventName`, plus
  the matching history line in `caseHistory.ts`.

## Known limits

- There is no executable link recipe or replay runner yet (slice 2), and no counterfactual
  snapshot.
- There is no reviewer verification (that is AI-3, on `LeadDraft`).
- There is no notes pass, and no canary or egress test beyond the loopback check. A network
  boundary is still needed in deployment, because the runtime's local-only switch is not one.
- The baseline does not read evidence text, so it cannot test entailment or meaning. It only
  locates, dates and de-duplicates term matches. Unsupported identity attribution cannot arise
  because the baseline never names a person, but this slice does not test that for a model agent.
- Derived questions without queries use the question's words of five or more letters, at most
  six. This is a crude default that mainly exists so the baseline can run without queries.
- Wall time is measured but is not part of the determinism check.
- Nothing here needs Codex evaluation yet. The autonomous-discovery benchmark (frozen budgets,
  held-out case families, model tiers) is future work in the roadmap.

## Tests

- `tests/test_investigation_schemas.py`: contract rules.
- `tests/w1_g_api/test_investigations.py` (Harbour demo): leads with supporting and contrary
  refs that resolve, determinism, scope (exhibit-restricted job and an unknown exhibit), no-hit
  and no-query INCONCLUSIVE, the call and record budgets, snapshot pinning, local model off by
  default and failing explicitly, loopback-only endpoints, and direct tool refusals
  (out-of-scope, other-case, invalid query, stale snapshot). It also checks that an adapter
  cannot widen its scope. No demo text may appear in responses, the audit file or the logs.
- `apps/web/e2e/case-investigation.spec.ts` (live API): create and run in the UI, then the jobs
  table, the leads table labelled "Draft, not verified", the details, a supporting ref opening
  in Evidence, and reopening.
