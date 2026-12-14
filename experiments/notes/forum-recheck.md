# Forum re-check: results (thread IDs from `root`)

Date: 2026-12-13. Research only. Plan, frozen before scoring:
`experiments/notes/forum-recheck-plan.md` (commit 520578d, Amendment 1 in fd9ff93). The
deployed profile `profile-luar-bac18e3a`, its README and model-card references, and the product
settings are unchanged.

## Verdict
**The forum route is not validated under the predeclared rule.** The recommendation is to mark
it "not validated" until a rebuilt profile passes.

- On the verdict population (fresh 2016 accounts, candidate profile), the four pooled
  different-author cells pass. All four `negative_same_conversation` cells fail.
- The failure is **not only a sample-size effect.** Amendment 1 noted that the k = 25 cells
  could not pass at 30 pairs. But the measured same-conversation false-SUPPORTS rate is also
  above 5% in three of the four conditions (6.7 to 6.8%). That includes 10×5, which has 133
  authors.
- The deployed route, applied to the same authors, fails the same cells with the same counts
  or worse. The thread fix did not create the problem. It made a previously unmeasured
  stratum measurable.

Source: `artifacts/analyses/forum_recheck-candidate-fresh2016-e9d17ce1/report.json`, under
`decision_rule`. The rule is predeclared: every cell's false-SUPPORTS upper 95% CI must be
≤ 5%, with at least 30 authors per cell.

| condition | all different-author: false SUPPORTS | upper CI | same-conversation: false SUPPORTS | upper CI | pass |
|---|---|---|---|---|---|
| 10×5 | 47/1660 = 2.8% (509 authors) | 4.3% | 9/133 = 6.8% (133) | 16.1% | no |
| 10×10 | 24/1660 = 1.4% (509) | 2.8% | 4/133 = 3.0% (133) | 10.8% | no |
| 25×5 | 23/1557 = 1.5% (509) | 2.6% | 2/30 = 6.7% (30) | 26.1% | no |
| 25×25 | 30/1557 = 1.9% (509) | 3.3% | 2/30 = 6.7% (30) | 24.4% | no |

CIs use the deployed tables' estimator: an author-grouped two-way bootstrap with 1000
resamples and seed 0, and Clopper-Pearson at 0/n. The "authors" counts are the estimator's
`n_authors`.

## Candidate profile
- **`profile-luar-f097d30a`.** Bundle sha256
  `b762e9eb14c7f7c173a44dc01806163ebccfed1c097cd0f11294bd0015ddce74`. Bundle:
  `data/models/profile-luar-f097d30a.pkl` (gitignored). Metadata:
  `artifacts/models/profile-luar-f097d30a.json`.
- It was built with `scripts/build_profile.py --with-candidate email_technical
  --forum-recheck`. Only the forum route differs from bac18e3a; every other register's
  metadata is identical.
- The forum route is marked `candidate: forum_recheck` and `stale_inputs: [mismatch,
  topic_warning]`. It is not deployable as built.
- Forum thresholds:

  | threshold (log10 LR) | candidate | deployed |
  |---|---|---|
  | support | 0.5846 | 0.5899 |
  | inconsistent | -0.7106 | -0.6609 |

  Minimum questioned messages: 5. Calibration population: "convokit_subreddit val
  calibration-half authors (thread IDs from root)", 100 authors, with 712 same-author and 1280
  different-author pairs (`artifacts/runs/forum_recheck_luar_q5_slicemax_auth-15ef04f4/fusion.json`).
- Runs:
  - `forum_recheck_reddit_train-d188beaa-bc2a2920`: 936 authors, 32,128 pairs.
  - `forum_recheck_reddit_val-570047f0-bc2a2920`: 200 authors, 6,600 pairs.
  - The reference run is `forum_recheck_luar_q5_slicemax_auth-15ef04f4`.

## Dataset change, splits and pairs (no scores)
Source: `artifacts/analyses/forum_recheck_splits-6807534e/report.json`.
- **Thread IDs:** 136,175 of 136,175 messages now carry a thread ID. Before the fix, none did.
- **Splits:** the train, val and test author sets are identical between the two builds:
  936, 200 and 200 authors. The split manifest hash `61b3d023a03c` is unchanged.
- **Legacy pairs:** the legacy config still reproduces pair manifest `728df6a3`. The
  thread-aware manifest is `bc2a29202dbf`.
- **Same-conversation negatives now exist** (pairs per split, k = 10 / k = 25; shortfalls in
  brackets):

  | split | k = 10 | k = 25 |
  |---|---|---|
  | train | 583 (353 short) | 183 (753 short) |
  | val | 77 | 25 |
  | test | 57 | 13 |

  The sealed W4-A test was not used.

## Fresh test population (verdict population A)
- Source: `artifacts/analyses/forum_recheck_fresh_pool-e6525a57/report.json` and run
  `forum_recheck_fresh2016-4d8ed4fa-9a7b367b` (SEALED_TEST, E2 only, run once).
- Pool: 509 eligible authors from 2016. Accounts were excluded if active from 2017 on or ever
  active in camping or chess (394,598 accounts on the exclusion list).
- Pairs: 16,464 in all; 8,232 pass the gate (at least 5 questioned messages, inside the size
  range).
- Same-conversation negatives: 133 at k = 10 and 30 at k = 25.

### Same-author SUPPORTS (reported, not gated)

| condition | candidate, fresh 2016 | deployed, fresh 2016 | deployed, W4-A sealed (2018) | deployed, validation table |
|---|---|---|---|---|
| 10×5 | 353/529 = 66.7% [62.3, 70.6], 509 authors | 359/529 = 67.9% [63.3, 71.8] | 165/208 = 79.3% [73.5, 84.9], 200 | 78/104 = 75.0% [66.7, 83.2], 100 |
| 10×10 | 409/529 = 77.3% [73.5, 80.7], 509 | 414/529 = 78.3% [74.5, 81.8] | 179/208 = 86.1% [81.2, 90.4], 200 | 91/104 = 87.5% [81.3, 94.0], 100 |
| 25×5 | 297/370 = 80.3% [76.4, 84.2], 365 | 289/370 = 78.1% [74.1, 82.4] | 114/144 = 79.2% [72.5, 86.0], 139 | 60/69 = 87.0% [78.3, 94.2], 69 |
| 25×25 | 366/370 = 98.9% [97.8, 99.7], 365 | 362/370 = 97.8% [96.5, 99.2] | 141/144 = 97.9% [95.3, 100], 139 | 68/69 = 98.6% [95.7, 100], 69 |

Sources:
- fresh 2016: `forum_recheck-candidate-fresh2016-e9d17ce1` and
  `forum_recheck-deployed-fresh2016-c46d83ed`;
- W4-A: `w4a_apply-forum-test-a52797f6`;
- validation: `forum_recheck-deployed-reference-c331c218`, which matches the
  case-validation tables of bac18e3a.

Positives now avoid shared threads where they can. On the fresh pool, same-author SUPPORTS is
lower than in the 2018 figures at 10×5 and 10×10, by roughly 8 to 13 points. Two things move
together here, so this gap cannot be split between them: the thread control, and a pool that
is two years older and spans a full year.

### False SUPPORTS by stratum, fresh 2016, candidate profile
Different-author pairs per condition. Each cell is false SUPPORTS / pairs, with distinct
authors in brackets.

| condition | random | same_topic | length_matched | same_conversation |
|---|---|---|---|---|
| 10×5 | 6/509 (509) | 25/509 = 4.9% [2.0, 8.2] | 7/509 | 9/133 = 6.8% [0.8, 16.1] |
| 10×10 | 4/509 | 11/509 = 2.2% | 5/509 | 4/133 = 3.0% |
| 25×5 | 3/509 | 12/509 = 2.4% | 6/509 | 2/30 = 6.7% |
| 25×25 | 4/509 | 14/509 = 2.8% [0.8, 5.4] | 10/509 | 2/30 = 6.7% |

The deployed route on the same pairs:
- pooled false SUPPORTS: 51/1660 (10×5), 27/1660 (10×10), 20/1557 (25×5) and 25/1557 (25×25);
  all upper CIs are ≤ 4.6%;
- same-conversation: 9/133, 6/133, 2/30 and 2/30.

### Primary metric (secondary here): TPR at FPR ≤ 5% vs same-topic negatives
On the fresh pool, all 509 authors:
- **candidate:** 0.839 [0.798, 0.884];
- **deployed:** 0.855 [0.801, 0.892].

The deployed W4-A sealed figure was 0.857 [0.763, 0.929].

Exploratory, vs same-conversation negatives: candidate 0.783 [0.665, 0.905], deployed 0.778
[0.655, 0.903].


## Validation (population C; descriptive)
Source: `forum_recheck-candidate-reference-fb054e65`, the candidate's reference eval half,
100 authors. The rule fails here too.
- Pooled false-SUPPORTS upper CIs are 8.0, 6.3, 3.6 and 11.8%. The deployed route's
  validation figures were 12.2, 9.6, 9.2 and 13.7% (`forum_recheck-deployed-reference-c331c218`).
- The same-conversation cells have 29 or 10 authors, so they are insufficient.

No case arose where the validation failed and the test passed.

## Deviations
- **Amendment 1, an observation made before scoring.** The k = 25 same-conversation cells
  have only 30 pairs, so those two cells could not pass. Nothing was changed.
- **Run provenance.** The fresh test run's manifest records `dirty_tree: true` and git sha
  a54480c. The runner reads git status when the run ends. During the run, a54480c was
  committed (no change to scoring code) and the untracked task note
  `docs/notes/forum-recheck.md` was written. The code that encoded and scored was the
  committed dataset and runner code of fd9ff93.
- No other deviations. The configs, seeds, rule and populations ran as frozen.

## Runtime (wall clock, Apple M5 CPU)
| step | time |
|---|---|
| split check | 255 s |
| fresh-pool count | 112 s |
| train run | 714 s |
| val run | 240 s |
| fusion | 26 s |
| candidate build | 13 s |
| fresh test run | 2,314 s |
| applies | about 2 min each |

In total, about 64 minutes of compute.

## Limits
- The fresh pool is 2016, two years before calibration, and each author's messages span a
  year. The same-author drop mixes the thread control with this time shift.
- "Same conversation" means a whole submission thread (`root`). Same-conversation impostors
  need k messages each inside shared threads, so they are few, especially at k = 25.
- One seed. "Possible pretraining overlap": LUAR was trained on Reddit. Accounts stand in for
  people.
