# Ryuzaki

![Ryuzaki comparing a questioned account with a known writer, then with a different writer](docs/media/demo.gif)

*Synthetic demo case: every person and message is invented.*

**Authorship verification with calibrated, honest answers.** Given a *questioned* text and
someone's *known* writing, Ryuzaki weighs whether the writing style is consistent with a
common author. It reports a validation-calibrated **likelihood ratio** with its reference
population, a categorical SUPPORTS / INCONSISTENT / INCONCLUSIVE label where validation allows
one, and the method's measured error rates for cases like this one.

It compares writing styles. **It does not identify people,** and by design it has no
"search everyone" mode (see [`docs/backlog/forensic-scope.md`](docs/backlog/forensic-scope.md)).

> Status: research prototype with completed sealed tests (W4-A 2026-11-26; W5 IRC 2026-11-29;
> W6 technical email 2026-12-03), deployed profile `profile-luar-bac18e3a`
> (`1668bbdc` with its tested-conditions record, 2026-12-13). **Not accredited for
> casework.** Validated genres: forum posts, email, technical email (≥ 10 questioned messages),
> SMS, IRC chat (English).

## Sealed test results (unseen test authors, run once)
Primary metric (predeclared): the share of same-author pairs found (TPR) while at most 5% of
the hardest different-author pairs are wrongly matched, from the calibrated LR.
Author-grouped 95% CIs.

| Genre | Test authors | TPR @ FPR ≤ 5% | ROC-AUC | Worst false-SUPPORTS rate, deployed thresholds |
|---|---|---|---|---|
| Forum (Reddit)* | 200 | 0.857 [0.763, 0.929] | 0.985 | 4.3% [1.8, 7.8] |
| Email (Enron) | 41 | 0.793 [0.558, 0.893] | 0.948 | 0% (upper bound 8.6%) |
| IRC (Ubuntu) | 386 | 0.733 [0.667, 0.795] | 0.948 | 2.5% [0.8, 4.7] |
| SMS (NUS) | 47 | 0.656 [0.482, 0.840] | 0.943 | 1.1% [0, 5.2] |
| Technical email (ASF lists, W6)† | 290 | 0.903 [0.852, 0.942] | 0.984 | 3.4% [1.1, 6.8] |

\* Possible pretraining overlap: LUAR was trained on Reddit.
† Declared genre only, 10–25 known and 10–25 questioned messages; fewer than 10 questioned →
INCONCLUSIVE. People (merged addresses) are the units. Primary metric on same-project
negatives; sealed run `artifacts/runs/w6_sealed_asf-233bb5e4-6a18eaf7`, write-up
[`docs/notes/W6.md`](docs/notes/W6.md).

- Sources: `artifacts/analyses/w4a_apply-*-test-*/report.json`, runs
  `artifacts/runs/w4a_sealed_*`, write-up [`docs/notes/W4-A.md`](docs/notes/W4-A.md).
- **IRC with more known text (W5):** cases with at least 100 known and 10 questioned
  messages use their own calibration. On 1,959 fresh nicks, 100 × 10 beat 25 × 10 beyond the
  CI: TPR 0.933 vs 0.888, difference +0.044 [+0.002, +0.096]. In deployed decisions it says
  SUPPORTS for 92.2% of true pairs at 3.5% false SUPPORTS, against 63.3% at 0.8% for 25 × 10.
  The forum, email and SMS thresholds are unchanged from the W4-A profile.
  Write-up [`docs/notes/W5.md`](docs/notes/W5.md).
- The thresholds count calibration *authors*
  ([ADR](docs/decisions/ADR-thresholds-authors.md)). Email and SMS have few, so they rarely
  give a categorical SUPPORTS (email 0–11%, SMS 2–52% of true pairs). Their reports rest on
  the LR and the validation table.
- Known failure modes (validation): deliberate disguise, register shift and AI rewriting
  break style evidence (X7, X8, X10). Gates send register mismatch and likely AI-assisted
  text to INCONCLUSIVE. See [`docs/VALIDATION_REPORT.md`](docs/VALIDATION_REPORT.md).

## What a report contains
- Propositions, evidence SHA-256s, the log10 LR with a verbal scale (never "the probability
  it's the same person"), the decision or the reason for INCONCLUSIVE.
- **Validation under the case's conditions:** error rates for the same genre and the same
  or fewer messages (schema 1.2).
- **Readable style habits** confirmed on held-out authors, as illustration only (schema 1.3,
  X16).
- Method versions, limitations, integrity hashes. A printable version with a signature
  block is at `GET /v1/comparisons/{id}/report/document`.
- A **hash-chained audit trail** of every comparison, export and deletion
  (`scripts/verify_audit_log.py`). No message text; subjects appear only as hashes.

## Quick start
```bash
uv sync --all-packages --all-extras              # Python 3.11; model extras pull torch
(cd apps/web && npm ci)                          # Node 22; needed by make check's web build
make check                                       # ruff, mypy, pytest, web lint+build
make bench-smoke                                 # synthetic DEMO_FIXTURE run, then verify
uv run python scripts/verify_artifacts.py artifacts/runs/<run_id>   # recompute every metric
```
The comparison-workflow gate that CI also runs (job `workflow`, T10; synthetic fixtures only,
offline, no model download):
```bash
(cd apps/web && npx playwright install chromium) # once (CI: --with-deps)
make test-workflow                               # API workflow on the T06 smoke profile
E2E_PORT=3501 make e2e                           # every Playwright spec, Chromium, incl. live-API workflow
make demo                                        # offline demo smoke: 3 cases, manifest replay
```
- Without the service, the web app's case workspace shows a labelled synthetic demo case
  (no model, no datasets): see [`docs/DEMO.md`](docs/DEMO.md).
- **Real model service** (needs the datasets in `data/`, each with its dataset card's
  rights decision, and the validated runs):
  ```bash
  uv run python scripts/build_profile.py          # -> data/models/profile-luar-<hash>.pkl
  TEXTSTYLE_PROFILE_BUNDLE=data/models/profile-luar-<hash>.pkl \
  TEXTSTYLE_AUDIT_LOG=/secure/path/audit.jsonl \
  TEXTSTYLE_BUILD_COMMIT=$(git rev-parse HEAD) \
    uv run uvicorn textstyle_api.main:app
  ```
  Optional: `TEXTSTYLE_AGENT_URL` enables `POST /v1/plan` (a local 7B model turns plain
  English into a *proposed* action; see [`experiments/notes/X15.md`](experiments/notes/X15.md)).
- Each experiment config in `experiments/configs/` runs with
  `scripts/run_benchmark.py <config>`.

## Where things are
| Area | Where |
|---|---|
| Rules every change follows | [`CLAUDE.md`](CLAUDE.md) |
| Plan and design | [`TASKS.md`](TASKS.md), [`docs/OUTLINE.md`](docs/OUTLINE.md) |
| Running project log (start here) | [`docs/LOG.md`](docs/LOG.md) |
| Model card | [`docs/MODEL_CARD.md`](docs/MODEL_CARD.md) |
| Validation report | [`docs/VALIDATION_REPORT.md`](docs/VALIDATION_REPORT.md) |
| Decisions (fusion, thresholds) | [`docs/decisions/`](docs/decisions/) |
| Per-task notes, experiment write-ups | [`docs/notes/`](docs/notes/), [`experiments/notes/`](experiments/notes/) |
| Data model, dataset cards, paper digests | [`docs/DATA_MODEL.md`](docs/DATA_MODEL.md), [`docs/dataset_cards/`](docs/dataset_cards/), [`docs/references/`](docs/references/) |
| Verified run outputs and analyses | [`artifacts/runs/`](artifacts/runs/), [`artifacts/analyses/`](artifacts/analyses/) |

**Code**
- `packages/core`: schemas (report contract 1.3), parsing/cleaning/windowing, stylometric
  features, encoders (LUAR, STAR), fusion, LR calibration, decision policy, register gate,
  behavioural evidence.
- `packages/eval`: dataset adapters, author-disjoint splitter, pair sampler, metrics
  (author-grouped bootstrap), benchmark runner, artifact verifier, case-validation tables.
- `apps/api`: FastAPI service (real profile, audit trail, printable report, plan agent).
  `apps/web`: Next.js UI (case workspace and comparison bench, cross-compare of one or every
  account in a case against a file, case report, research workbench). `agent/`: local
  extraction server.
- `packages/workers`, `infrastructure/cdk`: async pipeline and AWS stack (ARM64 Fargate, no NAT,
  $10 budget alarm). The worker still uses a mock scorer. Not yet deployed: the trial deploy,
  its chaos tests and the teardown are scripted and rehearsed on LocalStack
  ([`docs/notes/W4-C.md`](docs/notes/W4-C.md)).

## Principles (from CLAUDE.md)
- Authors are split before pairs are built. Nothing is fitted on test data; the sealed test
  was run once on a frozen profile.
- Every displayed number traces to a checksummed artifact. The verifier recomputes it from the
  run's `predictions.parquet`. Prediction files stay local: they are derived from datasets with
  limited licences, so git ignores them. On a fresh clone the verifier reports **PARTIAL**: it
  checks every other file against `checksums.sha256` and prints the predictions' recorded hash.
- Raw cosine is an "uncalibrated similarity", never a probability; LRs name their
  calibration population.
- Insufficient or out-of-domain input → INCONCLUSIVE.
