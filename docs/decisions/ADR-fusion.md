# ADR-fusion: default comparator, calibration and decision policy (W3-A)

Status: ACCEPTED for validation-stage use, 2026-11-24. To be confirmed by the owner before the
sealed test (W4-A gate). Evidence: `experiments/notes/W3A.md` (runs 1–5), listed below.

## Decision
1. **Default comparator: LUAR only (E2)**, with fusion kept as an option.
   - The full fusion (E5: LUAR + stylometry + char n-grams) and E4 (LUAR + stylometry) do
     not beat LUAR alone beyond the confidence interval on the primary metric (rule 8).
2. **Calibration: Platt** (logistic) on a calibration half of validation authors from the
   target community. The calibration population is named with every LR. Isotonic was tried and
   is not better.
3. **Fusion features, if fusion is used:** comparator scores plus evidence quantity (log known
   size, log questioned size and score × log questioned size).
4. **Decision policy:**
   - Fewer than 5 questioned messages gives INCONCLUSIVE.
   - Otherwise SUPPORTS if LR ≥ t₊, INCONSISTENT if LR ≤ t₋, else INCONCLUSIVE.
   - t₊ and t₋ are chosen on the calibration half for at most 5% false SUPPORTS and at most 5%
     false INCONSISTENT.
   - The threshold is the strictest needed by any text-size slice with at least 20 calibration
     negatives, with the conformal small-sample rank (`--threshold-mode slice_max
     --threshold-rank conformal`). It never loosens the pooled threshold.
5. **Per-genre exception (exploratory):** on Wikipedia-style prose, STAR (E3) outranked LUAR in
   closed-set attribution (X9). Choose the comparator per genre on validation before any
   casework in a new genre.

## Update 2026-11-25 (W3-A run 7)
- E1d, the PAN-2021 difference-vector LR (X12), replaces E1 as the classical comparator.
- Fusing E1d with LUAR is inconclusive on the primary metric on Reddit, SMS and Enron v2, so
  **LUAR-only remains the default.**
- E1d is retained for explanations and as an independent cross-check.
- Enron v2 (clean quotes) is the Enron reference (run 6).

## Evidence
**Rule 8, primary metric** (TPR at FPR ≤ 5%), fusion E5 minus LUAR-only. Paired
author-grouped bootstrap, questioned ≥ 5:

| corpus | authors | E5 | LUAR | difference [95% CI] | artifact |
|---|---|---|---|---|---|
| Enron | 17 | 0.871 | 0.818 | +0.053 [−0.052, +0.228] | `artifacts/comparisons/w3a-tpr5-1e3cc6a31d0e` |
| Reddit | 100 | 0.873 | 0.899 | −0.026 [−0.042, +0.046] | `artifacts/comparisons/w3a-tpr5-d8e604f1f136` |
| SMS | 22 | 0.785 | 0.750 | +0.035 [−0.030, +0.084] | `artifacts/comparisons/w3a-tpr5-f89b50e1b8e1` |

All three are inconclusive, so LUAR-only stays.
- Cllr, as a secondary metric, favours fusion slightly on SMS only: −0.018 [−0.028, −0.009]
  (`artifacts/comparisons/w3a-cllr-db7dfff71757`).
- Negatives here are all negative strata pooled. Enron includes same-thread negatives; SMS has
  no same-topic stratum.

**Ablations** (run-5 policy, evaluation half; gated-in SUPPORTS given same author / false
SUPPORTS overall):

| corpus | E5 fusion | E4 LUAR+stylo | LUAR only |
|---|---|---|---|
| Enron | 103/132 · 5/304 (`…fusion_q5_slicemax-5459f404`) | 80/132 · 2/304 (`w3a_enron_E4_q5_slicemax-73e9e8f0`) | 74/132 · 2/304 (`…luar_q5_slicemax-1f992cda`) |
| Reddit | 298/346 · 25/1212 (`…-91d68deb`) | 300/346 · 26/1212 (`w3a_reddit_E4_q5_slicemax-9163ce9b`) | 300/346 · 28/1212 (`…-c0228f57`) |
| SMS | 130/316 · 2/560 (`…-cdee406a`) | 136/316 · 2/560 (`w3a_nus_E4_q5_slicemax-9fdb5732`) | 124/316 · 1/560 (`…-e912aa73`) |

The Enron recall gap comes mostly from the threshold, not from ranking: LUAR-only's per-size
rule raised t₊ to 0.867 against fusion's 0.429. The paired primary-metric test above shows no
ranking difference.

**Platt vs isotonic** (run-5 policy, fusion):
- Cllr, Platt vs isotonic:
  - Enron: 0.631 vs 0.665
  - Reddit: 0.458 vs 0.463
  - SMS: 0.576 vs 0.582
- Decisions are almost identical. Runs: `w3a_*_fusion_q5_slicemax_iso-{f06907dd,36b92f57,d5a53004}`.
- **Platt stays:** it is simpler and smoother, and its Cllr is no worse.

**Why size-conditioning and slice_max** (runs 1–5):
- One pooled calibration gave 16–35% false SUPPORTS on long texts (run 1).
- Size features fixed most of it (run 2).
- The ≥5 gate removed overconfident 1–3-message decisions (run 3).
- slice_max brought every SMS and Enron size slice to at most 5% (run 5). The cost was
  INCONCLUSIVE rising from 0.61 to 0.72 on SMS.

## Consequences and limits
- The threshold is global, so short-questioned SMS slices lose recall they didn't need to
  lose. Per-slice thresholds need more calibration authors.
- The evaluation halves are small: 17 (Enron), 100 (Reddit) and 22 (SMS) authors.
- INCONSISTENT is weaker evidence than SUPPORTS: disguise (X8) and register shift (X7, X9) cause
  false exclusions. See `docs/VALIDATION_REPORT.md`.
- The Enron benchmark adapter leaks quoted replies in about 6.8% of messages
  (`docs/notes/ingest-importers.md`). Rerun Enron before freezing.
