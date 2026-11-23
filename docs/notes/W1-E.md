# W1-E — Metrics and statistics library

## What was built
`packages/eval/textstyle_eval/metrics/` (all scalar outputs are `MetricRecord`):

- `_pairs.py`: `PairSet` (scores, labels, author_a/author_b, optional abstain mask and
  pair_ids, required `score_semantics`, `slice`), `MinCounts` (explicit minimum-count
  rules), record builder. Every record carries `n_authors` (distinct authors over both
  sides of all pairs in the slice) and `n_pairs`.
- `ranking.py`: ROC and PR curves, ROC-AUC, PR-AUC (average precision), `base_rate`,
  `tpr_at_fpr`, `select_threshold_at_fpr` (validation), EER.
- `threshold.py`: `confusion_at_threshold` -> TP/FP/TN/FN + TPR, FPR, TNR, FNR,
  precision records. `threshold_source` is required.
- `calibration.py`: Brier, log loss, ECE (equal-width), adaptive ECE (equal-mass), with
  per-bin n_pairs, n_authors, mean predicted, fraction positive and a `low_n` flag.
- `selective.py`: coverage, abstention rate, selective risk (errors / classified).
- `bootstrap.py`: `author_grouped_bootstrap`, `paired_bootstrap` (A - B on identical
  pairs) and `iid_pair_bootstrap` (diagnostic only, never for reporting).

## Decisions
- **Prediction rule**: positive iff `score >= threshold` (same as scikit-learn).
- **TPR@FPR interpolation rule: none (conservative step rule).** Value = highest TPR
  among real operating points (one per distinct score) with `FP <= floor(max_fpr * n_neg)`.
  No linear interpolation between ROC points (that describes a randomized classifier).
  `tpr_at_fpr` on a set reads its own curve, so its `threshold_source` says "oracle".
  The deployable primary metric is: `select_threshold_at_fpr(validation, 0.05)` ->
  `confusion_at_threshold(test, sel.threshold, threshold_source=...)` -> `.tpr`
  (and `.fpr` for the achieved test FPR).
- **EER** is the only interpolated quantity: linear between the two ROC points where
  FPR - FNR changes sign. It is supplemental.
- **PR-AUC** = average precision (step sum, no interpolation); always pair it with
  `base_rate` of the same pairs.
- **ECE binning** matches `sklearn.calibration.calibration_curve`: bins are (lo, hi],
  0.0 in the first bin. Adaptive ECE splits score-sorted pairs into chunks whose sizes
  differ by at most 1; tied scores at a boundary can land in adjacent bins.
- **Calibration metrics refuse uncalibrated scores**: if `score_semantics` contains
  "uncalibrated", Brier/log loss/ECE return status `unavailable` (CLAUDE.md rule 5).
  Scores outside [0, 1] raise. Log loss clips to [1e-15, 1 - 1e-15].
- **Minimum counts** (`MinCounts`, all >= 1, defaults in parentheses): positive pairs
  (10), negative pairs (10), positive authors (2), negative authors (2),
  `min_allowed_false_positives` (1: the FPR budget must allow at least one FP, so
  >=20 negatives for 5% and >=100 for 1%), predicted positives for precision (1),
  eligible pairs (10), classified pairs for selective risk (10), `min_bin_pairs` (10,
  flags bins only). Failing any rule -> status `insufficient`, `value=None`, and a
  warning per failed rule. Zero denominators are always insufficient.
- **PairSet invariant**: label 1 iff `author_a == author_b`. Raises otherwise.
- **Author grouping for bootstrap (a pair has two authors)**: vertex ("dyadic")
  bootstrap. Draw N authors with replacement from the N distinct authors; author i is
  drawn m_i times. A positive pair (author a on both sides) is included m_a times; a
  negative pair (a, b) is included m_a * m_b times. A pair enters only if all its
  authors were drawn, and all pairs sharing an author move together. Percentile CIs.
  Replicates where the metric is not estimable are skipped and counted; if fewer than
  `min_valid_fraction` (0.95) are valid, or the set has fewer than `min_authors` (10)
  authors, the point estimate is kept and `ci_lower/ci_upper` are None with a warning.
- **Paired bootstrap** evaluates both models on the same resampled pairs each replicate
  and returns metric `<id>__diff_a_minus_b`; it adds the warning "inconclusive" when the
  CI includes 0 (rule 8). It rejects misaligned pair sets (labels, authors, slice,
  pair_ids).
- Seeded RNG only: `np.random.default_rng(seed)`; `seed` is a required argument.

## Tests (`tests/w1_e_metrics/`)
- `test_vs_sklearn.py`: ROC curve/AUC, AP + PR curve, TPR@FPR, confusion and precision,
  Brier, log loss, ECE vs `calibration_curve`, on random data with and without ties;
  hypothesis property test for AUC/AP on tiny tied inputs; EER bracketed on the curve.
- `test_edge_cases.py`: missing class, below-minimum pairs/authors, 1% FPR needing 100
  negatives, zero-denominator confusion rates, all-abstained selective risk, empty set,
  uncalibrated refusal, PairSet validation, n_authors/n_pairs on every record.
- `test_bootstrap.py`: on a clustered fixture (40 authors x 30 pairs, per-author score
  effects) the author-grouped CI is > 2x the i.i.d. CI and within 0.7-1.4x of the true
  sampling spread measured by redrawing 100 whole datasets, while i.i.d. is < 0.5x;
  without clustering the grouped/i.i.d. width ratio stays in 0.9-1.6; determinism by
  seed; paired bootstrap (zero for identical models, detects a degraded model, rejects
  misaligned pairs, narrower than the unpaired CI).

## Known limits
- The vertex bootstrap is conservative when authors appear in few pairs: pair-level
  noise is weighted by Var(m_a m_b) ~ 3 instead of 1 (observed ~1.3x wider than i.i.d.
  on an unclustered fixture). It is not "split-replicated"; one pair set per call.
- Percentile intervals only (no BCa); the bootstrap loops in Python (fine for
  thousands of pairs x 1000 replicates, slow for millions).
- No risk-coverage curve over abstention thresholds yet; selective metrics take a
  fixed abstain mask and threshold.
- Slices (same-topic negatives etc.) are the caller's job: build one PairSet per slice.
- mypy: scikit-learn ships no stubs, so the test imports carry
  `# type: ignore[import-untyped]` (root mypy config not edited, not owned).
