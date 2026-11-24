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

## Run 2: size-conditioned fusion + calibration
(below)
