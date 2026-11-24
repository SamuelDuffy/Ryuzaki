# W3-A — fusion, likelihood-ratio calibration, decision policy (VALIDATE)

## Run 1: pooled calibration (FAILED its own targets on a slice; kept as a lesson)
- Component runs (verified): `w3a_enron_train-e3f274c0-7581a0c1` and
  `w3a_enron_val-8f9d8940-7581a0c1`.
  - Enron adaptation split with questioned sizes.
  - E0/E1 fit on Reddit; E2 = LUAR.
- Fusion: `artifacts/runs/w3a_enron_fusion-969b6965`.
- LUAR-only baseline through the same pipeline: `artifacts/runs/w3a_enron_luaronly-8213480b`.
- Setup:
  - Fusion was fit on Enron TRAIN pairs (42 authors).
  - Platt calibration and thresholds (targets FPR 5%, FNR 5%) came from the val calibration
    half (24 authors).
  - Evaluation used the val evaluation half (17 authors, 568 pairs).

| eval half | fusion | LUAR only |
|---|---|---|
| Cllr / Cllr_min, all pairs | 0.863 / 0.797 | 0.897 / 0.795 |
| SUPPORTS rate given same author / different author, all | 0.30 / 0.026 | 0.38 / 0.053 |
| **25 vs 25: SUPPORTS given different author** | **0.162** | **0.351** |
| 25 vs 25: Cllr / Cllr_min | 0.860 / 0.151 | 0.906 / 0.011 |
| 10 vs 1: Cllr | 1.109 | 1.143 (above 1 = misleading) |

**Diagnosis:** a single calibration curve and threshold pair was shared across text
quantities (1 questioned message up to 25 vs 25). Score distributions differ enormously by
quantity. So:
- the pooled FPR target (5%) is met overall but violated badly on the long-text slice (16–35%)
- LRs are miscalibrated on every slice; e.g. LUAR 25 vs 25 has Cllr_min 0.011 but Cllr 0.906,
  so almost all of its cost is calibration loss
- 1-message pairs get LRs worse than uninformative (Cllr > 1)

The fusion weights (E0 0.83 > LUAR 0.42, E1 negative) are likely distorted by the same pooling.

**Lesson (forensic-critical):** calibration and thresholds must be conditioned on the
amount of evidence (questioned and known size), as in quality-measure-dependent calibration
in forensic speaker comparison. Overall error rates can hide large slice violations. Always
report per-quantity slices.

## Run 2: size-conditioned fusion + calibration (quality-measure-dependent)
- Fusion features add the evidence quantity: log known size, log questioned size, and each
  score × log questioned size. Same splits as run 1.
- Runs: fusion `artifacts/runs/w3a_enron_fusion_sized-e48c462d`; LUAR-only
  `artifacts/runs/w3a_enron_luar_sized-ccecfa1c`.
- (A first attempt silently ran WITHOUT size features because the CLI didn't pass the flag. Its
  two run directories were deleted; the fix is in scripts/run_fusion.py, and the spec now
  records `size_features`.)

| eval half (17 authors) | run 1 fusion | run 2 fusion | run 2 LUAR only |
|---|---|---|---|
| Cllr / Cllr_min, all | 0.863 / 0.797 | **0.631 / 0.572** | 0.655 / 0.595 |
| 25 vs 25 Cllr | 0.860 | **0.212** | 0.215 |
| 25 vs 25 SUPPORTS given different author | 0.162 | **0.027** | 0.027 |
| 10 vs 1 SUPPORTS given different author | 0.000 | **0.308** | 0.231 |
| overall SUPPORTS given different author | 0.026 | 0.095 | 0.079 |

- Fusion weights are now sensible: LUAR 1.66, and LUAR × log questioned 3.60 (LUAR is trusted
  more as questioned text grows).
- Size conditioning fixes long-text calibration, but **1-message questioned texts get
  overconfident LRs** (Cllr 1.23, misleading). With a pooled threshold, overall FPR on the
  eval half is 9.5% against a 5% target set on the 24-author calibration half: the thresholds
  don't transfer reliably at this sample size.
- Rule 8: fusion vs LUAR-only are close (Cllr 0.631 vs 0.655). LUAR-only remains a defensible
  simpler choice; a paired test is still to do.

## Run 3: + quality gate on questioned size
Same model as run 2, plus a decision gate: fewer than q questioned messages → INCONCLUSIVE.
- q=3: `artifacts/runs/w3a_enron_fusion_sized_q3-51365293`
- q=5: `artifacts/runs/w3a_enron_fusion_sized_q5-5f37694b`

| eval half | q≥3 | q≥5 |
|---|---|---|
| SUPPORTS given different author, overall | 0.039 (12/304) | **0.016 (5/304)** |
| … 10 vs 3 | 0.103 (4/39), violates | gated |
| … same-thread negatives | 0.000 (0/32) | 0.000 (0/32) |
| SUPPORTS given same author (where not gated) | 0.59–1.00 | 0.62–1.00 |
| INCONSISTENT given same author, overall | 0.027 | 0.011 |
| INCONCLUSIVE share | 0.51 | 0.65 |

**Current recommended policy (Enron, VALIDATE):** size-conditioned fusion, and at least 5
questioned messages, otherwise INCONCLUSIVE. On held-out authors it kept false SUPPORTS at
≤5.1% in every slice (1.6% overall).
- Caveats: 17 evaluation authors and 37–39 negatives per slice, so "5%" means about 2 errors;
  uncertainty is large.
- Needs confirmation on Reddit (936 train authors) and NUS SMS before any claim.
