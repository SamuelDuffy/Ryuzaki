# Model card: Ryuzaki deployed profile `profile-luar-bac18e3a`

Metadata, thresholds and validation tables: `artifacts/models/profile-luar-bac18e3a.json`.
`bac18e3a` is `profile-luar-1668bbdc` rebuilt on 2026-12-13 with
`scripts/build_profile.py --with-candidate email_technical`: every value in `1668bbdc`'s metadata
is unchanged; it adds the schema 1.4 records (tested conditions, LR bounds, R7 mismatch cells)
that T03 needs to give a verdict. The validation results below were measured on `1668bbdc`.
Below, "this profile" means both.

It is `profile-luar-2c424d74` plus one declared-only route, **technical email** (W6, ASF
mailing lists; sealed-tested 2026-12-03, `docs/notes/W6.md`): calibration population "ASF
technical mailing lists, val calibration half, 123 authors" (people), SUPPORTS ≥ 0.833 /
INCONSISTENT ≤ −0.740 log10 LR, known 10–25 and questioned 10–25 messages, fewer than 10
questioned → INCONCLUSIVE. Chosen only when the examiner declares `email_technical`. Every
other route, gate and the comparator are identical to 2c424d74
(`artifacts/analyses/profile_regression-32af7ca3`). Its AI-gate thresholds are borrowed from
business email.

`profile-luar-2c424d74` is the W5 frozen profile `profile-luar-db84891f` (sealed-tested 2026-11-29) with one
correction: db84891f was built with an old-format AI-gate thresholds report, picked by file
date, which made the API fail at the AI-gate step. 2c424d74 carries the W4-A AI-gate
thresholds again; its policies, bands and validation tables are identical to db84891f. The
sealed tests score the likelihood ratio only, so their results apply unchanged.

Apart from that, it equals the W4-A profile `profile-luar-4ca64b1d`
(frozen 2026-11-26, sealed-tested once, `docs/notes/W4-A.md`) in every genre's thresholds, plus:
an IRC calibration band for at least 100 known and 10 questioned messages (sealed-tested on
fresh nicks, `docs/notes/W5.md`) and the X18 topic-overlap warning (a report note only). The bundle itself
(`data/models/*.pkl`) is not committed: its gate vocabularies contain text fragments.

## What it does
- Input: two collections of short messages, a KNOWN side (A) and a QUESTIONED side (B),
  plus the genre declared by the examiner.
- Output: a validation-calibrated log10 likelihood ratio for "same author" vs "a different
  member of the named reference population"; a SUPPORTS / INCONSISTENT / INCONCLUSIVE label
  where validation allows one; error rates measured under the case's conditions; readable
  style habits (illustration only).
- It compares writing style. **It does not identify anyone** and has no search, ranking or
  "find alts" mode.

## Components
| Part | What | Source |
|---|---|---|
| Style encoder | LUAR (`rrivera1849/LUAR-MUD`, pinned revision), 512-d author embedding; messages truncated to 32 tokens, groups of ≤ 16 messages averaged | Rivera-Soto et al. 2021; digest `docs/references/luar.md` |
| Score | Cosine of the two sides' mean embeddings (uncalibrated similarity) | `textstyle_core.scoring` |
| Calibration | Platt (logistic) on the score plus log known size, log questioned size and score × log questioned size, fitted per genre on a calibration half of validation authors | `textstyle_eval.fusion_run`, ADR-fusion |
| Decision thresholds | One support / one inconsistent log10 LR per genre, meeting ≤ 5% false SUPPORTS and ≤ 5% false INCONSISTENT in every calibration size cell, with errors counted over **authors** | ADR-thresholds-authors |
| Gates (→ INCONCLUSIVE) | < 5 questioned messages; known/questioned register mismatch (gate distance ≥ 0.7); possible AI-assisted text (per-genre thresholds); genre without a calibration population | X13, `scripts/build_profile.py` |

Thresholds (log10 LR, support / inconsistent): forum 0.590 / −0.661, IRC 0.721 / −0.632,
email 1.422 / −1.237, SMS 1.457 / −1.543. IRC band (≥ 100 known and ≥ 10 questioned): 0.437 /
−1.218, with its own calibration. Below either minimum, the known text is cut to 25 messages
and the default IRC calibration is used.
Technical email (declared only, 10–25 known × 10–25 questioned): 0.833 / −0.740.

## Data
- **Encoder training** (by its authors, not us): Reddit comments from about 1M users. The
  date range is unverified, so there is possible pretraining overlap with our Reddit data.
- **Calibration populations** (validation calibration halves; author-disjoint from the test):
  - ConvoKit subreddits (forum, 100 authors);
  - Enron v2 (email, 23);
  - Ubuntu IRC (195 nicks; the 100-known band: 203 nicks from the larger W5 build);
  - NUS SMS (25).
  - Rights decisions are in `docs/dataset_cards/`.
- **Sealed test:** forum 200, email 41, IRC 386, SMS 47 unseen authors (W4-A); IRC band:
  1,959 fresh nicks with 110–199 lines (W5, second pass on that pool, declared in advance).

## Performance (sealed test; author-grouped 95% CI)
| Genre | TPR @ FPR ≤ 5% (hardest negatives) | ROC-AUC | Cllr | False SUPPORTS (range over sizes) | True SUPPORTS (range) |
|---|---|---|---|---|---|
| Forum* | 0.857 [0.763, 0.929] | 0.985 | 0.234 | 1.7–4.3% (10×5 CI to 7.8%) | 79–98% |
| Email | 0.793 [0.558, 0.893] | 0.948 | 0.475 | 0% (≤ 8.6%) | 0–11% |
| IRC | 0.733 [0.667, 0.795] | 0.948 | 0.439 | 0.6–2.5% | 37–94% |
| SMS | 0.656 [0.482, 0.840] | 0.943 | 0.459 | 0–1.1% | 2–52% |

\* Possible pretraining overlap.

IRC band (W5 sealed, fresh nicks): 100 × 10 TPR 0.933 (vs 0.888 at 25 × 10 on the same nicks;
difference +0.044 [+0.002, +0.096]); false SUPPORTS 3.5% (100 × 10), 2.9% (100 × 25); true
SUPPORTS 92.2% and 99.7%. 100 × 100 has no same-author pairs in that pool (untested).

False INCONSISTENT (true author wrongly excluded): IRC 10×5 and 10×10 4.4% [2.3, 6.5]; all
others ≤ 2.6%.

## Intended use
Hypothesis-driven comparison of two named accounts or text collections by a trained examiner,
who declares the genre, reviews the validation table and limitations, and interprets the LR
in the context of the case.

## Out of scope / do not use for
- Identifying an unknown writer; searching, ranking or screening a population of accounts.
- Genres and languages without a calibration population (essays, encyclopedic text,
  non-English): the system answers INCONCLUSIVE.
- Fewer than 5 questioned messages.
- Text that is AI-assisted, translated, deliberately disguised or written in a different
  register from the known text. Validation shows these break style evidence (X7, X8, X10);
  the gates catch some but not all.
- Any automated decision about a person without examiner review.

## Known limitations
- Small calibration populations for email and SMS: wide CIs, and the categorical label is
  rarely given.
- One community per genre. Performance on the case's own community can differ (tight
  communities write alike; `docs/backlog/community-homogeneity.md`).
- Export format matters: flattening line breaks changed email LRs by up to 0.66 log10.
- The test split is now used. Any change to the model, thresholds or gates needs a new
  freeze and a new unseen test population.

## Ethics and privacy
- Uploaded files live only for the job's lifetime (1 hour by default).
- The audit trail keeps hashes and results, never message text; subjects' names are hashed
  (pseudonymous, not anonymous).
- Misuse risk: alt-finding or deanonymisation. Mitigated by having no search capability, a
  scope guard on the plan agent, examiner approval of every action, and audit logging.
