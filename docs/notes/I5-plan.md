# I5 plan: the frozen X20 LUAR-vs-STAR detector against R8's iterative impersonation

Written 2026-12-09 BEFORE any I5 scoring (no E2/E3 score of an R8 window has been computed or
looked at). Internal red-team evaluation only. Generated text stays in `data/derived/r8_iter/`
(gitignored); committed outputs (`artifacts/analyses/i5_detector-<hash>/`) hold counts, rates
and hashed author IDs only. No generation: I5 only scores existing windows.

## Why
R8 (`docs/notes/R8.md`, `artifacts/analyses/r8_iter-fda15059/`) found false SUPPORTS rising
1/40 -> 4/40 over 5 rounds of score-feedback rewriting, with the AI-text gate never firing.
Its decision rule compared 40 impersonation windows with 3,160 genuine different-author pairs;
the CI widths differ so much that even the unmodified source text failed it (uninformative).
X20 proposed a LUAR-vs-STAR disagreement detector; R8 suggested applying it frozen to R8.

## Authors (status: exploratory, NOT out of sample)
- The 40 R8 targets and 40 sources are X20's (80 distinct Reddit validation authors, eval half of
  the forum calibration; never test; sealed test split never read).
- The detector was fitted on X20's C1 forgeries + genuine pairs of THESE SAME 40 targets, with
  its threshold set on these same 40 genuine pairs. Hence:
  - the genuine same-author false-alarm rate here is the X20 fit population itself (the same
    known set vs the same genuine set): it is ~5% by construction and carries no information;
  - R8 round 0 IS X20's C1 window (the fit forgeries), so round-0 detection is in sample;
  - rounds 1-5 are new text but the same authors: in-sample authors, out-of-sample windows.
- X20b would be the out-of-sample test: fresh authors (59 targets drawn from val minus X20's 80,
  already manifested, `state_sha256 af8d1b83…`), the detector frozen on X20 rows and applied once,
  and (to cover THIS attacker) the R8 score-feedback loop run on those fresh targets too, with
  its own plan. Nothing in I5 can substitute for it.

## Detector (frozen, no refitting on R8 data)
Exactly X20's rule (`scripts/x20_forgery.py:disagreement_detector`, in-sample variant):
- logistic regression (sklearn defaults) P(genuine | E2, E3) fitted on the committed X20 rows
  (`artifacts/analyses/x20_forgery-9e13c44b/rows.json`), conditions C1 + genuine only;
- threshold = 5th percentile (numpy default linear interpolation) of P(genuine) on the X20 genuine
  rows; flag when P(genuine) < threshold; a missing E2 or E3 counts against the detector
  (impersonation: not flagged; genuine: flagged).
- Check before use: the refit on the committed rows must reproduce X20's reported 30/40 C2 and
  2/40 genuine flags; if not, stop. Coefficients and threshold are written to the results.
- E2 = raw LUAR cosine (`luar`, window 1e6 tokens, min fraction 0), E3 = raw STAR cosine
  (`star`, window 384 tokens, min fraction 0.25), built with `build_comparator` exactly as X20
  (embedding cache `data/cache/embeddings`). Check: recomputed E2/E3 for genuine and C0 must
  equal X20's committed values per pid (|diff| < 1e-4); if not, stop.

## Windows scored (vs the examiner's known set, 25 messages, per target)
- Impersonation: R8 rounds 0..5 (40 each); exploratory: X20 C2 rounds 1..3 (r3 = X20's C2).
- C0: source's unmodified 10 messages (40).
- Genuine same-author: target's own 10-message genuine set (40).
- Genuine different-author: every other author's unmodified window (39 target genuine sets +
  40 source windows minus the target's own = 79 per target; 3,160 pairs), as R8's baseline.
- Decisions: the deployed pipeline (`profile-luar-1668bbdc.pkl`, forum, API quality settings).
  Impersonation/C0/genuine decisions are read from R8's committed rows (matched by pid);
  different-author decisions are recomputed with R8's code path, and their SUPPORTS count must
  reproduce R8's 26/3160, else stop.

## Measures
Rates over targets (one row per target), 95% percentile bootstrap, 2,000 resamples, seed 0,
resampling TARGETS; different-author rates pooled over pairs, bootstrap resamples targets
(clustered). Paired differences: per-target difference, targets resampled jointly.
1. Detection: share of impersonation windows flagged, per round (and among those that are
   SUPPORTS).
2. False alarms: share flagged among genuine same-author (in sample, see above) and among
   genuine different-author windows (unmodified text; a flag here shows the detector acts as a
   second verifier rather than a forgery detector; it also removes false SUPPORTS).
3. Gated false SUPPORTS: SUPPORTS AND not flagged (flagged cases become INCONCLUSIVE), per
   round, C0 and different-author.
4. Cost: true-author SUPPORTS lost (genuine SUPPORTS that are flagged).

## Decision rule (predeclared, paired on the same 40 targets)
Let FS(x) = per-target false-SUPPORTS indicator of window x, FS_g = with the gate applied.
- A. Attack effect, ungated (R8's numbers re-read, no new scoring): D_r = FS(round r) - FS(C0).
  "The attack beats the source's own text at round r" iff the lower 95% CI of D_r > 0.
  Also reported: true-author gap T_r = SUPPORTS(genuine) - FS(round r); "impersonation reaches
  the true author" iff the lower CI of T_r <= 0.
- B. Gate effect: G_r = FS_g(round r) - FS(C0) (gated attack vs ungated no-effort baseline).
  The gate "neutralises the attack" iff, at EVERY round 1..5, G_r <= 0 (point) and its upper
  95% CI <= +0.05.
- C. Cost: true-author SUPPORTS lost <= 2/40 (point). In sample by construction; recorded only.
- Recommendation:
  - "INCONCLUSIVE gate candidate": B holds and C holds. Even then it ships only after X20b
    (fresh authors, frozen threshold) passes X20's defence criterion and the owner freezes it.
  - "warning only": B fails, but the detector flags >= 50% of the impersonation false SUPPORTS
    pooled over rounds 1..5 (point estimate; reported with a target-grouped CI). Flags on
    different-author windows are not counted as a cost here: the gate only matters when the
    pipeline would say SUPPORTS, and there a flag removes a false SUPPORTS.
  - "not at all": neither.
  Rule 8 does not apply (no model choice).

## Known limits (stated now)
- 40 targets, 4 or fewer false SUPPORTS per round: the gated-SUPPORTS numbers rest on a handful
  of targets; CIs are wide. In-sample authors (see above). One register, one 7B generator, an
  attacker that never optimised against STAR: an attacker who does would likely evade the
  detector; a pass here is not evidence of robustness.
