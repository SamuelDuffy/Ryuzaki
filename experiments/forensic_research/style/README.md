# Style analysis research

Run from the repository root.

```sh
.venv/bin/python -m experiments.forensic_research.style.benchmark
.venv/bin/python -m pytest -q experiments/forensic_research/style/test_benchmark.py
.venv/bin/python -m experiments.forensic_research.style.pan_pilot /private/tmp/ryuzaki-pan25.zip
```

The synthetic benchmark checks its frozen protocol hash and emits only aggregate output. The PAN pilot reads an explicitly supplied ZIP in memory. It skips malformed sentence/label alignment without repair. Archive MD5 is 24e442c525d59097a9e40a550a169278 for Zenodo record 20502645 (Zangerle et al., CC BY 4.0). See [synthetic protocol](PROTOCOL.md), [PAN protocol](PAN_PROTOCOL.md), and [the public archive record](https://zenodo.org/records/20502645).

## Synthetic findings

Each table cell contains 100 final simulated histories or artifacts. The 32- and 64-window groups use disjoint seeds. Controls reuse noise within the same length and seed for comparability.

| Phase 04 | 32 windows | 64 windows |
| --- | ---: | ---: |
| Stable false flags | 2 | 11 |
| Topic-change false flags | 7 | 15 |
| Register-change false flags | 31 | 28 |
| Formatting-change false flags | 20 | 18 |
| Abrupt switches detected | 76 | 78 |
| Abrupt switches localized within two windows, all switches | 76 | 75 |
| Localization intervals covering truth, all switches | 76 | 74 |

The schedule control reused identical text features and exactly matched the stable condition. The stable false-flag 95% Wilson upper bounds were about 7% and 19%. Formatting and register failures matter even at the shorter length. The synthetic interval coverage is conditional on the simulation, and repeated examiner date-range selection is not modeled.

Phase 06 recovered A/B/A with tolerant boundary F1 of .993 and .952 against adjacent-distance baselines of .707 and .675. For one-window intrusions below minimum segment length, F1 dropped to .065 and .018. False flags occurred on 12/100 and 16/100 stable artifacts, 77/100 and 99/100 topic shifts, and all 100/100 register and formatting shifts. Similarity groups over oracle and estimated spans have separate pair counts in the result artifact. Their many window pairs share contributors and cannot be treated as independent observations.

## Scope and next data

The synthetic experiments use independent baselines. The Phase 04 worktree acquired a case scanner during the benchmark. It uses real-message features, independent reference and scan window construction, a 1.4826 scale multiplier and registry-specific floor values. Synthetic performance does not transfer to it. To test the scanner directly, pin a completed revision and write the normalized-event and evidence-ref adapter described in the protocol. The PAN pilot reads sentence boundaries only. It does not test either the account-scanning adapter or a paragraph-offset reader.

Prospective evidence requires authorized, independently labeled stable same-writer histories and genuine switches or collaborations, with enough independent contributors, verified source ordering and reusable labels for topic/register/device/format coverage. Confirm sources and split-unit provenance before data assembly. These findings do not support a case-facing release or account takeover inference.

## External PAN training slice

The frozen baseline scored 12,593 of 12,600 sentence documents. Six medium documents fell below minimum support and one hard document failed label alignment. Exact boundary F1 was .0311 easy (168 matched, 577 predicted, 10,224 truth), .0164 medium (106/451/12,497) and .0146 hard (71/911/8,814). The no-boundary control scored zero on each. A post-hoc descriptive comparator marks every eligible sentence transition as a boundary. Its F1 is twice the true boundary count divided by the sum of true boundaries and eligible transitions. It scored easy 0.3488 (48,402 eligible transitions), hard 0.2945 (51,049 eligible transitions), and medium 0.3505 (58,811 eligible transitions). Eligible documents all had a labeled boundary, so the slice supplies no false-alert denominator. These aggregate training results are descriptive and provenance does not establish contributor independence.

## Phase 04 implementation smoke

The distinct read-only scanner battery uses synthetic EvidenceEvent rows, the scanner's default config and no null model. It can run against the candidate revision without installing it.

```sh
PYTHONPATH=.claude/worktrees/agent-a9dccec647c179aab/packages/core PYTHONDONTWRITEBYTECODE=1 \
  .venv/bin/python -m experiments.forensic_research.style.scanner_smoke
```

In the recorded output, stable and schedule-only controls both scored .0319, a register shift scored 1.2617, and formatting scored .5235. The gap excluded five boundaries and the sparse control returned an insufficient reference abstention without a score. All six abstained without a null calibration. The aggregate artifact pins the scanner file hash for this invocation. This fixture exercises the core entry point and supplies no accuracy estimate.
