# R3b: R3 rerun on the deployed profile, and latency re-measured

R3 (docs/notes/R3.md) used `data/models/profile-luar-2c424d74.pkl` by mistake. R3b reruns the
same analysis (same plan, docs/notes/R3-plan.md; same pairs, seeds and code, reused unchanged)
on the deployed `data/models/profile-luar-1668bbdc.pkl` (sha256 `34abd6443bcc...`, full hash in
the report). Validation evaluation-half pairs only; the sealed test split was not read.

Artifact: `artifacts/analyses/r3b_message_contributions-d2d68ced/` (`report.json`,
`per_pair.parquet`: pair IDs, hashed authors, positions and numbers, no text).
Script: `scripts/r3b_message_contributions.py`.

## Results
The forum and SMS calibrators in 1668bbdc give the same numbers as 2c424d74: across all 635
pairs of the four cells, the full-pair log10 LR and every known-message contribution are
identical to R3 (max |difference| 0.0). The metadata of both profiles lists the same reference
runs, populations and thresholds for forum and SMS (the profiles differ in other registers).
So every R3 result stands for the deployed profile:

| cell | pairs / authors (same; diff) | k=3 same-author support gap | k=3 diff-author oppose gap |
|---|---|---|---|
| forum 25x10 (gate) | 69/69; 152/92 | 0.752 [0.674, 0.830] | 0.621 [0.564, 0.686] |
| forum 10x5 | 104/100; 151/99 | 1.145 [1.030, 1.256] | 0.859 [0.787, 0.937] |
| sms 25x10 | 44/22; 36/22 | 0.553 [0.487, 0.625] | 0.389 [0.308, 0.468] |
| sms 10x5 | 44/22; 35/21 | 0.726 [0.623, 0.838] | 0.650 [0.568, 0.759] |

(log10 LR units, mean with 95% author-grouped vertex bootstrap CI.) All k = 1, 3, 5 gaps keep
CI lower bounds > 0. Fast path vs the deployed scorer: <= 1.2e-7 cosine; 10x5 full-pair LR vs
the reference run: 2.7e-6 (forum), 2.1e-6 (sms) log10. Faithfulness holds.

Concentration is unchanged: among forum SUPPORTS, removing the top 2 supporting messages drops
below the threshold in 68 of 78 same-author pairs at 10x5 and 22 of 68 at 25x10, and in all
different-author SUPPORTS (7 of 7; 4 of 4).

## Latency (CPU, 2 torch threads, Apple M5, 10 cores, shared with other agents)
The 1-minute load average was sampled before and after every timed pair.

| cell | document pass p50 / p95 | leave-one-out head p50 / p95 | both p50 / p95 | load avg (min-max) |
|---|---|---|---|---|
| forum 25x10 | 0.167 / 0.243 s | 2.2 / 2.9 ms | 0.169 / 0.246 s | 3.8-4.6 |
| forum 10x5 | 0.060 / 0.079 s | 0.9 / 1.2 ms | 0.061 / 0.080 s | 4.4-4.6 |
| sms 25x10 | 0.246 / 0.311 s | 2.9 / 3.9 ms | 0.248 / 0.314 s | 5.2-6.5 |
| sms 10x5 | 0.115 / 0.159 s | 1.1 / 1.8 ms | 0.116 / 0.160 s | 6.0-6.2 |

One plain score (no explanation, 10 pairs) at forum 25x10: p50 0.114 s, p95 0.130 s; the naive
path (re-encode every leave-one-out set): p50 3.2 s, p95 3.6 s.

Against the R3 decision rule (forum 25x10: both k=3 CI lower bounds > 0, AND cached p95 < 2 s):
both met (p95 0.246 s at load ~4 on 10 cores). R3's 2.83 s was the machine, not the method: the
head itself costs about 3 ms, the rest is the RoBERTa pass the score already makes. Decision:
ship (built as I3, docs/notes/I3.md).

## Known limits
- R3's limits all carry over: contributions explain LUAR's score, not authorship (no topic
  control); same-author rankings change noticeably with a different questioned sample (Spearman
  median 0.52 forum, 0.57 sms); k=1 is near-tautological; SMS cells are small (22 authors).
- Latency was measured on a shared machine (load avg 3.8 to 6.5 on 10 cores during the timing);
  an idle machine should be no slower. The IRC 100x100 band was not timed (the head scales with
  the number of messages; at 200 messages expect tens of milliseconds, not measured).
