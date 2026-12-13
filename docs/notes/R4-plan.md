# R4 plan: Gram2vec as an interpretable feature layer (written before running)

## Question
Is Gram2vec (arXiv 2406.12131, github eric-sclafani/gram2vec) a better interpretable feature
system for short messages than the existing 41-feature registry (registry-1), as (a) a scorer
and (b) a source of per-pair explanations?

## Hypothesis
H1: cosine of train-background z-scored Gram2vec vectors beats the registry on the primary
metric. Prior expectation: unlikely on 5-25 short messages (spaCy parses of very short text are
noisy, 600+ sparse features); more likely it ranks between the registry and LUAR on AUC.
H2: Gram2vec top-5 "shared deviation" features are at least as stable across resamples of the
same author as the registry's, after correcting for the different number of features.

## Data (validation only; test split never loaded into any computation)
- Email: `enron_email_adapt_q_v2.yaml` (41 val authors). Pairs = the val pairs of run
  `w3a_enron_v2_val-c8a1a926-375f9185`, which already holds E1 (registry distance) and E2 (LUAR
  cosine) raw scores for the same pair_ids. Background = TRAIN split authors (adaptation split,
  text only, labels unused).
- Chat: `ubuntu_irc.yaml`. Pairs = val pairs of `x11_ubuntu_val-d2804431-cb31e9ca` (E1, E2 on the
  same pair_ids). Background = TRAIN nicks.
- Conditions (known x questioned messages): IRC 25x10 (headline) and 10x5 (smaller); email
  has no 10-message questioned side, so 25x5 (headline), 25x25 and 10x5. Questioned sides < 5
  messages are below the project's gate and are not evaluated.

## Method
- Gram2vec at a pinned commit, spaCy model en_core_web_lg 3.8.0 (wheel sha256 recorded),
  default Gram2vec config (letters off). Each message is parsed on its own; per-message raw
  counts are pooled per side and normalised exactly as Gram2vec normalises one document
  (family-sum, or per token for punctuation/function words/emojis/sentence types;
  num_tokens -> mean tokens per message so asymmetric sides are comparable).
- Registry side vector: one statistic per feature (pooled where defined, else median), as X16.
- z-stats: mean/sd per feature per window size k, from random k-message windows of TRAIN
  authors only. Score = cosine(z_a, z_b) ("uncalibrated similarity").
- Compared on identical pairs: G2V-zcos, registry-zcos (same recipe), E1 registry distance
  (existing run, negated), E2 LUAR cosine (existing run).
- Metrics: ROC-AUC; primary TPR at FPR <= 5% (oracle threshold, ranking only). Email primary
  population = same-conversation different-author negatives (same-topic proxy). IRC has no
  same-topic stratum, so its TPR@5 uses all negatives and is labelled as such (not the
  predeclared primary population). CIs: author-grouped vertex bootstrap (B=1000), paired
  bootstrap for differences. Sample sizes reported as distinct authors.
- Explanations: per pair, top-5 features by shared deviation (z_a * z_b, same sign only).
  Stability: per val author, R=8 resampled disjoint (known, questioned) windows; mean pairwise
  Jaccard of top-5 sets; reported raw and chance-adjusted ((J - J_rand)/(1 - J_rand), J_rand
  from random top-5 draws over the same number of usable features); author-level bootstrap CI.
  Per-feature reliability: AUC of -|z_a - z_b| for same vs different authors (= probability that
  same-author agreement exceeds different-author agreement); share of features with AUC > 0.5
  and with author-grouped CI lower bound > 0.5.
- Cost: wall-clock per message parse + feature extraction, per pair (from cached messages), on
  this host with OMP_NUM_THREADS=2, single process.

## Decision rule
Recommend Gram2vec as the interpretable layer (R5 / report explanations) if it beats the
registry beyond the CI on the primary metric (paired difference CI excludes 0) in the
headline conditions, OR matches it (difference CI includes 0) with clearly more stable top
features (chance-adjusted Jaccard difference CI excludes 0 in its favour). Otherwise keep the
registry (rule 8).

## Outputs
`scripts/r4_gram2vec_eval.py`, `packages/eval/textstyle_eval/r4_gram2vec.py`,
`artifacts/analyses/r4_gram2vec-<hash>/` (report.json + cached per-message feature matrices
keyed by salted hashed message ids; no text). Note: `docs/notes/R4.md`.
