# R1 plan: make the existing LR defensible (ELUB, Cllr split, Tippett, verbal scale)

Written BEFORE any experiment was run. Validation data only; the sealed test split (W4-A) is
not read.

## Questions
1. Does the calibrated log10 LR the deployed profile (`profile-luar-1668bbdc`) produces exceed
   what its calibration data can support, and does the current `_EPS_FLOOR` clip stop that?
2. Is the remaining Cllr mostly discrimination loss (Cllr_min) or calibration loss (Cllr_cal)?
3. Do the UI verbal strength bands match the ENFSI 2015 verbal scale?

## Hypotheses
- H1: the deployed calibrator is Platt (logistic), so `_EPS_FLOOR` (which only applies to the
  isotonic branch of `ScoreCalibrator.log10_lr`) caps nothing on the deployed path; LRs are
  unbounded and can exceed the ELUB of the calibration half.
- H2: ELUB capping changes Cllr on the evaluation half by less than its bootstrap CI.
- H3: Cllr_cal is a minority of Cllr in most conditions (fusion.json reports cllr_min close to
  cllr on the pooled slice).

## Populations (routes of the deployed profile, read from artifacts/models/profile-luar-1668bbdc.json)
| route | train run | val run | reference run | min questioned |
|---|---|---|---|---|
| forum | w3a_reddit_train-833970de-728df6a3 | w3a_reddit_val-6999bac0-728df6a3 | w3a_reddit_luar_q5_slicemax_auth-621179ac | 5 |
| email | w3a_enron_v2_train-aa4c3c59-375f9185 | w3a_enron_v2_val-c8a1a926-375f9185 | w3a_enron_v2_luar_q5_slicemax_auth-c9166aee | 5 |
| irc | w3a_ubuntu_train-96c3d34c-cb31e9ca | x11_ubuntu_val-d2804431-cb31e9ca | w3a_ubuntu_luar_q5_slicemax_auth-2c2ccc16 | 5 |
| irc k100 band | w5_ubuntu_big_train-15213ce8-f54d1e29 | w5_ubuntu_big_val-ce3e9099-f54d1e29 | w5_ubuntu_k100_luar_q5_slicemax_auth-b9d7a51d | 10 |
| sms | w3a_reddit_train-833970de-728df6a3 | w3a_nus_val-cb82e57b-e8c5ee64 | w3a_nus_luar_q5_slicemax_auth-c4c80bad | 5 |
| email_technical | w6_asf_train-0e65b5ee-6a18eaf7 | w6_asf_val-6e34fec6-6a18eaf7 | w6_asf_luar_q5_slicemax_auth-423c2dd4 | 10 |

Each route is refit with `textstyle_eval.fusion_run.fit_policy` (the profile's own code path,
same kwargs as `scripts/build_profile.py`) and its thresholds are checked against the reference
run. `fit_policy` already splits the val authors into two author-disjoint halves: the
calibration half (fits the Platt calibrator and thresholds) and the evaluation half (never
fitted on). So no cross-fitting is needed:
- ELUB bounds are computed from calibration-half LRs (the calibration population).
- Cllr, Cllr_min, Cllr_cal, capping counts and Tippett data are measured on the evaluation half.
Author counts (distinct people, via `by_unit`) are reported per route and condition.

Conditions = (known messages, questioned messages) with questioned >= the route's minimum, as in
`case_validation.condition_tables`, plus a pooled row.

## Methods
- ELUB (Vergeer et al. 2016): for threshold t > 1 the system beats the neutral LR=1 system at
  prior odds 1/t iff P(LR > t | Hs) > t * P(LR > t | Hd); for t < 1 iff
  P(LR <= t | Hs) < t * P(LR <= t | Hd). One misleading dummy is added to each class (an Hd
  comparison above every t, an Hs comparison below every t). Upper bound = the last grid point
  (log10 step 0.01, starting at 0) before the condition first fails; lower bound symmetric.
  Bounds per condition and pooled (q >= min) from the calibration half.
- `_EPS_FLOOR` comparison: what the clip actually caps on the deployed (Platt) path, and the
  bound it WOULD impose on the isotonic path (eps = max(1e-4, 1/(2N)), shifted by the prior).
- Cllr_min: exact PAV on the evaluation pairs (no eps clip; a class whose PAV posterior is 0/1
  contributes 0 cost there). Cllr_cal = Cllr - Cllr_min. Also report the repo's
  `cllr_min` (eps-clipped) for comparison.
- CIs: author-grouped vertex bootstrap (`author_grouped_bootstrap`, B=1000, seed 0) for Cllr,
  Cllr_min, Cllr_cal; `paired_bootstrap` for dCllr = Cllr(ELUB-capped) - Cllr(raw).
- Tippett data: per condition, for a log10 LR grid, the fraction of same-author pairs with
  LR >= x and different-author pairs with LR >= x (raw and ELUB-capped); PNGs.
- Decisions: count evaluation-half pairs whose SUPPORTS/INCONCLUSIVE/INCONSISTENT decision would
  change under ELUB capping (a bound inside the threshold band would block a decision).

## Decision rule (fixed now)
Adopt per-condition ELUB (from the calibration half) on a route if BOTH:
1. it binds: at least one evaluation-half LR, or the calibration-half max |LR|, lies outside the
   bounds (otherwise it is harmless but documentary only: still report the bound);
2. the paired dCllr CI on the pooled q>=min slice does not lie entirely above 0 (capping does
   not make Cllr worse beyond the CI), and no condition has a dCllr CI entirely above 0.
And additionally: if an ELUB upper bound is below the route's SUPPORTS threshold (or the lower
bound above the INCONSISTENT threshold), flag it; capping must then also apply to decisions
(the threshold cannot be reached), and the count of decisions that would change is reported.
If the rule fails on a route, keep the current behaviour there and report why.
Verbal scale: report any band that differs from ENFSI 2015 and proposed wording; no UI edit.
