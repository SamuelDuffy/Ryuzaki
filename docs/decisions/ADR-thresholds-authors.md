# ADR-thresholds-authors: count calibration authors, not pairs, when setting decision thresholds

Status: ACCEPTED by the owner, 2026-11-26. Supersedes the threshold rank in ADR-fusion §4
(`conformal` → `conformal_authors`). Everything else in ADR-fusion stands.

## Context
- ADR-fusion's thresholds used the split-conformal order statistic over calibration **pairs**.
  With about 40 different-author pairs per email slice, that allows 1 calibration pair above
  the support threshold.
- But those pairs come from about 23 authors, and pairs sharing an author are not
  independent (CLAUDE.md rule 7: sample sizes are authors).
- The case-validation tables (schema 1.2) showed email 10 known × 5 questioned giving false
  SUPPORTS on 5/42 evaluation-half different-author pairs (12%), above the 5% target.

## Decision
- `textstyle_core.decision`, rank `conformal_authors`:
  - the allowed number of calibration errors comes from the conformal count over distinct
    authors, a = max(floor(0.05 · (n_authors + 1)) − 1, 0);
  - it is then scaled to pairs: floor(a · n_pairs / n_authors).
- With fewer than 39 calibration authors, a = 0: the support threshold sits above every
  calibration different-author pair. With many authors it matches pair-counted conformal.
- Applied to **all** genres (not only email), so the rule wasn't cherry-picked for the genre
  that triggered it.
- Reference runs: `w3a_{reddit,enron_v2,ubuntu,nus}_luar_q5_slicemax_auth-*`.
  Profile: `profile-luar-4ca64b1d`.

## Consequences (evaluation half; old → new)
- **Email** (23 calibration authors): false SUPPORTS 0 in every condition (was up to 5/42).
  **True SUPPORTS 0 everywhere**: email never gives the categorical SUPPORTS label.
- **SMS** (25 authors): false SUPPORTS 0 (was 1/48 at 50×50). True SUPPORTS only at 25×25
  (14/44, was 36/44) and 50×50 (7/32, was 31/32).
- **Forum** (100 authors): false SUPPORTS slightly lower (e.g. 10×5: 8 → 7 of 151); true
  SUPPORTS almost unchanged (80 → 78 of 104).
- **IRC** (195 authors): false SUPPORTS about halved (e.g. 25×5: 5 → 1 of 183); true SUPPORTS
  down (10×5: 92 → 73 of 191).
- The **likelihood ratio, calibration and case-validation tables are unchanged** in method;
  only the categorical label moves. Email and SMS reports still give the LR with its
  validation table. This fits evaluative reporting practice (ENFSI), which reports the LR
  rather than a categorical conclusion.

## Honesty notes
- The change was prompted by evaluation-half results. Those numbers are therefore no longer
  untouched; the sealed test (W4-A) is the real check.
- The fix for email and SMS is more calibration authors (another approved email or SMS
  source). Re-splitting can't be done without touching the sealed test split.
