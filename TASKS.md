# TextStyle — parallel execution plan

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
