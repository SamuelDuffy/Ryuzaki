# I4 plan: does LambdaG + LUAR fusion beat LUAR alone on technical email? (larger, predeclared)

Written 2026-12-09 BEFORE any I4 pair was sampled or scored. Validation data only; the sealed
test split is never read. Follows R6 (`docs/notes/R6.md`): on ASF 25x5 same-project negatives,
fused minus LUAR TPR at FPR <= 5% was +0.171 with paired CI [-0.033, 0.335] (141 eval authors,
142 same-project negative pairs in the evaluation half), so rule 8 kept LUAR alone.

## Hypothesis
H1: fusing LambdaG (grammar-model likelihood ratio on POSNoise text) with LUAR raises TPR at
FPR <= 5% on same-project different-author email pairs (25 known, 5 questioned messages) beyond
the paired author-grouped CI. H0: it does not (CI includes 0 or is below it).

## Data and authors
- Dataset: ASF technical mailing lists, the project adapter and config
  (`packages/eval/textstyle_eval/datasets/configs/asf_mailing_lists.yaml`, seed 13). The author
  split is checked against the W6 split manifest hash (`c6ec17d8…`); any difference stops the run.
- Only VALIDATION authors (287 addresses; split units = people) are paired. Train authors only
  supply the LambdaG reference population. Test messages are never passed to the sampler.
- Halves first, then pairs (rule 1 inside validation): every val person (split unit) is put in
  the calibration half or the evaluation half by a salted SHA-256 (salt `i4-email-fusion-v1`);
  pairs are then sampled INSIDE each half with the project's sampler (`sample_pairs`, sampler
  seed 4004, a new draw distinct from R6's pairs). So no pair is lost to crossing halves.
- Sampler config: k = 25 known messages per side, questioned subsets q = 5 (the project's
  derived asymmetric pairs); strata positive_same_topic, positive_cross_topic,
  negative_same_topic (topic = project); positives_per_author 4, negatives_per_author 8. Only
  the 25x5 pairs are scored. Expected size: several hundred positives and well over 1000
  same-project negatives per half (R6 had 142 negatives in its evaluation half).
- Counts reported per half: pairs, positives, negatives, distinct people overall, people in
  positives and people in negatives.

## Systems (configurations fixed before scoring)
- LUAR: comparator E2 as in `w6_asf_val` (luar-mud+split16-meannorm-v1 @ f1db5025…, one window,
  raw cosine = uncalibrated similarity).
- LambdaG: the R6 configuration with r = 30 reference replications (R6 used 10 on email).
  POSNoise (Halvani reference code @4b0d982, pattern list En v2.1, re-implemented as in
  `scripts/r6_lambdag_score.py`) with spaCy `en_core_web_sm` 3.8.0, NOT the reference default
  `en_core_web_lg` (speed; same as R6). Token basis, order 10, Kneser-Ney, sentence split per
  message, no lowercasing. Reference: TRAIN-split ASF authors, at most 50 messages each (seed 13),
  the same pool as R6. Score: uncalibrated lambdaG (sum of log10 grammar-model likelihood
  ratios), never a probability.
- Fusion: logistic fusion of [LUAR raw, LambdaG raw] then Platt calibration; LUAR alone: Platt.
  Every fit uses the CALIBRATION half only. Every reported number is on the EVALUATION half.

## Metrics (evaluation half)
- PRIMARY: TPR at FPR <= 5% on positives vs same-project negatives (oracle threshold on the
  evaluation slice, as in run metrics and R6), fused vs LUAR, paired author-grouped bootstrap of
  fused minus LUAR (1000 resamples, seed 0).
- Secondary: ROC-AUC, Cllr, Cllr_min for LUAR, LambdaG and fused, with author-grouped CIs;
  paired fused minus LUAR on Cllr; Spearman LUAR vs LambdaG; TPR at FPR <= 1% exploratory, only
  if the evaluation half has >= 100 negative people.
- Cost: LambdaG seconds per known side (p50/p95).

## Decision rule (rule 8)
- Recommend fusion FOR TECHNICAL EMAIL ONLY if the paired CI of fused minus LUAR on the primary
  metric has lower bound > 0 AND the paired CI on Cllr does not lie entirely above 0 (fusion not
  worse calibrated). Otherwise keep LUAR alone.
- Even if recommended, nothing in the scoring route changes in I4; adoption would be a separate
  owner decision (and a train-fitted fusion, val-fitted calibration recipe).
- No rerun with other settings is reported as primary. Any extra analysis is labelled exploratory.

## Privacy
Message text and POSNoise output stay in memory or in the session scratch directory; artifacts
under `artifacts/analyses/i4_*` hold pair IDs, hashed authors/units, scores and counts only.
