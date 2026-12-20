# AI-RT: local model runtime and deployment

Lane `ai-local-runtime`. Plan: docs/roadmap/local-ai-deployment.md (items 2 and 4). It runs no
model and reports no metric. The evaluation status of every registered model is `unevaluated`.

## What was built

- **Contracts** (`packages/core/ryuzaki_core/schemas/local_model.py`, new module,
  `local-model-v1`). `ModelRegistryEntry` holds the HF id, the 40-hex revision, every file with
  SHA-256 and size, the weights file, licence, purpose, configured context, the served name and
  the evaluation status (default `unevaluated`). A release-gate status requires
  `evaluation_run_id`, and `trust_remote_code` is fixed to False. The chat exchange types are
  `ChatMessage`, `ToolSpec`, `ToolCall`, `ChatBudget`, `ChatResponse` and `AnsweredBy`.
- **Client interface for `ai-model-agent`**
  (`apps/api/ryuzaki_api/model_runtime/client.py`):
  `ChatClient.chat(messages, tools, budget) -> ChatResponse`. It raises `RuntimeUnavailable`,
  `PinMismatch`, `InputOverBudget` or `MalformedResponse`, and every error message is free of
  prompt and response text. Get one with
  `model_runtime.service.local_chat_client(settings, case_id)`.
- **Registry** (`model_runtime/registry.json`). It has one entry, `ggml-org/Qwen3.5-4B-GGUF` at
  `8d43d974efc48399cb58957ad49c8b26bf5a109c`, `Qwen3.5-4B-Q4_K_M.gguf`, apache-2.0, 4,096-token
  context. This is the plan's first configuration. The revision, file SHA-256 and size were read
  from the Hugging Face API on 2026-12-20, and nothing was downloaded. `RYUZAKI_MODEL_REGISTRY`
  points the service at a different registry.
- **Pinned offline install** (`model_runtime/install.py`, `scripts/models.py`).
  - `fetch` downloads from HF at the pinned revision into staging. It checks size and SHA-256,
    then moves the files into `<models dir>/<org>--<name>/<revision>/` and writes
    `ryuzaki-verified.json` last.
  - `import` installs from an offline bundle with the same layout. It hashes each copied file
    before use. One bad file rejects that model, and folders the registry does not list are
    reported and ignored.
  - `verify` re-hashes in full.
  - `RYUZAKI_MODELS_DIR` sets the models folder. The default is data/models, which is
    gitignored.
  - Only the administrator script uses the network. The service never downloads anything.
- **Runtime adapter** (`model_runtime/runtime.py`).
  - **Endpoint:** only a bare loopback http(s) URL is accepted (no credentials or path). Proxy
    environment variables are ignored.
  - **Detection:** `/api/version` means Ollama. `/props` plus `/health` means llama.cpp, and the
    reported version is recorded.
  - **Pin check, on every call:**
    - llama.cpp must report, as its `model_path`, the installed and stamp-verified weights for
      the pinned revision. It must also list the served name in `/v1/models`.
    - Ollama's `/api/show` must name a weights blob whose SHA-256 is the registry's.
  - **Requests** carry the served name and send `X-Ryuzaki-Model-Id` / `-Revision` headers.
    They use `temperature 0` and `seed 0`.
  - **Replies:** the `model` field must be the served name, or the call is refused. The
    `AnsweredBy` record holds the runtime, its version, the reported model, the pinned id and
    revision, and the weights hash.
- **Boundaries.**
  - `RYUZAKI_MODEL_DEPLOYMENT=workstation` is the default and is meant for one examiner.
    llama.cpp may reuse its prompt cache.
  - `agency_server` is a shared runtime on the same host as the API. It sends
    `cache_prompt: false`, so no prompt prefix is reused between requests.
  - Both modes accept loopback endpoints only. A remote inference server needs the plan's
    separate administrator gate and is not built.
  - Each case gets its own metadata-only request log at
    `<case dir>/model_runtime/requests.jsonl`, which is deleted with the case. It records
    counts, characters, tokens, latency, finish reason and outcome, but never text. A canary
    test checks this.
- **Settings**:
  - **Environment variables:** `RYUZAKI_MODEL_ENDPOINT`, `RYUZAKI_MODEL_REVISION` (these fill
    the existing `investigation_model_endpoint` and `_revision`), `RYUZAKI_MODEL_REGISTRY`,
    `RYUZAKI_MODELS_DIR` and `RYUZAKI_MODEL_DEPLOYMENT`.
  - **Route:** `GET /v1/settings/models` is read-only and never returns the endpoint URL. It is
    not case-scoped, so the ER07 review-session table needs no entry.
- **UI**: Settings > Models and tools has a new "Local language models" panel
  (`components/settings/LocalModelsPanel.tsx`):
  - the runtime and its version, readiness and deployment;
  - one row per registered model: id and served name, revision, install state, evaluation
    status, and availability with the reason;
  - an expandable block with the full revision, licence, context, purpose, every file with its
    SHA-256, and the three steps that turn it on (install, serve on loopback, select).
- **Fake runtime** (`model_runtime/fake_server.py`): a deterministic llama.cpp/Ollama fake that
  serves scripted replies, for tests and e2e. CI touches no real model.

## Decisions

- The pin is the configured revision resolved to exactly one registry entry. The model id comes
  from the registry, so no new setting was needed.
- Weights are re-verified by stamp and size, not a full re-hash, on each request. A full
  re-hash of 3 GB per call is too slow. Run `scripts/models.py verify` to re-hash.
- llama.cpp must run with `--alias <served_name>` so its replies name the pin.

## Not done / limits

- `LocalModelAgent` (`investigation_agents.py`, owned by `ai-model-agent`) is not wired to this
  client here. That lane binds `propose` to `local_chat_client`.
- No benchmark was run: no latency, memory or quality numbers, and no hardware sizing. Moving a
  model's evaluation status beyond `unevaluated` needs a frozen-gate run under
  `artifacts/runs/<run_id>/`. Runs on development families only can set `dev_only`.
- The adapter cannot check runtime-side logging. Start llama.cpp without `--verbose` and Ollama
  without `OLLAMA_DEBUG` so that no prompts reach their logs.
- Signed offline updates and rollback (plan item 4) are not built. The bundle import verifies
  hashes against the committed registry, so the registry's own integrity rests on the code
  review of that file.
- The plan's egress tests (DNS canaries and so on) are not built. Loopback-only endpoints and
  ignored proxy settings are the only egress controls here.

## Tests

    uv run pytest tests/test_local_model_schemas.py tests/ai_runtime -q
    cd apps/web && E2E_PORT=1601 npx playwright test e2e/settings-local-models.spec.ts --workers=2

Set `AI_RT_SHOTS_DIR=<folder>` to save screenshots (opt-in).
