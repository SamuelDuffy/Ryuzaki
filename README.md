# TextStyle

**Authorship verification with calibrated, honest answers.** Given a *questioned* text and
someone's *known* writing, TextStyle reports whether the writing style is consistent with a
common author. It answers SUPPORTS / INCONSISTENT / INCONCLUSIVE, with a calibrated
likelihood ratio and its calibration population. It says INCONCLUSIVE when the evidence is
too thin.

It compares writing styles. **It does not identify people,** and by design it has no
"search everyone" mode (see [`docs/backlog/forensic-scope.md`](docs/backlog/forensic-scope.md)).

> Status: research prototype. Validation-split results only; the test split is still
> sealed. Not validated for casework.

## What's in here
| Area | Where |
|---|---|
| Rules every change follows (author-disjoint splits, no fabricated numbers, no raw text in logs/artifacts, …) | [`CLAUDE.md`](CLAUDE.md) |
| Plan and design | [`TASKS.md`](TASKS.md), [`docs/OUTLINE.md`](docs/OUTLINE.md) |
| Running project log (start here) | [`docs/LOG.md`](docs/LOG.md) |
| Canonical data model and per-platform cleaning | [`docs/DATA_MODEL.md`](docs/DATA_MODEL.md) |
| Paper digests (LUAR, STAR, Wegmann 2022, Ishihara 2014) | [`docs/references/`](docs/references/) |
| Dataset cards and rights decisions | [`docs/dataset_cards/`](docs/dataset_cards/) |
| Experiment write-ups | [`experiments/notes/`](experiments/notes/) |
| Verified run outputs (metrics, curves, manifests, checksums) | [`artifacts/runs/`](artifacts/runs/) |

**Code**
- `packages/core`: schemas, parsing/cleaning/windowing, stylometric features, char n-gram
  baseline, LUAR/STAR adapters, fusion, LR calibration, decision policy.
- `packages/eval`: dataset adapters (Reddit, Enron, NUS SMS, StyleEmbeddingData,
  synthetic), author-disjoint splitter, pair sampler, metrics (author-grouped bootstrap),
  benchmark runner, artifact verifier.
- `apps/api`: FastAPI service. `apps/web`: Next.js UI with a demo mode.
- `packages/workers`, `infrastructure/cdk`: async pipeline and AWS stack. Never deployed.

## Quick start
```bash
uv sync --all-packages --all-extras              # Python 3.11; model extras pull torch
make check                                       # ruff, mypy, pytest, web lint+build
make bench-smoke                                 # synthetic DEMO_FIXTURE run, then verify
uv run python scripts/verify_artifacts.py artifacts/runs/<run_id>   # recompute every metric
```
- Real datasets live in `data/` (gitignored) and need their dataset card's rights decision.
- Each experiment config in `experiments/configs/` runs with
  `scripts/run_benchmark.py <config>`.

## Results so far (validation splits; details and caveats in the linked notes)
| Finding | Evidence |
|---|---|
| LUAR (Reddit-trained) generalizes to unseen work email, including different people in the same thread | [`X2`](experiments/notes/X2.md), run `x_reddit_to_enron_neural-411cf305-6d570b02` |
| One questioned message is near-useless evidence; 3–5 messages start to work (Enron and Reddit) | [`X5`](experiments/notes/X5.md), runs `x5_enron_questioned-50b1a234-2f77b3d8`, `x5_reddit_questioned-bb711d98-a18dab61` |
| Cohort normalization helps when the reference population is large | [`X4`](experiments/notes/X4.md), [`X5`](experiments/notes/X5.md) |
| Calibration must be conditioned on text quantity; a pooled calibration hid 16–35% false SUPPORTS on long texts | [`W3A`](experiments/notes/W3A.md) run 1 |
| Size-conditioned LRs plus a ≥5-questioned-message gate kept false SUPPORTS at 1.6% on held-out Enron authors (small sample: 17 authors) | [`W3A`](experiments/notes/W3A.md) run 3, `w3a_enron_fusion_sized_q5-5f37694b` |

Reddit results carry a **"possible pretraining overlap"** label: LUAR and STAR were trained
on Reddit.

## Principles (from CLAUDE.md)
- Authors are split before pairs are built. Nothing is fit on test data.
- Every displayed number traces to a checksummed artifact that the verifier recomputes.
- Raw cosine is an "uncalibrated similarity", never a probability.
- Insufficient or out-of-domain input → INCONCLUSIVE.
