# Ryuzaki — parallel execution plan

How to run this:
- The orchestrator runs waves in order. Inside a wave, every task can run as a
  separate subagent at the same time, each in its own git worktree/branch.
- Each task OWNS a set of paths. Parallel tasks never share owned paths, so
  merges don't conflict. Only W0 may edit packages/core/textstyle_core/schemas/.
- Merge all tasks of a wave into main, run `make check`, then start the next wave.
- Subagents must follow CLAUDE.md. A task is done only when its "Done when"
  items pass.
- 🧑 = human gate: the orchestrator must stop and ask the user.

Copy the original outline to docs/OUTLINE.md before starting.

---------------------------------------------------------------------------
## WAVE 0 — Contracts and skeleton (1 agent, sequential, keep it short)
---------------------------------------------------------------------------

### W0 — Repo skeleton + shared contracts
Owns: everything at repo root, packages/core/textstyle_core/schemas/, Makefile,
.github/workflows/ci.yml, .gitignore (must ignore data/, artifacts/runs/*/predictions*)
Build:
- uv workspace: packages/core, packages/eval, apps/api, apps/web (empty Next.js app).
- `make check` = ruff + mypy + pytest + `npm run lint && npm run build` in apps/web.
- Pydantic v2 schemas (schemas/__init__.py re-exports all):
  - Message(message_id, author_id, conversation_id|None, platform, timestamp_utc|None,
    text, topic|None, split|None)
  - Corpus(corpus_id, author_slot "A"|"B", messages, source_dataset)
  - Window(window_id, corpus_id, message_ids, n_tokens)
  - Pair(pair_id, corpus_a, corpus_b, label 0|1|None, difficulty:
    "random"|"same_topic"|"same_community"|"model_mined"|"positive_same_topic"|
    "positive_cross_topic", split)
  - QualityReport(eligible_messages, total_tokens, n_windows, languages,
    excluded_reason_counts: dict[str,int], warnings: list[str], sufficient: bool)
  - ComponentScore(name, version, raw_score, score_semantics, n_windows)
  - ComparisonReport(schema_version, decision "SUPPORTS"|"INCONSISTENT"|"INCONCLUSIVE",
    abstention_reason|None, components, calibrated_score|None, calibration_population|None,
    quality_a, quality_b, model_versions, limitations)
  - RunManifest (fields from outline 22A.2; unknowns allowed as None)
  - MetricRecord (fields from outline 22A.4, incl. status ok|insufficient|unavailable)
- Protocols (typing.Protocol, no implementations): Encoder.encode(windows)->ndarray,
  Scorer.score(corpus_a, corpus_b)->ComponentScore, DatasetAdapter (outline 05A.10).
Done when: `make check` is green on an empty-but-wired repo; CI runs it.

---------------------------------------------------------------------------
## WAVE 1 — Independent building blocks (run ALL in parallel)
---------------------------------------------------------------------------
Every W1 task codes against W0 schemas and uses synthetic data or mocks in tests.

### W1-A — Synthetic fixtures
Owns: tests/fixtures/synthetic_only/, packages/core/textstyle_core/fixtures/
Build: generator for ~40 fictional personas with distinct, controllable style
traits (casing, punctuation, emoji rate, abbreviations, message length) writing
on shared topics; multi-speaker chat exports in TXT and JSON; edge cases
(empty, emoji-only, quotes/forwards, bot lines, mixed language, BOM, CRLF,
two speakers with near-identical names). Deterministic from a seed.
Done when: fixtures committed, generator test proves determinism.

### W1-B — Parsing, normalization, windowing, quality gates
Owns: packages/core/textstyle_core/{ingest,normalize,windows,quality}/
Build: TXT + JSON parsers -> Message; speaker listing + explicit speaker selection
(never mix speakers); style-preserving view and PII-masked view (outline 06.4);
exclusion reasons (system/bot/quote/forward/empty/media); nonoverlapping token
windows that keep messages intact (K configurable); QualityReport with
`sufficient` flag and warnings (outline 06.7). Minimum thresholds are CONFIG,
not hard-coded truths.
Done when: tests on W1-A-style inline fixtures; property test "speaker B text
never appears in A's corpus"; shuffle-invariance test for bag features.

### W1-C — Stylometric feature registry
Owns: packages/core/textstyle_core/features/
Build: registry (name, definition, units, version) for length/rhythm,
orthographic, punctuation, emoji, function-word (English) features from outline
07.1–07.3; robust aggregation (median/quantiles); missingness indicators;
divide-by-zero guards; StylometricDistance scorer (standardized |diff|, scaler
fit API that takes train data only).
Done when: unit test per feature with hand-computed expected values; no NaN/Inf
property test.

### W1-D — Text baselines + encoder adapters
Owns: packages/core/textstyle_core/encoders/, packages/core/textstyle_core/scoring/
Build:
- CharNgramTfidf scorer (char and char_wb, ngram 2–5 configurable; fit on train only;
  vocab hash recorded).
- LUAR adapter for rrivera1849/LUAR-MUD: read the model card + remote code first,
  pin revision, record file hashes in docs/notes/W1-D.md. Batch windows into the
  episode input shape the model expects. CPU by default, inference_mode().
- STAR adapter for AIDA-UPM/star: verify its tokenizer/pooling from the card;
  do not assume sentence-transformers conventions.
- MockEncoder for tests. Pooling: mean and median of window embeddings; also
  expose window-to-window cosine matrix.
- 🧑 Gate: before first real run of remote code, print the files + hashes and ask
  the user to approve.
Done when: unit tests with MockEncoder; one slow-marked test that loads LUAR and
checks output shape/dtype/determinism on synthetic text.

### W1-E — Metrics and statistics library
Owns: packages/eval/textstyle_eval/metrics/
Build: ROC/PR curves, ROC-AUC, PR-AUC + base rate, TPR@FPR (interpolation rule
documented), EER, confusion at a fixed threshold, Brier, log loss, ECE +
adaptive ECE with per-bin n, coverage / abstention / selective risk,
author-grouped bootstrap CIs, paired bootstrap for model A vs B on identical
pairs. Zero/too-small denominators -> status "insufficient", never 0 or NaN.
All outputs as MetricRecord.
Done when: cross-checked against scikit-learn on random data; denominator edge
cases tested; bootstrap test shows grouping by author actually changes the CI
vs i.i.d. on a clustered fixture.

### W1-F — Data adapters, author-disjoint splitter, pair sampler
Owns: packages/eval/textstyle_eval/{datasets,splits,pairs}/, data/ (gitignored),
docs/dataset_cards/
Build:
- 🧑 Gate FIRST: write docs/dataset_cards/<id>.md for ConvoKit subreddit corpora
  and AnnaWegmann/StyleEmbeddingData (license, author-ID semantics, known
  issues, Reddit-pretraining-contamination risk for LUAR/STAR). Ask the user to
  mark each approved / limited / rejected before downloading full data.
- Adapters: convokit_subreddit (default for R0: pick ~6–10 subreddits with
  distinct topics), style_embedding_data, synthetic_fixture.
- Integrity audit: unique authors, exact + near-duplicate detection
  (MinHash), bot/deleted-author removal, authors with too little text flagged.
- Splitter: authors -> train/val/test (seeded, hashed manifest). Asserts: every
  author in exactly one split; no near-duplicate across splits.
- Pair sampler inside each split: positives (same/cross topic, disjoint
  messages, prefer different conversations), random negatives, same-topic
  negatives (same subreddit), length-matched negatives. Fixed size windows per
  side configurable (e.g. 10/25/50/100 messages). Frozen pair manifest + seed.
Done when: leakage attack tests from outline 09A.12 pass (duplicate author must
fail the splitter; overlapping message IDs in a pair must be rejected); a
dataset manifest with author/message/pair counts per split is produced.

### W1-G — API service against mocks
Owns: apps/api/
Build: FastAPI routes from outline 12.1 (no AWS presign yet): health, models,
parse-preview, comparisons (sync for now, behind a Scorer interface with a mock),
report, delete, demo examples. Error schema + status codes per 12.6. Request IDs.
In-memory session store with TTL. Log redaction filter + test that asserts no
message text reaches logs.
Done when: httpx tests for every route incl. 404-not-owned, 413, 415, 422.

### W1-H — Web UI against mocks
Owns: apps/web/
Build: /compare flow (two upload/paste panels, speaker selection, preflight
quality screen, report page with decision, component scores with explicit
semantics labels, quality warnings, limitations, delete button). Uses a typed
client generated from the API's OpenAPI; mock data ONLY in explicit demo mode
with a visible "DEMO FIXTURE" badge. Accessible (keyboard, no color-only meaning).
Done when: builds, Playwright smoke test through the demo flow.

### W1-I — Async pipeline + CDK (independent of the model; optional lane)
Owns: packages/workers/, infrastructure/cdk/
Build: SQS consumer with bounded concurrency, job state machine with
conditional DynamoDB transitions and fencing token, idempotency keys,
transient/permanent error classes, partial batch failure, graceful SIGTERM
drain, S3 lifecycle, DLQ. Uses Scorer interface with a mock that sleeps.
CDK stack: S3, SQS+DLQ, DynamoDB TTL, ECS Fargate API+worker, budget alarm,
NO NAT gateway (public subnets or VPC endpoints), teardown script.
Done when: LocalStack integration tests incl. failure-injection list from
outline 14.6; `cdk synth` + assertion tests. Do NOT deploy (🧑 gate).

---------------------------------------------------------------------------
## WAVE 2 — First real benchmark (R0). Mostly sequential, 1–2 agents.
---------------------------------------------------------------------------

### W2-A — Benchmark runner + artifact writer
Owns: packages/eval/textstyle_eval/{runner,artifacts}/, experiments/configs/,
scripts/run_benchmark.py, scripts/verify_artifacts.py
Build: YAML config -> run: load split/pairs -> score with each comparator ->
predictions.parquet -> metrics.json, curves.json, slices.json, manifest.json,
checksums.sha256 (layout in outline 22A.1). Run categories EXPLORE/VALIDATE/
SEALED_TEST/DEMO_FIXTURE stamped in manifest. Embedding cache keyed by
content hash + model revision.
verify_artifacts.py recomputes every metric from predictions and fails on mismatch.

### W2-B — Run R0 on validation split
Depends: W2-A. Run E0 (char n-gram), E1 (stylometry), E2 (LUAR), E3 (STAR) on
IDENTICAL validation pairs, at 2–3 window sizes. Random vs same-topic negatives
reported separately. Write experiments/notes/R0.md: hypothesis -> results
(copied from metrics.json only) -> surprises -> decision. Never touch test split.
Done when: one command reproduces it; verify_artifacts passes.

---------------------------------------------------------------------------
## WAVE 3 — Built on real results (run in parallel)
---------------------------------------------------------------------------

### W3-A — Fusion + calibration + decision policy
Owns: packages/core/textstyle_core/{fusion,calibration,decision}/
Train logistic regression fusion on TRAIN pairs (features from outline 08.4),
calibrate (Platt and isotonic) on a held-out part of VALIDATION, choose
positive/negative thresholds on validation for the target FPR, abstain on
insufficient quality or between thresholds. Ablations E4–E5. Apply rule 8 from
CLAUDE.md and record the decision in docs/decisions/ADR-fusion.md.

### W3-B — LLM zero-shot comparator (public data only)
Owns: packages/eval/textstyle_eval/llm_comparator/
Provider-neutral client, fixed prompt asking for a same/different judgment +
numeric score, on a subsample of the SAME validation pairs (public Reddit data
only, never user uploads). Record tokens, cost, latency, refusals. Compare with
paired bootstrap. 🧑 Gate: show estimated cost before running; user approves budget.

### W3-C — Workbench backend (read-only)
Owns: apps/api/textstyle_api/research/
Endpoints from outline 12A reading artifacts/ only. Every response carries
run_id, split, n_authors, n_pairs, provenance; cross-run comparisons check
compatibility (same pair manifest hash) and warn otherwise.

### W3-D — Workbench frontend
Owns: apps/web/app/research/
Run registry, run dashboard (ROC zoomed to FPR 0–5%, PR with base rate,
reliability + bin counts, score histograms by difficulty, risk-coverage),
slice explorer (insufficient slices shown as such), model comparison with
paired deltas, provenance drawer. Codes against W3-C's schema; uses a real
EXPLORE run's artifacts as test data, never invented numbers.

### W3-E — Error explorer + case inspector
Owns: packages/eval/textstyle_eval/errors/, apps/web/app/research/failures/
Failure index (FP/FN by slice, length, topic), error taxonomy from outline
09A.11, per-case feature/window diagnostics WITHOUT raw text in public mode.
Write one real failure investigation in docs/failure_analysis.md.

### W3-F — Wire real scorer into API + async worker
Owns: apps/api/textstyle_api/scoring_wiring.py, packages/workers/textstyle_workers/scorer.py
Replace mocks with the promoted model + decision policy; report shows model
revision, calibration population, abstention reason. Latency/memory benchmark
by input size bucket.

---------------------------------------------------------------------------
## WAVE 4 — Final claims (sequential, 1 agent)
---------------------------------------------------------------------------
### W4-A — Freeze + sealed test
🧑 Gate: user confirms the frozen model, thresholds and primary metric.
Run SEALED_TEST once. Then external test on a non-Reddit or consented source if
one is approved (mark Reddit results "possible pretraining overlap").
### W4-B — Docs and demo
README with real benchmark table (from artifacts only), methodology,
evaluation_protocol, model card, dataset cards, privacy, demo script; run the
5-minute acceptance demo (outline 10A.13) on a fresh clone.
### W4-C — Deploy (optional)
🧑 Gate: user approves AWS deploy and budget. Deploy, screenshot dashboards,
run chaos tests, tear down.

---------------------------------------------------------------------------
## Parallelism summary
W0 (1 agent) -> W1: A B C D E F G H I (9 agents) -> W2 (1–2) ->
W3: A B C D E F (6 agents) -> W4 (1).
Human gates: dataset approval (W1-F), remote-code approval (W1-D),
LLM budget (W3-B), sealed-test freeze (W4-A), AWS deploy (W4-C).

===========================================================================
# PHASE 2 — From validated method to a usable case tool (added 2026-11-29)
===========================================================================
Status: ✅ done · ◐ in progress · ☐ to do · 🧑 owner gate · 💰 costs money (needs approval).
Phase 1 status: 19½ of 21 tasks done (W3-E and W3-C/D finished in Wave 9). Left: the gated
W3-B (LLM budget) and W4-C (AWS deploy), in Wave 10 below.
Owner direction (2026-11-29): **frontend first, then agentic work**, both local-only. Every
Phase 1 rule in CLAUDE.md still applies.

## WAVE 5 — Calibration coverage (method)
- ✅ W5 IRC 100-known calibration band, sealed-tested and adopted (docs/notes/W5.md).
- ✅ W6 Technical email from ASF mailing lists (docs/notes/W6.md). First route (10×5 and up)
  failed validation after the 2026-12-01 audit fixes. Owner predeclared a narrower route
  (≥ 10 questioned) on 2026-12-02; frozen `profile-luar-1668bbdc` passed the sealed test on the
  locked ASF test split on 2026-12-03 (10×10 false SUPPORTS 2.4% all / 3.4% same-project;
  25×25 0.4% / 0.5%; primary TPR@5% 0.903 [0.852, 0.942], 290 people). Deployed.
  Done when: technical email is a separate calibrated population in a deployed profile.
- ☐ W7 Rename internal identifiers textstyle → ryuzaki, at the next profile rebuild
  (docs/backlog/rename-identifiers.md).
- ◐ W8 More calibration writers for thin populations (SMS: 25 calibration authors). Free-source search done
  2026-12-06: none usable as is; owner options listed in docs/backlog/calibration-data.md.
  🧑 approval per new source (docs/backlog/calibration-data.md).

## WAVE 6 — Robustness and red team
- ✅ X20 Style forgery against LUAR (experiments/notes/X20.md, predeclared): C2 false SUPPORTS
  11/40 = 27.5% [15, 42.5], in the report limitations. LUAR-vs-STAR disagreement flagged 75%
  at 5% false alarms, in sample only: defence criterion not met, no gate.
- ◐ X20b Out-of-sample test of that detector (experiments/notes/X20b.md, predeclared
  2026-12-01): rule frozen on X20's authors, applied once to 59 fresh val targets + 2
  genuine-only authors (val eval half nearly used up by X20, so both calibration halves).
  Plan, code and dry-run manifest done; generation (~13–20 h GPU) waits for 🧑 approval and a
  free GPU. Pass → proposed gate, fresh validation, 🧑 freeze; fail → no gate.
- ✅ X18 Topic-overlap warning (wired into the report).
- ◐ Community homogeneity: tight groups write alike (docs/backlog/community-homogeneity.md).
  Steps 1–3 done on existing data (community slices; S-norm X4/X5; within-community scaling X24,
  not shown to help). Steps 4–5 need a community dataset and an owner decision.

## WAVE 7 — Case workspace (frontend) · owns apps/web/app/mock/workspace → apps/web/app/(workspace)/, components/workspace/
Every major screen ends with a blind Playwright review (visual, examiner, accessibility) and an
e2e test. Synthetic data only in fixtures.
- ✅ F1 Clickable mock with three blind reviews applied (docs/notes/web-workspace-mock.md).
- ✅ F2 Real file intake: Add files → /v1/parse-preview (WhatsApp, Discord, Telegram, email,
  chat), with counts, dates, SHA-256 and never text.
- ✅ F3 Case storage on this machine: a case holds its files, choices and notes, with retention
  and delete controls. No message text in logs (rule 4). Case notes panel in the workspace:
  explicit save, save time, unsaved-change warnings, `note_saved` audited by revision, length
  and hash only (docs/notes/F3.md).
- ✅ F4 Rules from the deployed profile: GET /v1/models/{profile}/rules; the workspace reads
  them (and falls back to a labelled built-in copy when the service is off). Each file's kind of
  writing comes from the register gate (docs/notes/F4.md).
- ✅ F5 Compare runs the validated pipeline on the two uploaded files and opens a report
  view in the workspace's own style (docs/notes/F5.md).
- ✅ F6 Account preview (examiner only, local) and alias linking, always user-confirmed
  (docs/notes/F6.md). F6b: the examiner can opt in, per comparison, to pool linked accounts into the
  known or questioned side ("Include linked accounts (your assumption)"); gates run on the pooled
  sample, an account is never on both sides, and the report and audit say it is their assumption.
- ✅ F7 "Review removed text" for cleaning (docs/notes/F7a.md), and a field-mapping screen for
  unknown formats (docs/notes/F7b-A4.md). Blind visual, examiner and accessibility reviews done
  (2026-11-30); fixes and owner-approved polish applied.
- ✅ F8 Case audit log view, and export of the comparison setup and report (docs/notes/F8.md).
- ✅ F9 The case workspace is the main screen at `/` (owner, 2026-12-01); its report is at
  `/report/<job>`. Old `/mock/workspace` links redirect. The classic flow stays at `/classic`,
  `/compare` and `/demo/*` (retire only if the owner asks).
- ✅ F10 Examiner tags on case files: add/remove short labels per file, chips on the cards,
  filter by tag; saved with the case, audited as `file_tagged`/`file_untagged` (tag hashed).
  Labels only: never used in scoring or gates (docs/notes/F10.md). Owner approved the look and hashed-tag history 2026-12-06.

## WAVE 8 — Agentic case preparation · local model only, no paid API · owns agent/, apps/api/textstyle_api/agent_*.py, workspace agent panel
Principles (outline Mode F + docs/backlog/forensic-scope.md):
- The model only **proposes**. Deterministic code resolves names, files and scope; the
  examiner **approves**. Agents never assign a probability or change a calibrated score.
- By default the model sees structure only (the request, file names, account names, counts),
  never message text. Anything that reads content is opt-in, recorded, and 🧑 approved first.
- Runs locally: Qwen2.5-7B-Instruct-4bit (Apache-2.0, pinned) via MLX; the 1.5B is a fast
  fallback. The scope guard always refuses population search ("who wrote this?").
- Every proposal, approval and edit goes into the case audit trail.
Tasks:
- ✅ A1 Request → proposed plan: X15 (7B: 97% template set, 87% independent held-out set,
  0 unsafe), agent/server.py, POST /v1/plan.
- ✅ A2 Agent panel in the workspace: type a request, see the proposed questioned and known
  accounts, files and gate pre-checks, then Approve / Edit / Reject. Approve fills the question
  bar; nothing runs without a click.
- ✅ A3 File descriptions: one sentence written by the local model from the file's facts only
  (format, accounts, counts, dates), shown next to those facts. Built and tested with a stand-in
  model (docs/notes/A3.md). Real 7B trial (docs/notes/agent-real-model-trial.md, artifacts/analyses/agent_trial-4e3cb932): 11/18
  synthetic sentences passed the checks at first; 18/18 after the 12-01 prompt fixes (again 18/18 on
  2026-12-05). Off by default until A8 passes. Content summaries: later,
  opt-in, 🧑 (examiner bias risk).
- ✅ A4 Field-mapping proposals for unknown formats: the model sees field names, types and
  redacted sample rows and proposes a mapping; deterministic code applies it; the examiner
  previews and approves; the mapping is saved with the case. Built and tested with a
  stand-in model plus a labelled rule-based fallback (docs/notes/F7b-A4.md). Real 7B trial: 10/14
  synthetic layouts used as proposed, the other 4 rejected and replaced by the rules; final
  author and text right in 14/14 (docs/notes/agent-real-model-trial.md). After the 12-01 fixes:
  12/14 used (2 caught by the safety check, rules used), 14/14 right (again on 2026-12-05).
- ✅ A5 When a gate blocks, suggest comparable alternatives (e.g. other files of the same kind).
  The rules are deterministic; the agent only phrases them. Deterministic suggestions done
  (docs/notes/A3.md). Assistant phrasing built: POST /v1/alternatives-phrasing; the local model
  may only reorder and reword each suggestion's line (exhibit, file, count kept verbatim; no
  added numbers, exhibits or files; no claim or identity words), labelled when used; tested
  with a stand-in (docs/notes/A5.md). Real 7B trial: 12/12 rewordings passed (12-01 and again
  2026-12-05 with the GPU free, p50 1.7 s; docs/notes/agent-real-model-trial.md).
- ✅ A6 Alias suggestions across files (bob / bob_ / display name vs address), user-confirmed.
- ✅ A7 Skeptical-reviewer pass: a second prompt challenges the plan (topic overlap, quoted text,
  templates, possible AI text) and produces warnings only. Built: POST /v1/plan-review with 11
  deterministic structure-only checks (same conversation, time gap per X21/X22, quote removal,
  register, links, bot or shared names, near-minimum sizes, AI-era dates), shown under the
  proposal and in the question's checks, recorded as `plan_reviewed` (ids only). The local model
  may only reorder and reword, and is tested with a stand-in (docs/notes/A7.md).
  Real 7B trial: 10/11 rewordings passed the checks, 11/11 after the 12-01 fixes and on 2026-12-05
  (docs/notes/agent-real-model-trial.md). Off by default until A8 passes.
- ◐ A8 Agent evaluation before default-on (≥ 95% correct, 0 unsafe). Two independent sets:
  A8 (187) and A8b (253). The agent now sees accounts per file and the model's scope reading can
  refuse (docs/notes/A8.md). A8b (confirmation): 209/253, 8 unsafe (was 151/253, 31); X15 sets
  97/100, 27/30, 29/30. A8c blind (260, 2026-12-05): 199/260, 8 unsafe. Gate still FAILS: agent stays
  off by default. Fixes for those (027add4) helped seen sets, but blind A8d (2026-12-06): 181/260,
  15 unsafe. Owner chose option (a) (refuse when several people are named): blind A8e (2026-12-07)
  197/257, 12 unsafe. Better, gate still fails; next: larger local model or English-only (A8.md).

## WAVE 9 — Research tooling (Phase 1 remainder, lower priority)
- ✅ W3-C/D research workbench: /research registry, run dashboard (ROC 0–5%, PR with base rate,
  score histograms by stratum, slices, provenance, fusion counts), run compatibility check and
  paired-comparison viewer; read-only API over committed artifacts (docs/notes/W3-CD.md).
- ✅ W3-E error-explorer UI: /research/errors (linked from the classic header), read-only /v1/research API over committed artifacts; every number names its source file (docs/notes/W3-E-ui.md).

## WAVE 10 — Gated, costs money (unchanged)
- ☐ W3-B LLM zero-shot comparator 🧑💰 · ◐ W4-C AWS deploy 🧑💰 (prepared + LocalStack 6/6; waiting on owner AWS account, docs/notes/W4-C.md).

## Suggested order
W6 (running), X20b (planned, needs GPU) → F3, F4, F5 (workspace works end to end) → A2 (agent panel) →
F6–F8 with A3–A7 → A8 before the agent is on by default → F9 → W7 at the next profile rebuild.
Still out of scope: the Agentic **ML Audit Lab** (outline 10C etc.: agents that investigate
model runs). The case-preparation agent in Wave 8 is a different, in-scope thing.
