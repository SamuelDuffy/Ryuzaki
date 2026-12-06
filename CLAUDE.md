# Ryuzaki — rules for every agent working in this repo

Ryuzaki compares two collections of short messages and reports whether their
WRITING STYLE is consistent with a common author. It is authorship verification,
not identity detection. The full design reference is docs/OUTLINE.md (read the
relevant section only when your task points to it). The work plan is TASKS.md.

## Non-negotiables (violating any of these = task not done)
1. Author-disjoint splits. Assign AUTHORS to train/val/test first, then build
   windows and pairs inside each split. Never pair across splits.
2. Never fit anything (TF-IDF vocab, scalers, fusion, calibrators, thresholds)
   on test data. Thresholds come from validation only.
3. No fabricated numbers. Never hard-code, estimate or placeholder a metric in
   code, docs, README or UI. Missing metric = null + status "unavailable".
   Every displayed number must trace to a file under artifacts/runs/<run_id>/.
4. No raw message text in logs, metrics, traces, exceptions or committed files.
   Only synthetic fixtures (tests/fixtures/synthetic_only/) may be committed.
   Datasets live in data/ (gitignored).
5. Score semantics are explicit: raw cosine is "uncalibrated similarity", never
   a probability. Only a validation-calibrated fusion output may be called a
   calibrated score, and always with its calibration population named.
6. Insufficient or out-of-domain input returns INCONCLUSIVE, not a guess.
7. Report sample sizes as distinct AUTHORS, not just pairs. Uncertainty uses
   author-grouped bootstrap.
8. Keep the simpler model unless the complex one wins on the primary metric
   beyond its confidence interval.

## Primary metric (predeclared)
TPR at FPR <= 5% on same-topic different-author pairs (1% reported as
exploratory if there are enough negative authors). Secondary: ROC-AUC, PR-AUC
with base rate, Brier, ECE, coverage/abstention, p50/p95 latency.

## Engineering conventions
- Python 3.11, uv, ruff, mypy (strict on packages/core), pytest.
- Frontend: Next.js + TypeScript. Backend: FastAPI + Pydantic v2.
- Shared contracts live ONLY in packages/core/textstyle_core/schemas/.
  Do not redefine them elsewhere; if a contract must change, stop and report
  it instead of editing it inside a parallel task.
- Pin every model by Hugging Face revision hash. Read any trust_remote_code
  file before running it and record its hash.
- Stay inside the directories your task owns. Do not touch other lanes' files.
- No speculative abstractions, no unused interfaces, no extra cloud services.
- Each task ends with: tests passing, a short note in docs/notes/<task_id>.md
  (what was built, decisions, known limits).

## Out of scope for now
(The local case-preparation agent, TASKS.md Phase 2 Wave 8, IS in scope: it only proposes,
code validates, the examiner approves, and it never sees message text by default.)
Agentic ML Audit Lab (outline sections 10C, 11A, 12B, 16A, 17A, 18A, 20B, 22B),
OpenSearch, Neptune, SageMaker, multi-tenant auth, scraping, Discord Unveiled.
