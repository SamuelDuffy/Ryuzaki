# W3-A: fusion, calibration and decision policy (task note)

- **Built:**
  - `textstyle_core/{fusion,calibration,decision}`
  - `textstyle_eval/fusion_run.py`, `scripts/run_fusion.py`
  - paired tests in `scripts/w3a_paired_cllr.py` (`--metric cllr|tpr5`)
- **Decisions:** `docs/decisions/ADR-fusion.md`.
  - LUAR-only is the default.
  - Platt calibration per community.
  - The ≥5 questioned-message gate.
  - slice_max + conformal thresholds.
- **Experiment log:** `experiments/notes/W3A.md` (runs 1–5).
- **Ablations:** E4 (LUAR+stylometry) and E5 (full fusion) were done on Enron, Reddit and SMS.
  E6 (+STAR) was not done on these corpora; STAR was tested in X9 (Wikipedia), where it led.
- **Known limits:**
  - small evaluation halves;
  - the global threshold costs recall on short SMS;
  - the Enron adapter quote leak (rerun pending your OK);
  - the sealed test has not been run (W4-A).
