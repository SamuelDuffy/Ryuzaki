# W4-A: freeze + sealed test (run once)

Frozen profile: `profile-luar-4ca64b1d` (owner confirmed 2026-11-26; LOG entry and commit
005ebc9 written before any test data was read).
- Evaluation code was fixed in advance: `scripts/w4a_sealed_apply.py` and
  `experiments/configs/w4a_sealed_*.yaml` (da730de, ac9b89b).
- Sealed runs: `artifacts/runs/w4a_sealed_{forum,email,irc,sms}-*`. LUAR only; all verify.
- Applied results: `artifacts/analyses/w4a_apply-{forum,email,irc,sms}-test-*/report.json`.

## Restart (recorded for transparency)
- The first attempt crashed in all four genres while writing the run manifest, before
  checksums. The runner labelled every run "oracle thresholds on the evaluated split", and the
  rule-2 guard rejects that for the test split.
- Fixed in c4dc83e (sealed runs record selection_split "none"; nothing is fitted in a sealed
  run). That is a bookkeeping change, not a change to the model, thresholds or gates.
- The incomplete attempt-1 folders were moved unopened to `data/quarantine/`.
- The rerun produced the same run ids (identical inputs and config).

## Primary metric (predeclared)
TPR at FPR ≤ 5% of the calibrated log10 LR, all positives against the hardest
different-author stratum, gated (≥ 5 questioned messages). Author-grouped bootstrap 95% CI.

| Genre | Negatives | Test authors | TPR @ FPR ≤ 5% | TPR @ 1% (exploratory) | ROC-AUC | Cllr |
|---|---|---|---|---|---|---|
| Forum (Reddit)* | same topic | 200 | **0.857 [0.763, 0.929]** | 0.682 [0.519, 0.804] | 0.985 [0.979, 0.991] | 0.234 |
| Email (Enron) | same conversation | 41 | **0.793 [0.558, 0.893]** | 0.608 (no CI) | 0.948 [0.923, 0.970] | 0.475 |
| IRC (Ubuntu) | length-matched | 386 | **0.733 [0.667, 0.795]** | 0.469 [0.362, 0.625] | 0.948 [0.937, 0.958] | 0.439 |
| SMS (NUS) | length-matched | 47 | **0.656 [0.482, 0.840]** | 0.414 [0.157, 0.630] | 0.943 [0.910, 0.968] | 0.459 |

\* Possible pretraining overlap: LUAR was trained on Reddit, and its RoBERTa backbone on web
text that may include these corpora.

## Deployed decisions on unseen test authors (author-grouped 95% CI)
**False SUPPORTS** (different-author pairs labelled SUPPORTS; target ≤ 5% per condition):
- **Forum:** 10×5: 26/600 (4.3%, CI 1.8–7.8); 10×10: 2.2%; 25×5: 1.8%; 25×25: 1.7%.
  - **Forum 10×5 is under the target as a point estimate, but its CI reaches 7.8%**, so
    exceeding 5% can't be ruled out.
- **IRC:** 0.6–2.5% in every condition (highest 25×25: 19/772, CI 0.8–4.7).
- **Email:** 0 in every condition (upper bound 8.6%, 41 authors).
- **SMS:** at most 2/188 (1.1%, CI 0–5.2).

**False INCONSISTENT** (same-author pairs labelled INCONSISTENT; target ≤ 5%):
- IRC 10×5 and 10×10: 17/386 (4.4%, CI 2.3–6.5 and 2.6–6.5); other IRC ≤ 2.6%.
- Forum ≤ 1.9%. Email 0. SMS ≤ 1/94.

**True SUPPORTS** (the cost of the strict thresholds):
- forum 79–98%;
- IRC 37–94% (rising with message count);
- **SMS 2–52%** (52% only at 50×50);
- **email 0–11%**.

## Reading
- The predeclared FPR target holds on unseen authors in every genre and condition as a point
  estimate. The one CI that crosses 5% is forum 10×5.
- The author-counted thresholds are conservative where calibration authors are few. Email and
  SMS reports mostly rely on the LR and the case-validation table, not a categorical label.
  That was the intended consequence (ADR-thresholds-authors).
- The false-exclusion risk for short IRC samples is close to the 5% target.
- These are the final numbers for this profile. Any change to the model, thresholds or gates
  needs a new freeze and a new, never-seen test population (this test split is now used).
