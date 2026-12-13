# R6 plan: LambdaG as a second, interpretable verification system on short messages

Written 2026-12-08 BEFORE any LambdaG score was computed. Validation data only; the sealed test
split is never read.

## Question
Does LambdaG (Nini et al., arXiv 2403.08462; PyPI `lambdag` 0.2.0, the authors' package) with
POSNoise preprocessing (a) discriminate same- from different-author pairs on our short-message
conditions, (b) add to LUAR when fused, and (c) give an examiner a usable token-level view at an
acceptable cost?

## Hypothesis
LambdaG is weaker than LUAR alone on 5-10 questioned messages (few grammar tokens to score), but
partly independent of it, so LR fusion might add a little. Expected: no gain beyond the CI on the
primary metric; usable as an explanation view on email, weaker on chat.

## Data (existing validation runs, same pairs as LUAR)
| population | LUAR val run (comparator E2, raw cosine) | cells (known x questioned) | negatives for primary |
|---|---|---|---|
| email: ASF technical mailing lists | `w6_asf_val-6e34fec6-6a18eaf7` | 10x10, 10x5, 25x25, 25x5 | same-project (`negative_same_topic`) |
| chat: Ubuntu IRC | `w5_ubuntu_big_val-ce3e9099-f54d1e29` | 10x10, 10x5, 25x25, 25x10, 25x5 | all (IRC has no same-topic stratum; stated in every row) |

Pairs, message IDs and split come from the dataset's own pair manifest, rebuilt with the
project's adapter; pair IDs are matched to the LUAR run so both systems score identical pairs.

- **Reference population for LambdaG:** messages of TRAIN-split authors of the same dataset only.
- **Calibration / evaluation halves:** the val authors are split by the same salted hash
  `fusion_run.py` uses (salt = SHA-256 of the val predictions file, split units hashed, pairs
  across halves dropped). Calibration half: every fitted thing (Platt calibration of LUAR,
  Platt calibration of LambdaG, logistic fusion of the two). Evaluation half: every reported
  number. Fits are per cell (LambdaG is a sum over questioned tokens, so its scale depends on q).
- Distinct authors are reported per cell and half (split units, i.e. people).
- If cost forces it, pairs are subsampled per cell with a fixed seed, never by score; the
  subsample and its author counts are recorded.

## LambdaG configuration (fixed before scoring)
POSNoise (Halvani's reference code, commit 4b0d982, pattern list En v2.1, spaCy
`en_core_web_sm` 3.8.0 instead of the default `lg`, for speed); token basis, order 10,
Kneser-Ney (discount 0.75), sentence split inside each message, no lowercasing, r reference
replications (30, the paper's default, unless timing forces fewer; recorded). Score = lambdaG
(mean over replications of the sum over questioned tokens of log10 P_known / P_reference): an
uncalibrated score, never a probability. Secondary, not used for any decision: lambdaG divided by
sqrt(questioned tokens) (the package's square-root correction).

## Metrics (evaluation half, per cell)
ROC-AUC; TPR at FPR <= 5% (primary; oracle threshold on the slice, as in run metrics);
Cllr and Cllr_min after per-cell Platt calibration fitted on the calibration half; author-grouped
bootstrap CIs (1000 resamples, seed 0). Fused minus LUAR: paired author-grouped bootstrap on
TPR at FPR <= 5% and Cllr. Cost: wall-clock per pair (p50/p95), POSNoise time per message.

## Decision rule (rule 8)
- **Add as a fused second system** only if fused minus LUAR on TPR at FPR <= 5% has a paired CI
  lower bound > 0 in the primary cell of BOTH populations (email 25x5 with same-project
  negatives; chat 25x10), and no cell has a fused-minus-LUAR CI entirely below 0 on that metric.
  Otherwise keep LUAR alone.
- **Recommend as an explanation-only view** if LambdaG's standalone eval-half AUC is >= 0.75 in
  the primary cell of a population (that population only).
- Message count: report AUC/TPR by questioned size; "collapses" = AUC CI includes 0.5.

## Privacy
Message text and POSNoise output stay in memory or in the scratchpad cache; artifacts hold pair
IDs, hashed authors, scores and counts only. The token-level view is described by its schema
and summary statistics, never by its tokens.
