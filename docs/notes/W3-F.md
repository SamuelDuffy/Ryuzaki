# W3-F: real scorer behind the API (2026-11-25)

## What was built
- **Contract (approved by the owner 2026-11-25):** `ComparisonReport.log10_likelihood_ratio`,
  optional and only valid with a named `calibration_population`.
  - Report schema 1.1; `apps/api/openapi.json` and `apps/web/lib/api/schema.d.ts` regenerated.
  - The web report view shows the LR on an ENFSI-style verbal scale, with its direction and
    population.
- **`textstyle_eval.fusion_run.fit_policy`:** the fitting part of `run_fusion`, shared by
  validation and deployment.
  - The refactor reproduces `w3a_nus_fusion_q5_slicemax-cdee406a` byte for byte
    (predictions, fusion.json, metrics.json, run ID).
- **`scripts/build_profile.py`:** builds `data/models/profile-luar-<hash>.pkl` with metadata
  in `artifacts/models/profile-luar-<hash>.json`.
  - It contains a LUAR-only size-conditioned fusion, Platt calibration and run-5 thresholds per
    register: forum (Reddit), email (Enron v2), sms (NUS, fusion from Reddit train).
  - It also bundles the register gate (τ = 0.5) and the AI gate with per-genre thresholds.
  - It refuses to build if a refit threshold differs from its validated run.
- **`apps/api/textstyle_api/scoring_wiring.py` (`LuarPipeline`):** enabled with
  `TEXTSTYLE_PROFILE_BUNDLE=<pkl>`, which adds the `luar` model profile. Pipeline order:
  1. quality gate;
  2. register gate;
  3. a calibrated register is required;
  4. AI gate;
  5. size range: too few known messages gives INCONCLUSIVE, too many are evenly subsampled,
     never extrapolated;
  6. LUAR → LR → DecisionPolicy.
  - File A is known writing and file B is questioned writing.
- **LUAR/STAR loaders** now pass `trust_remote_code=False` explicitly. Remote code was never
  run, but the loader asked interactively, which could block a server.

## Verification
- Tests: `tests/w1_g_api/test_scoring_wiring.py` covers every branch with a synthetic bundle.
  `make check`: 561 passed.
- **Deployment equals validation:**
  - 24 random NUS SMS evaluation pairs scored through the bundle and LUAR reproduce the
    validated run's log10 LR (`w3a_nus_luar_q5_slicemax-e912aa73`) to ≤ 7e-16.
  - End to end over HTTP (FastAPI test client, in memory): a same-author SMS pair gives
    SUPPORTS with log10 LR 1.4207 (validated 1.421). A different-author pair gives INCONCLUSIVE
    (between thresholds) with log10 LR 0.9396 (validated 0.940).

## Known limits
- Calibrated registers are forum, email and sms only. IRC, essay and Wikipedia are INCONCLUSIVE
  (`no_calibration_population`) until W3-A runs exist for them. Ubuntu is the natural next one.
- Calibration is only valid inside the fitted size range: known 10–25 messages (10–50 for sms),
  questioned up to 25 (50).
- The AI gate has seen one generator. The register gate's unseen-register behaviour is
  untested.
- Enron v2's 10 vs 5 slice exceeds 5% false SUPPORTS (W3-A run 6). The policy is unchanged; it
  needs more calibration authors.
- `calibrated_score` (a posterior probability) is left empty on purpose: it would need a prior,
  which is the court's business, not the tool's.
