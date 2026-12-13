# R3 plan: message-level leave-one-out contributions for LUAR

Written before running anything. Validation data only; the sealed test split is not read.

## Question
For a comparison (known set K, questioned set Q) scored the deployed way (one window per side,
LUAR sub-episodes of at most 16 messages, mean of normalised sub-episode embeddings, cosine,
then the profile's size-conditioned Platt calibrator to a log10 LR), does leaving one message
out of its side give a faithful, stable and affordable per-message contribution that the reader
could highlight?

contribution(i) = score(K, Q) - score(side of i without i), in cosine and in log10 LR.
For the log10 LR the calibrator is evaluated at the FULL case sizes, so the delta is the
message's effect only (dropping a message would otherwise also move the size features, and
10 known - 1 falls below the calibrated range). Positive = the message pulls toward
"same writer"; negative = pulls away.

## Hypotheses
H1 faithfulness: deleting the top-k contributors changes the score more than deleting k random
messages. H2 stability: a known message's contribution rank survives a different questioned
resample and a reordering of the known side (the sub-episode split is order-dependent).
H3 cost: caching the per-message RoBERTa document vectors makes LOO nearly free, because only
LUAR's episode attention + max + linear head depends on the set.

## Data and authors
Deployed profile data/models/profile-luar-2c424d74.pkl (latest build). Pairs: the EVALUATION
half of the validation authors from each register's reference run (the calibrator and
thresholds were fitted on the other half), so the calibrator is not scored in-sample:
- forum (primary): w3a_reddit_luar_q5_slicemax_auth-621179ac
  - 25 known x 10 questioned: k25 base pairs, questioned = 10 of side B drawn by a fixed seed
  - 10 known x 5 questioned: the run's existing k10 :q5 pairs
- sms (secondary): w3a_nus_luar_q5_slicemax_auth-c4c80bad, same two conditions.
Authors are the run's hashed IDs; distinct authors are reported per cell.

## Checks before results
- Fast path (cached document vectors + ported episode head) reproduces LuarEncoder via the
  deployed EmbeddingCosineScorer to |diff| < 1e-4 cosine.
- Calibrated LR of the full pair equals the reference run's fused score (comparator F) for the
  10x5 pairs (same pair, same calibrator) to < 1e-3 log10, or the discrepancy is reported.

## Metrics
1. Faithfulness (k = 1, 3, 5), log10 LR units, sizes held fixed:
   - same-author pairs: drop(top-k supporting removed) - mean drop(k random removed, 20 draws)
   - different-author pairs: rise(top-k opposing removed) - mean rise(k random removed)
   Messages pooled across both sides; removals are applied jointly and the pair rescored.
   Random draws match the side split of the top-k set (stricter than uniform). Mean gap with
   95% author-grouped (vertex) bootstrap CI, 1000 resamples, seed 0.
2. Stability: Spearman of known-side contributions (a) across two questioned resamples
   (25x10 only), (b) across two random orders of the known side; rerun determinism (max |diff|).
   Median and IQR across pairs; top-3 overlap.
3. Cost: wall time per pair on this Mac (CPU, 2 torch threads), naive (re-encode every LOO set)
   vs cached document vectors; p50/p95 over the pairs. Interactive target: p95 < 2 s at 25x10.
4. Concentration: share of total |contribution| carried by the top 3 messages; and, among
   pairs whose full LR reaches the SUPPORTS threshold, the fraction where removing the top 2
   supporting messages drops the LR below it ("result rests on 2 messages").

## Decision rule (fixed now)
Recommend shipping LOO contributions as reader highlights only if, at forum 25x10, BOTH
faithfulness gaps at k=3 have a CI lower bound > 0, AND cached-path p95 latency < 2 s.
If either fails: do not ship; report why. SMS and 10x5 are supporting evidence, not the gate.
Concentration is a candidate warning, not a gate.
