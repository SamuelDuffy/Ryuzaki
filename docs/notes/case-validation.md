# Case-condition validation (report schema 1.2) and declared genre

Owner approval: schema 1.1 → 1.2 contract change approved 2026-11-25. The sealed test (W4-A)
runs after the report work, on a frozen profile.

## What was built
- **Schema 1.2** (`packages/core/textstyle_core/schemas/reports.py`): optional
  `ComparisonReport.case_validation` (`CaseValidation`, `OutcomeRates`, `ValidatedRate`). Old
  clients are unaffected.
- **Tables** (`packages/eval/textstyle_eval/case_validation.py`). For each register and each
  validated known × questioned message count (only conditions with ≥ 5 questioned messages):
  - Inputs: the reference run's evaluation-half log10 LRs, with the deployed thresholds applied.
  - For same-author and different-author pairs separately: SUPPORTS / INCONCLUSIVE /
    INCONSISTENT rates, plus how often the LR points the wrong way; distinct authors; Cllr.
  - CIs: author-grouped bootstrap.
  - Zero-count rates (0/n or n/n): exact Clopper-Pearson bounds with the author count as n.
    A bootstrap of 0/n collapses to [0, 0], which would be false certainty.
  - Built into the profile by `scripts/build_profile.py`
    (`artifacts/models/profile-luar-0797a72c.json` holds every table).
- **Lookup** (`textstyle_api.scoring_wiring.lookup`): the reported condition is the largest
  validated known count ≤ the case's, then the largest questioned count ≤ the case's. It is
  never a condition with more text than the case, so it is never optimistic.
- **Web**: a "Validation for this case's conditions" card. The demo fixture is schema 1.2 with
  no case-validation numbers.
- Acceptance: every scored report through the HTTP API carried case validation (57/57 SMS).

## What the tables show (eval half, deployed thresholds)
Different-author pairs given SUPPORTS (false matches):
- email: 10×5: 5/42 (12%; CI upper bound 33%; 18 authors); 10×10: 2/42; 25×5: 1/41;
  25×25: 2/41.
- forum: 5–9 of 151–152 per condition (3–6%).
- irc: 3–7 of 183–195 (2–4%).
- sms: 0 in every condition except 50×50 (1/48). Each sms "0" has an upper bound of about 15%
  (only 21–22 authors).

Same-author pairs given INCONSISTENT (false exclusions):
- irc 10×5: 16/191 (8%);
- everywhere else ≤ 1/104 (forum) or 0–2.

**Email with few messages exceeds the 5% false-match design target on unseen authors.** The
report now shows this per case. It suggests tightening the email small-sample thresholds;
not done, because that is tuning and must happen before the freeze.

## Declared genre (fix for a silent calibration error)
- **Finding** (acceptance on 60 SMS pairs): the API's LR differed from the validated LR by up
  to 1.12 log10 (a factor of ~13) on about 10% of pairs. Diagnosis, step by step:
  - raw LUAR cosine: identical to validation (60/60 direct; one pair off by 0.005 after the
    upload round trip);
  - the deployed `log10_lr` reproduces all 6,270 validation LRs exactly;
  - the cause: the register gate chose the calibration population from the questioned text
    and misassigned **9/60 SMS** (forum 6, email 3) and **6/60 email** (irc 2, forum 3,
    wiki_talk 1). Forum and IRC: 60/60 correct.
- **Fix:** an optional `writing_register` form field on `POST /v1/comparisons`.
  - The examiner states the genre and it selects the calibration.
  - The automatic check still runs; agreement or disagreement ("GENRE CHECK DISAGREES") is
    written into the report.
  - Without a declaration the old automatic behaviour remains, with a note saying it is less
    reliable for SMS and email.
  - The web flow has a genre selector. `scripts/acceptance_api.py` declares the genre by
    default (`--auto-register` gives the old behaviour).

## Acceptance after the fix (genre declared, 60 held-out pairs each)
- **SMS**: LR matches the validated run to machine precision on 90% of pairs. Max gap 0.08
  (the one pair whose whitespace changes on upload); was 1.12. 27/27 answers agree with the
  validated decision.
- **Email**: max gap 9e-16 (was 0.66); 24/24 answers agree. The remaining false SUPPORTS is
  the model's own (the validated decision is the same), in line with the email small-sample
  rate above.
- **A second cause, in the test harness itself:** it flattened line breaks when writing
  transcripts. For email that alone moved LRs by up to 0.66 log10 (median 0.17). The harness
  now keeps them (the txt parser reads continuation lines). **Forensic consequence:** the
  export format matters for email. The report now says so in its limitations.

## Known limits
- Validation authors aren't the case's authors. Performance on the case's own community can
  differ (the community-calibration backlog item).
- Small author counts (email 15–18, SMS 16–22) give wide CIs. The report shows them.
- Message-count conditions are a grid. A case between grid points gets the lower one
  (conservative, but possibly pessimistic).
