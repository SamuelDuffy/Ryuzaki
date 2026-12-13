# R2 plan: score-to-LR calibration methods for the deployed LUAR scores

Written before any R2 result was computed. Validation data only; the sealed test split (W4-A)
is not read.

## Question
Does a different score-to-log10-LR calibrator beat the deployed one (Platt logistic regression
on the fused LUAR score) on Cllr, measured on validation authors the calibrator never saw?

## Hypothesis
Following arXiv 2607.09501 (logistic regression best in most conditions), Platt will not be
beaten beyond the CI on pooled Cllr. Isotonic/PAV may overfit small calibration halves (SMS,
email); a bi-Gaussian equal-variance model is close to Platt.

## Methods (each fit on calibration authors only)
Input score s = the deployed fused score (fusion fitted on TRAIN pairs via the frozen recipe,
`textstyle_eval.fusion_run.fit_policy` with `build_profile.POLICY_KW`, comparator E2 + size terms).
- (a) Platt: `ScoreCalibrator("platt")` on s (the deployed calibrator).
- (b) Isotonic/PAV: `ScoreCalibrator("isotonic")` on s (current eps clip).
- (c) Normalisation approximation. The paper's Square-Root / Hapax corrections rescale a
  LambdaG score (itself a log-LR) by questioned length or hapax rate; they do not transfer to a
  LUAR cosine, so (c) is an APPROXIMATION: S-norm of the LUAR cosine against an impostor cohort
  (25 messages per TRAIN-split author of the fit dataset, comparator `luar_snorm`, already
  computed in `x5_reddit_questioned-bb711d98-a18dab61` on exactly the same val pairs), followed by
  logistic calibration with the same size terms fitted directly on the calibration half.
  Control (a2): the same direct logistic on raw E2. Available for the forum register only (no
  other register has S-norm scores on the deployed val pairs; re-embedding is out of budget).
- (d) Bi-Gaussian equal-variance: same/different-author s ~ N(mu1, v), N(mu0, v), pooled v.

## Data (val split only; authors already author-disjoint from train/test)
Registers' default routes from `scripts/build_profile.py` REGISTERS: forum (reddit), email
(enron v2), irc (ubuntu, x11 val), sms (nus). Val authors are split into the deployed salted
halves (H0 = calibration, H1 = evaluation). Distinct authors per half are reported in R2.md.

## Evaluation design
- Primary: 2-fold author cross-fit: fit on H0 -> score H1, fit on H1 -> score H0; pairs crossing
  halves are dropped (as deployed). Every scored pair's authors were unseen by its calibrator.
- Secondary: deployed direction only (H0 -> H1); (a) must reproduce the reference run's
  evaluation-half Cllr (sanity check).
- Conditions: (known, questioned) with questioned >= 5 (deployed minimum); pooled = all of them.
  Calibrators are fit on all calibration pairs (all questioned sizes), as deployed.

## Metrics
- Cllr (bits) per condition and pooled; author-grouped vertex bootstrap (B = 1000, seed 0) of the
  paired difference method - (a) (same replicate for all methods).
- Cllr_min (PAV on the evaluated pairs), Cllr_cal = Cllr - Cllr_min.
- Project primary: TPR at FPR <= 5% (oracle step rule) on positives vs same-topic different-author
  negatives, pooled over gated conditions; expected identical for (a), (d) (monotone in s).
- log10 LR range: min, 1st/99th percentile, max on evaluated pairs.
- Distinct authors per condition.

## Decision rule (predeclared)
Replace (a) only if a method's pooled Cllr difference vs (a) has its 95% CI entirely below 0 in
the primary cross-fit analysis AND no condition has a CI entirely above 0. Judged per register;
a method must pass in every register where it is available to be proposed as the global default.
Otherwise keep (a) (CLAUDE.md rule 8).
