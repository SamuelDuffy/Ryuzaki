# Community slices: are different-author pairs from the same community harder? Plan written BEFORE any result

Backlog item `docs/backlog/community-homogeneity.md`, step 1 ("separate same-community slice").
Analysis only: existing **validation-split** predictions, nothing fitted, trained, calibrated or
deployed, no decision rule changes. Test and sealed runs are refused by the script.

## Question (predeclared)
Among different-author (negative) pairs, does a raw-score comparator separate same-author pairs
less well, and raise more false alarms at the validation 5%-FPR threshold, when both writers
come from the **same community** than when they come from **different communities**, with the
**topic held as constant as the metadata allows**?

## What counts as a community (fixed now, from metadata only)
| Dataset (val run) | Community unit | Topic unit | Can community be separated from topic? |
|---|---|---|---|
| ASF mailing lists (`w6_asf_val`, LUAR E2) | the mailing list (`dev@P`, `user@P` / `users@P`) | the project P | **Yes**: dev@P vs user@P is the same project (topic) but a different community |
| Reddit / convokit (`r0_val_neural` E2,E3; `r0_val_baselines` E0,E1) | subreddit | subreddit | **No**: community = topic; reported, labelled conflated |
| Ubuntu IRC (`x11_ubuntu_val`, `w5_ubuntu_big_val`) | the #ubuntu channel | none | **No**: one channel, every pair is same-community; no numbers |
| Enron, NUS SMS | none in the adapters | none | **No**: no community label; no numbers |

Each pair side's community and topic are read from its own messages (pair manifest message IDs;
for ASF the list each message came from, re-derived from the adapter's message-ID hash). Negative
pair cells:
- `same_community`: both sides come from exactly one and the same community.
- `other_community_same_topic`: community sets disjoint, both sides from exactly one and the
  same topic (ASF: dev@P vs user@P).
- `other_community_other_topic`: community sets disjoint and topic sets disjoint.
- `mixed`: anything else (counted, not used in contrasts).

## Measures (predeclared)
Per dataset × comparator × window setting (messages per side k, questioned size q):
- Score = the run's raw score oriented so higher = more similar (distances negated); it is an
  **uncalibrated similarity**, never a probability.
- ROC-AUC of all positives in the setting against each negative cell.
- FPR of each cell at the **validation 5%-FPR threshold**: the most permissive threshold with
  FPR <= 5% over all negatives of that setting in the same val run (the run's own oracle
  threshold; validation data only). The threshold is held fixed inside bootstrap replicates.
- TPR at FPR <= 5% with negatives restricted to the cell.
- Contrasts: ΔAUC = AUC(same_community) − AUC(other cell) and ΔFPR = FPR(same_community) −
  FPR(other cell), each with a joint author-grouped (vertex) bootstrap: the same author draw is
  applied to both cells in each replicate. 1,000 resamples, seed 0, 95% percentile CI.
- Counts: pairs and **distinct authors** per cell.
- A cell is `insufficient` (no value) with fewer than **20 distinct negative authors** or fewer
  than **20 negative pairs**; a contrast is `insufficient` if either cell is.

**Primary contrast:** ASF, LUAR (E2), k = 10 symmetric, `same_community` vs
`other_community_same_topic`. "Same-community negatives are harder" is claimed only if the ΔAUC CI
lies entirely below 0 (or the ΔFPR CI entirely above 0). Everything else is secondary/exploratory.

## Known limits (stated now)
- ASF dev and user lists differ in content as well as membership (development internals vs
  usage questions), so "same project" holds topic only roughly constant.
- ASF authors are split by their main project, and many write to both lists of one project;
  cells depend on where each sampled window's messages came from.
- Reddit numbers cannot tell dialect from topic.
- The 5% threshold is chosen on the same val pairs it is evaluated on (oracle), as in the runs.
- Different communities here are professional email lists and hobby subreddits, not
  tight-knit chat servers; a Discord-style community may be more homogeneous.

## Results (2026-12-01), `artifacts/analyses/community_slices-25a64da5/report.json`
Script `scripts/community_slices.py`. All three runs checked `eval_split = "val"` (VALIDATE);
pair manifests matched the runs' `pair_manifest_hash`; every ASF val message was mapped to its
list (0 unmapped). Scores are uncalibrated similarity. Counts are negative pairs / distinct
negative authors; positives are shared by both cells of a contrast. 95% author-grouped CIs.

### ASF (community = list, topic = project), LUAR E2, 287 val authors
| setting | same_community (same list) | other list, same project | other list, other project | ΔAUC same − other-list-same-project | ΔFPR at val 5% threshold |
|---|---|---|---|---|---|
| **k10 (primary)** | 101 / 115; AUC 0.950 [0.895, 0.984]; FPR 0.069 [0.000, 0.171] | 56 / 79; AUC 0.985 [0.963, 0.996]; FPR 0.018 [0.000, 0.111] | 893 / 287; AUC 0.978 [0.968, 0.986]; FPR 0.030 [0.013, 0.052] | **−0.035 [−0.091, +0.004]** | **+0.051 [−0.071, +0.158]** |
| k10, q5 | 125 / 140; AUC 0.908; FPR 0.112 [0.028, 0.239] | 74 / 98; AUC 0.947; FPR 0.054 [0.000, 0.172] | 903 / 287; AUC 0.954; FPR 0.029 | −0.039 [−0.108, +0.025] | +0.058 [−0.085, +0.192] |
| k25 | 52 / 69; AUC 0.998; FPR 0.019 [0.000, 0.103] | 40 / 52; AUC 0.999; FPR 0.000 | 851 / 287; AUC 0.997; FPR 0.029 | −0.001 [−0.003, +0.001] | +0.019 [0.000, +0.107] |
| k25, q5 | 85 / 105; AUC 0.931; FPR 0.106 [0.013, 0.230] | 62 / 80; AUC 0.981; FPR 0.000 | 877 / 287; AUC 0.960; FPR 0.034 | −0.050 [−0.104, −0.005] | +0.106 [+0.014, +0.242] |

Same list vs other project (community + topic together), ΔAUC: k10 −0.028 [−0.080, +0.006];
k10 q5 −0.046 [−0.111, +0.001]; k25 +0.001 [−0.001, +0.006]; k25 q5 −0.029 [−0.082, +0.010].
672 of 1,722 k10 negatives are `mixed` (a side drawing from both lists of a project) and are
only counted. Few same-community negatives share a thread (k10: 3 of 101).

### Reddit (community = topic = subreddit, CONFLATED), ~200 val authors
Same subreddit vs different subreddit; no "other community, same topic" cell can exist.
| comparator | setting | same subreddit: AUC, FPR at val 5% | other subreddit: AUC, FPR | ΔAUC | ΔFPR |
|---|---|---|---|---|---|
| E2 LUAR | k10 | 0.971, 0.107 (270 / 200) | 0.998, 0.003 (301 / 196) | −0.027 [−0.051, −0.012] | +0.104 [+0.044, +0.181] |
| E2 LUAR | k25 | 0.999, 0.102 | 1.000, 0.004 | −0.001 [−0.005, −0.000] | +0.099 [+0.036, +0.177] |
| E3 STAR | k10 | 0.962, 0.105 | 0.998, 0.000 | −0.036 [−0.056, −0.020] | +0.105 [+0.049, +0.179] |
| E3 STAR | k25 | 0.989, 0.106 | 1.000, 0.000 | −0.010 [−0.024, −0.002] | +0.106 [+0.047, +0.181] |
| E0 char n-gram | k10 | 0.751, 0.093 | 0.866, 0.017 | −0.116 [−0.166, −0.070] | +0.076 [+0.021, +0.142] |
| E0 char n-gram | k25 | 0.898, 0.102 | 0.974, 0.007 | −0.076 [−0.110, −0.048] | +0.095 [+0.041, +0.167] |
| E1 stylometry | k10 | 0.739, 0.052 | 0.754, 0.047 | −0.015 [−0.086, +0.051] | +0.005 [−0.053, +0.065] |
| E1 stylometry | k25 | 0.905, 0.042 | 0.893, 0.039 | +0.012 [−0.030, +0.058] | +0.002 [−0.054, +0.059] |

IRC, Enron, NUS SMS: not separable (see table above); no numbers.

### Verdict
- **Primary (ASF, LUAR, k10, same list vs other list of the same project): not shown.** The
  point estimates go the feared way (AUC −0.035, false alarms 6.9% vs 1.8% at the 5% threshold),
  but both CIs include 0. With 101 and 56 negative pairs the test can only rule out a ΔAUC worse
  than about −0.09.
- Exploratory: in one of four ASF settings (k25 with a 5-message questioned side) the CIs exclude
  0 (ΔAUC −0.050, ΔFPR +0.106). Four settings were looked at, so this is not a confirmation.
- Reddit, where community and topic are the same thing: same-subreddit negatives are clearly
  harder for the three similarity models (LUAR, STAR, char n-grams). At the threshold that gives
  5% FPR over all negatives, about **10%** of same-subreddit pairs are false alarms vs **≤ 2%**
  across subreddits. Hand-crafted stylometry (E1) shows no difference. This is the same-topic
  effect already known (W3-E/X18) and cannot be put down to dialect.
- Practical reading: a threshold set on a mixed population gives roughly **double** its nominal
  false-alarm rate inside a shared community/topic (Reddit: about 10% vs nominal 5%). Whether
  this comes from community style or topic is still open. ASF points the same way but is
  underpowered. Nothing here changes a threshold or the deployment; that is for steps 2–4 of the
  backlog item.

## Limits (after the run)
- ASF cells are small because most same-project windows mix dev and user lists; a sampler that
  draws a window from one list would give more (that is a new pair manifest, a later step).
- The ASF primary contrast compares lists that differ in content too (development vs usage).
- Reddit used the R0 val manifest (`a64970ba`, k10/k25 symmetric only), the one whose manifest
  is on disk; the W3-A Reddit manifest (`728df6a3`) is not stored, so its runs were not used.
- Oracle threshold on the evaluated val pairs; FPR CIs hold that threshold fixed.
