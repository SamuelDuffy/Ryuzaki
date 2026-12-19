# Ryuzaki forensic research handoff

Keep these experiments outside the scoring and reporting routes. The product decision is to preserve deployed scores and thresholds. Candidate features can advance after independent evaluation under the relevant case conditions and a separate product review.

## Workstreams

| Task | Deliverable and current status |
| --- | --- |
| 1. Forum conversation leakage | Verified aggregate artifact checksums and joined the fresh-pool and scored manifests. The existing 2016 recheck failed its same-conversation false-support gate. No new scores were produced. [Forum audit](forum/PROTOCOL.md) |
| 2. Evidence fragility | Synthetic copy-removal, influential-message, and leave-chat-out checks with length-matched controls. The public Wiki Talk pilot found no eligible exact-reuse comparisons for this test. A secondary synthetic analysis records multifeature sensitivity and leave-chat-out checks. [Robustness protocol](robustness/PROTOCOL.md) · [Synthetic results](robustness/results.json) · [Public results](robustness/public_results.json) · [Secondary results](robustness/secondary_results.json) |
| 3. Linguistic accommodation | Synthetic uptake, nonpartner drift and quote-placebo checks. The Wiki Talk archive pilot found no clear partner convergence relative to its matched nonpartner control. The estimate is descriptive. [Robustness protocol](robustness/PROTOCOL.md) |
| 4. Within-account style change | Synthetic benchmark, a read-only case-scanner smoke test, and a PAN 2025 training-set pilot with no-boundary and all-boundary controls. The training slice provides no boundary-free false-alert denominator. Use the protocol and result files for metrics and coverage. Independent writer-disjoint case validation is pending. [Protocol](style/PROTOCOL.md) · [PAN pilot](style/PAN_PROTOCOL.md) · [PAN results](style/pan-results.json) · [Scanner smoke](style/scanner-smoke-results.json) · [Style reproduction notes](style/README.md) · [Phase 04](../../docs/roadmap/04-style-change.md) |
| 5. Multiple writers | Synthetic boundary and segment-grouping work. A labeled independent cohort and robust evaluation of plausible single-writer variation are pending. [Synthetic results](style/results.json) · [Phase 06](../../docs/roadmap/06-multiple-authors.md) |
| 6. Multiview fusion | Synthetic paired Cllr recovered the planted signal and vetoed the planted shortcut. Existing IRC summaries lack the matched calibrated pair data and confirmed lineage needed for this protocol. [Fusion protocol](fusion/PROTOCOL.md) · [Phase 07](../../docs/roadmap/07-multimodal.md) |
| 7. Data eligibility and provenance | Public candidate register with license, attribution, limitations and split requirements. [Dataset register](DATASETS.md) |

## Sprint 2

- [PAN successor benchmark](pan_next/README.md)
- [BT01 clock reconciliation proof](clocks/README.md)
- [Style-change falsification controls](style_controls/RESULTS.md)
- [Fresh-forum eligibility inventory](forum_next/README.md)
- [Scorer fragility results](scorer_fragility/results.json)

## Reproduce locally

Run from the Ryuzaki root with its existing Python environment. The public pilots take local archives whose expected inputs are described in the protocols. The smoke results describe the fixtures only.

```sh
export PYTHONDONTWRITEBYTECODE=1
.venv/bin/python experiments/forensic_research/forum/audit.py
.venv/bin/python experiments/forensic_research/fusion/smoke.py
.venv/bin/python experiments/forensic_research/style/benchmark.py
.venv/bin/python experiments/forensic_research/robustness/diagnostic.py
.venv/bin/python -m pytest -q experiments/forensic_research
```

```sh
.venv/bin/python experiments/forensic_research/style/pan_pilot.py "$PAN25_ARCHIVE"
.venv/bin/python experiments/forensic_research/robustness/public_pilot.py "$WIKI_TALK_ARCHIVE"
.venv/bin/python experiments/forensic_research/robustness/secondary.py "$WIKI_TALK_ARCHIVE"
```

## Product integration

The audit pins forum-recheck commit `d9e735c1850d6b4a65b9c9837c068a6dc7b6eafe`, an ancestor of `origin/main` at inspection. The guard introduced in `1978de4` on `forum-same-conversation` withholds forum SUPPORTS when the writing shares a conversation or thread separation is unknown. The inspected checkout `4ed8e51` and the inspected `origin/main` at `1c844b0` lacked that guard. Verify the release ref or deployed artifact separately. Keep experimental metrics and new decision thresholds off the case route. [Forum audit protocol](forum/PROTOCOL.md)

## Next experiment

Start by auditing eligibility for a genuinely fresh forum cohort with verified authors, posts and roots. Count both same- and different-author examples with shared and disjoint threads at matched text length. Check expected precision for each condition, especially the sparse same-conversation negatives, before spending compute on scores. If the sample is adequate, freeze the existing comparator and author-grouped inference protocol before evaluating once. Use the coverage result to inform any subsequent accommodation or multiview study. [Forum protocol](forum/PROTOCOL.md) · [Dataset register](DATASETS.md)
