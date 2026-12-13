# R7 plan: mismatch validation matrix for the deployed profile (written BEFORE any R7 result)

## Question
For the DEPLOYED scoring path (`data/models/profile-luar-1668bbdc.pkl`, as used by
`apps/api/textstyle_api/scoring_wiring.py`: LUAR E2 cosine -> size-conditioned fusion -> Platt
log10 LR -> `DecisionPolicy.decide`), how does the method behave on validation authors when the
case departs from the calibration conditions along five axes (roadmap-forensic section 2):
cross-topic, cross-platform/genre, known/questioned time gap, very short questioned
(<= 5 messages), non-English? Which cells can honestly be called "validated"?

## Hypotheses (from prior work, stated before running)
- Cross-topic: same-topic negatives raise false SUPPORTS on forum (X18: 14% warned vs 2.8%,
  overlapping CIs; community-slices: same-list FPR up, CI includes 0). Cross-topic positives
  lose true SUPPORTS (X7 article/talk).
- Time gap: long gaps lose true SUPPORTS but do not raise false SUPPORTS (X21 ASF, X22 IRC;
  raw cosine, train authors, never with the deployed calibration).
- Short questioned: q < 5 always abstains by design; q = 5 has higher false SUPPORTS on email
  (case-validation: 10x5 email was 12% on an older profile).
- Cross-platform: the register gate abstains on ~98% of cross-register pairs (X13, register_gate
  report at tau 0.7); no same-author cross-platform data exists locally.
- Non-English: no local data (all derived corpora are English releases).

## Data (validation split only; the sealed test split is never opened)
Per register, the deployed policy's val run and its validated reference run (evaluation half
= the reference run's pair_ids; calibration half = val pairs whose authors are all outside the
evaluation half, used ONLY to set proxy cut-offs, never scored as a result):
| register | val run | reference run (eval half) |
|---|---|---|
| forum | w3a_reddit_val-6999bac0-728df6a3 | w3a_reddit_luar_q5_slicemax_auth-621179ac |
| irc | x11_ubuntu_val-d2804431-cb31e9ca | w3a_ubuntu_luar_q5_slicemax_auth-2c2ccc16 |
| irc band k>=100 | w5_ubuntu_big_val-ce3e9099-f54d1e29 | w5_ubuntu_k100_luar_q5_slicemax_auth-b9d7a51d |
| email (Enron) | w3a_enron_v2_val-c8a1a926-375f9185 | w3a_enron_v2_luar_q5_slicemax_auth-c9166aee |
| email_technical (ASF) | w6_asf_val-6e34fec6-6a18eaf7 | w6_asf_luar_q5_slicemax_auth-423c2dd4 |
| sms | w3a_nus_val-cb82e57b-e8c5ee64 | w3a_nus_luar_q5_slicemax_auth-c4c80bad |

LR and decision per pair: recomputed with the deployed `fitted.log10_lr` and
`fitted.policy.decide` from the profile pickle (the API's own objects), E2 raw scores from the
val run. AI gate is not applied (same as the deployed case-validation tables; stated as a limit).

## Cells
- **baseline** per register: all eval-half pairs the policy answers (q >= policy minimum).
- **cross-topic (labelled)**: forum and email_technical: different-author = `negative_same_topic`
  (same subreddit / same project); same-author = `positive_cross_topic`. Email (Enron):
  different-author = `negative_same_conversation`; no labelled same-author cross-topic.
- **cross-topic (proxy, every register)**: X18 overlap (Jaccard of content words >= 4 letters).
  Different-author: overlap >= 90th percentile of calibration-half different-author pairs (the
  X18 cut-off). Same-author: overlap <= 10th percentile of calibration-half same-author pairs.
- **time gap**: gap = time between the two sides' message spans (0 if they overlap), from
  message timestamps; X21 bins < 7 d, 7-30 d, 1-6 mo, 6-18 mo, > 18 mo, per register where
  timestamps exist. If the existing pairs leave the long bins below the author minimum, a NEW
  run on IRC evaluation-half nicks builds X21-style gap pairs (25 known, 10 questioned, one
  same- and one different-author pair per nick per bin, seed 21) and scores them with the
  deployed LUAR + IRC calibration.
- **short questioned**: q = 5 (the only answered size <= 5) vs q >= 10; q in {1, 3} reported as
  abstention by design (policy minimum), not scored.
- **cross-platform**: (a) existing register_gate report (tau 0.7, deployed); (b) NEW: known side
  from one register's evaluation-half pair and questioned side from another register's
  (different authors by construction), run through the deployed register gate and, when it
  passes, the deployed LR with the questioned side's genre declared. Same-author
  cross-platform: no local data -> "insufficient authors (no data)".
- **non-English**: no local data -> "insufficient authors (no data)".

## Metrics per cell (validation authors only)
Same-author: true SUPPORTS rate, false INCONSISTENT rate (eliminations), abstention.
Different-author: false SUPPORTS rate, abstention, true INCONSISTENT. Cllr on the cell's LRs
(both classes >= 2 pairs). Distinct authors per class. CIs: author-grouped bootstrap (B = 1000,
seed 0, 95%) via `case_validation._rate` (exact Clopper-Pearson with authors as n for 0/n and
n/n) — the same code that builds the deployed tables.

## Decision rule (predeclared)
- Minimum **30 distinct authors per class** (X22's per-bin author rule; community-slices used 20
  negative authors, W6 cells had 100+; 30 keeps sms/Enron honest at ~20 authors).
- A cell is **validated** only if: both classes have >= 30 authors, AND the false-SUPPORTS
  upper 95% CI <= **0.10**, AND (equal weight for eliminations, arXiv 2412.05398) the
  false-INCONSISTENT upper 95% CI <= **0.10**. 0.10 = twice the predeclared 5% FPR design target
  (W5/W6 accepted on point estimate <= 5%; an upper-CI ceiling at 2x is the stricter-in-spirit
  counterpart; with 0 errors it needs >= 36 authors under the authors-as-n bound).
- Also reported: "SUPPORTS-validated" (authors + false-SUPPORTS rule only), so eliminations can
  be judged separately.
- Cells where the policy always abstains are labelled "abstains by design" (no error possible,
  no validation claim).
- Everything else: **not validated**. Too few authors: **insufficient authors**.

## Output
`scripts/r7_mismatch_matrix.py` (+ `scripts/r7_*` helpers) ->
`artifacts/analyses/r7_mismatch_matrix-<hash8>/matrix.json` (counts, rates, CIs, hashed
nothing: author IDs are not written, only counts). Note: `docs/notes/R7.md`.
