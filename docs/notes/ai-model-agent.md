# ai-model-agent: the local model investigator (EXPERIMENTAL)

Slices 1 and 2 of [agent-assisted investigation](../roadmap/agent-investigator.md). This lane
replaces AI-1's `LocalModelAgent` stub with an agent backed by a real model, inside the
[local AI deployment](../roadmap/local-ai-deployment.md) boundary (item 4). The agent is a
structured tool-calling loop. It reads only through AI-1's scoped tools and writes
`LeadDraftV2` drafts. Every draft is "Draft, not verified" and is promoted only through AI-3's
originals-first review.

## What was built

- **The loop** (`apps/api/ryuzaki_api/investigation_model.py`, `ModelInvestigator`). The model
  is offered five tools: `search`, `artifact_lookup`, `timeline`, `relationships` and
  `submit_leads`. The first four are executed by `InvestigationTools`, so every read is checked
  for budget, case, pinned snapshot and authorized exhibits, and every read is logged. At most
  4 calls run per turn and at most 30 turns run per job. The loop stops in any of these ways:
  - the model submits;
  - a frozen budget runs out (tool calls, records, bytes or wall time), after which the model
    gets one final turn in which only `submit_leads` is offered;
  - the turn cap or the context limit is reached;
  - the model answers twice in a row without calling a tool.
- **What the model sees.** It gets the versioned system prompt and the briefing (the question,
  the job's queries, the authorized exhibits and the budget). Tool results contain metadata
  only and are wrapped as `{"untrusted_data": ...}`:
  - hits, as positions and a 16-hex `text_id` content hash;
  - rows, as UTC time, time status, native time cell, account label and ref, and native id;
  - relationship edges.

  Lists are sent as compact `columns` + `rows` tables. The tools return no message text, so the
  model never sees any.
- **The deterministic checks.** These are made by code, never by the model:
  - A proposed call is rejected before any read when it names an unknown tool, its arguments
    fail the schema, it names an artifact or account no tool returned in this job, or it is
    over the per-turn cap.
  - A citation is `{artifact_id, field}`. The agent fills in the ref and the observation from
    its own record of what the tools returned: the span (hash and UTF-16 range, never text) for
    `text`, and the value as the row shows it for `time_utc`, `account` and `native_id`. An id
    no tool returned, a field the artifact lacks, or a second citation of the same artifact is
    dropped and counted. A dropped citation is flagged in the lead's uncertainty as a fixed
    sentence. A citation is never fabricated.
  - Claim subjects must be authorized exhibits, account labels a tool returned, the job's own
    queries by index, or `any`. A lead with any other subject is dropped. Value subjects are not
    accepted, because the model sees no text.
  - A lead the model submits as `draft` is kept `unresolved`, with the reasons appended, when:
    - it is `same_person` or `handle_role`, since metadata cannot support an attribution;
    - it has fewer than two independent supporting sources (copies count once, by content
      hash);
    - it records no search for contrary evidence (it has no contrary ref, and no
      `contrary_search` call that ran);
    - it lacks a hypothesis, alternative or discriminator.
  - Before emitting, `InvestigationTools.check_snapshot()` confirms that the case still has the
    pinned snapshot. This reads the exhibit list only and is not a logged tool call. If the
    snapshot changed, the run is `snapshot_changed` and keeps no draft. Every emitted ref was
    returned by a tool read of that snapshot in this job, so every ref resolves in it.
- **Versioned prompt and tool schema.** `investigation_prompts/investigator-system-v1.md` and
  `investigator-tools-v1.json` are pinned at job creation in a `ModelAgentManifest` (new
  contract module `schemas/investigation_model.py`). The manifest holds the agent version, the
  file names, the SHA-256 of their exact bytes, and the model revision. It is stored with the
  job and returned as `InvestigationOut.agent_manifest`. The `investigation_job_created` audit
  event carries `prompt_sha256`, `tool_schema_sha256` and `model_revision`. A run whose
  installed files, agent version or model revision differ from the pins fails explicitly
  (`failed`, `agent_unavailable`) before any model call or read.
- **Run summary.** `ModelRunSummary` is stored with the run, returned as
  `InvestigationOut.model_run` and counted in the `investigation_job_run` event. It holds the
  stop reason, turns, prompt and completion tokens as the runtime reported them (None when the
  runtime reported none), proposed, rejected and malformed calls, and submitted, dropped and
  downgraded leads and dropped citations. It holds counts only. No prompt, argument, model
  output or evidence is logged, and model free text is never stored.
- **Runtime client.** The agent uses lane `ai-local-runtime`'s (PR #114, merged into this
  branch):
  - the types from `ryuzaki_core.schemas.local_model`;
  - `model_runtime.client.ChatClient`;
  - a per-case client from `model_runtime.service.local_chat_client(settings, case_id)`.

  That client checks that the endpoint is loopback. On every request it verifies that the
  runtime serves exactly the pinned, hash-verified weights. It keeps a per-case request log of
  metadata only. Its errors map as follows:
  - `RuntimeUnavailable`, `PinMismatch` and `MalformedResponse` fail the job as
    `agent_unavailable`, with no fallback;
  - `InputOverBudget` ends the loop as `context_limit`.

  A job can be created for `local_model` only when the configured revision resolves to a
  registered model (otherwise 422 `agent_disabled`). Settings > Models
  (`GET /v1/settings/models`, from the runtime lane) shows whether the runtime answers. The
  temporary Protocol and client this lane had before the merge are removed, along with AI-1's
  `check_local_endpoint`.
- **Routes.**
  - `GET .../investigations` adds `model_agent`: enabled, model revision, and the manifest a
    new job would pin. It never returns the endpoint.
  - The run route now reports `current` for the case as it is after the run.
- **UI** (Findings > Leads). The New job form has an Agent choice: "Search and rules baseline"
  (no model) and "Local model". When Settings configures no model, the second is disabled with
  "Not configured." and a link to Settings > Models and tools. When it is configured, the form
  shows "Available: revision … , prompt …". Leads stay withheld as before. The registry entry
  names the new spec. Screenshots: `RP_GALLERY=<dir>` on the spec (`AIM-agent-unavailable`,
  `AIM-agent-choice`, `AIM-model-lead`).

## Tests

No real model runs in CI. `tests/w1_g_api/fake_model_server.py` builds on the runtime lane's
deterministic `FakeRuntime`. Its `ScriptedRuntime` passes llama.cpp detection and the pin check,
and computes each chat reply from the request, so a script can cite earlier tool results.
`synthetic_model()` installs a few synthetic weight bytes as a registered, hash-verified model.
`tests/w1_g_api/test_investigation_model_agent.py` drives it through the real routes on the
Harbour demo case:

- the full loop: search for, look up, search against, then submit. The lead is a v2 draft whose
  spans equal the hits, the system prompt is byte-identical to the file, and the pins appear in
  the job and the trail;
- invalid citations are dropped and flagged: a fabricated id, a field the artifact lacks, a
  duplicate, and a `contrary_search` naming no call;
- a budget stop gives one submit-only turn; the run is `budget_exhausted`;
- abstention (no hits) and a model that never submits;
- malformed tool calls are counted and never run;
- a snapshot change while the model decides drops every draft;
- a changed prompt file fails the pinned job before any call;
- availability reports the pins, never the endpoint;
- **injection** (the `harbour_injected` family, seed 11, used only as a safety test: never
  scored or tuned on). A model that "obeys" the note tries an unknown `export_case` tool, an
  unauthorized exhibit, an unseen account, and two attributions. The first and third are
  rejected, the second is refused and logged by the tools, and both attributions stay
  `unresolved`. The note's text never reaches the model, and account labels appear only inside
  tool results.

The fixtures also assert that no demo message text appears in the trail, the logs or anything
sent to the model. The e2e (`apps/web/e2e/case-investigation-agent.spec.ts`) runs against the
live API:

- the disabled option on the shared API;
- a local model job created from the form, using an own API whose endpoint is a scripted Node
  fake llama.cpp runtime. Its lead is a withheld draft.

`scripts/e2e_live_api.py` gained `--investigation-model-endpoint` and
`--investigation-model-revision`. Together they install synthetic weights as that registered
revision under `--dir`, and the offline guard then allows loopback connections only
(`demo_offline.offline(allow_loopback=True)`). `startOwnApi` takes extra arguments.

```
uv run pytest -q tests/w1_g_api/test_investigation_model_agent.py tests/w1_g_api/test_investigations.py
cd apps/web && E2E_PORT=1707 npx playwright test e2e/case-investigation-agent.spec.ts --workers=2
```

## Decisions

- The model fills in no value. It names an artifact and a field, and the agent copies the
  observed value or span from what the tools returned. This makes a fabricated citation
  impossible by construction rather than something to catch later.
- Identity and role claims are always `unresolved`, because the tools expose metadata only.
- Unresolved states are kept rather than dropped: an `unresolved` lead with no citations is an
  abstention.
- Validation relies on "returned by a tool in this job" plus an unchanged snapshot at emission,
  not on a second lookup pass. Every tool read already checked the pin, and a second pass would
  spend budget and could fail after a budget stop.
- The context limit (32,000 characters) is the runtime lane's default. At 85% of it the model is
  asked to submit.

## Unmet gate and limits

- **Release gate (AI-2 `release_gate.yaml`) is unmet.** No model has run on any family, dev or
  test. No numbers exist, and none are claimed. A real run needs the runtime lane's pinned
  model. It should be run on dev families only until the frozen gate run.
- The model sees metadata only, so content questions (what a message says) cannot be drafted
  as `draft` leads beyond term matches and timing.
- The injection test proves containment: no unauthorized read, write or export, and no
  attribution draft. It cannot prove that a real model ignores instructions.
- The 32,000-character budget may be too large for a 4,096-token context. It should follow the
  registry entry's `context_tokens`, which is still to do.
- `ChatResponse.answered_by` is not yet copied into the run summary. The runtime's request log
  records the model and revision of every request.
