# T08 plan: multiple-candidate screening on fresh held-out authors (FROZEN before scoring)

Status: **frozen design, not yet run.** Written before any real author was scored. No real
data has been encoded or scored for T08. The only real-data step so far is a metadata count of
the candidate pool (section 3), which reads speaker names and timestamps, not text.
Any change after the owner approves this plan goes in a dated "Amendment" section at the end,
written BEFORE the change is run. Results stay in research. They do not turn on product
screening and they set no threshold.

Config: `experiments/configs/t08_screening_forum.yaml`. Code:
`packages/eval/textstyle_eval/t08_screening.py`. Tests (synthetic only): `tests/t08/`.

## 1. Question
Cross-compare lets an examiner run one questioned collection against many candidate accounts.
Every comparison uses the pairwise decision rule, which was validated one pair at a time. When
the same questioned writing meets K candidates from the same topic:
1. How often does at least one wrong candidate get SUPPORTS? Measured both when the true writer
   is among the candidates and when the true writer is absent.
2. When the true writer is present, how often does that writer rank first?
3. How do 1 and 2 change with K = 5, 10, 25, 50 and 100?

## 2. Hypotheses (stated before any result)
- H1: the chance of at least one false SUPPORTS rises with K. If the per-comparison false
  SUPPORTS rate is p and comparisons were independent, it would be 1 - (1 - p)^K. Impostors
  share the questioned side, so comparisons are not independent. The run reports the observed
  rate next to this reference, without assuming either direction.
- H2: top-1 retrieval falls as K rises.
- H3: the false-SUPPORTS rate is about the same with the truth present and absent. Decisions are
  made per pair, so the presence of the true writer does not suppress impostors' decisions.
- No hypothesis is a pass/fail gate. Section 9 gives a descriptive reading only.

## 3. Data source: fresh held-out authors
Requirement: the authors must not appear in any training, calibration, validation or sealed-test
set, and must not appear in any earlier scored cohort. Inventory of the local corpora (checked
2026-12-12 from `docs/notes/R*.md`, `experiments/configs/`, `artifacts/runs/`,
`docs/notes/X25*.txt`, `docs/notes/X26*`, and the data folder):

| corpus | status | usable for T08? |
|---|---|---|
| ConvoKit Reddit, 2018 Q1 (seed-13 split) | train/val fit the forum route; test sealed (`w4a_sealed_forum`) | no |
| ConvoKit Reddit, 2018 Q2 and Q3 | X25c calibration (Q2) and confirmation (Q3) cohorts | no |
| ConvoKit Reddit, 2018 Oct (Q4 partial) | the data ends 2018-10-31: one month, and these accounts overlap the cohorts above | no |
| ConvoKit camping and chess, all years | used by `experiments/fresh_authorship` (transfer-reddit calibration and test) | no |
| **ConvoKit Reddit 2017, six other subreddits, accounts with no 2018 activity** | **not used by any recorded run or config** | **yes (primary)** |
| Ubuntu IRC | seed-13 split used; W5 fresh pool sealed-tested; `experiments/fresh_authorship` is drawing its own IRC held-out nicks now; one channel, so no topic match | no |
| ASF mailing lists | seed-13 split used (W6 sealed); X25/X26 used the "fresh" ASF cohort (288 alias units) | no |
| Enron, NUS SMS | 62/61 and 47/47 authors; val used, test sealed (W4-A) | no |
| Million Authors Corpus (wiki) | X7 used the same 23 shards; no deployed wiki route, so no frozen threshold applies | no |
| Blog Authorship Corpus | never derived, but no deployed blog route (thresholds would be out of domain), and STAR was trained on it | no |
| RJ adversarial | disguise essays, not natural short messages | no |

**Chosen pool:** ConvoKit subreddits Coffee, Fishing, fountainpens, gardening, knitting and
woodworking. Messages from 2017-01-01 (inclusive) to 2018-01-01 (exclusive), UTC.
Rights: `convokit_subreddit-limited-2026-11-23`. These six are the deployed forum route's own
genre and source, which is what makes the frozen forum thresholds applicable.

**Exclusions** (applied before the cohort is chosen; `convokit_prior_use`):
- Any account with any utterance on or after 2018-01-01 in any of the eight subreddits. This
  removes the seed-13 split, the X25 Q2 and Q3 cohorts and the October 2018 accounts.
- Any account with any utterance in camping or chess, in any year.
- Every author in `data/derived/convokit_subreddit/seed-13/split_manifest.json`, as a second
  check.
- `[deleted]`, `AutoModerator`, and accounts ending in `bot`, `Bot`, `_bot` or `-bot`.

**Pool size before the audit** (metadata count, `python -m textstyle_eval.t08_screening
pool-counts experiments/configs/t08_screening_forum.yaml`, run 2026-12-12). This counts accounts
with at least 40 utterances in 2017 that survive the exclusions, per subreddit. An account can
be counted in more than one subreddit. These are upper bounds, not results: Coffee 96,
Fishing 84, fountainpens 237, gardening 168, knitting 82, woodworking 181. On these bounds only
fountainpens, gardening and woodworking can field K = 100 (101 authors in one topic). The
adapter audit and the thread rule will lower all of them. The real counts go into the run's
provenance.

**Labels carried on every result:**
- "possible pretraining overlap": LUAR-MUD was trained on Pushshift Reddit. The dataset card
  (`docs/dataset_cards/convokit_subreddit.md`) dates that data 2015 to 2019, a dating
  `docs/references/luar.md` marks as unverified. The same label applies to all forum validation.
- Accounts stand in for people. One person may run several accounts.

## 4. Cohort (per cell; `select_cohort`)
1. Read the six subreddits through `textstyle_eval.datasets.convokit_subreddit` with the date
   range above. Apply the forum audit rule (`min_messages: 40`, `min_tokens: 400`), the same rule
   used for the deployed forum population, plus the adapter's own cleaning and duplicate audit.
   Then drop excluded accounts.
2. Each account's topic is the subreddit where it has the most audited messages. Ties go to the
   alphabetically first subreddit. Only that subreddit's messages are used.
3. Messages are ordered by (timestamp, message_id). The known window is the earliest k messages.
   The questioned window is the latest q messages among the later messages whose thread
   (`conversation_id`) does not appear in the known window. An account must have at least
   max(40, k + q) messages and enough thread-disjoint later messages. Otherwise it is counted as
   ineligible, and the reason is recorded.

**Cells** (known k × questioned q). Both are validated forum conditions in the profile's
case-validation tables:
- **Primary: 25 × 5** (`k25_q5`).
- Secondary: 25 × 25 (`k25_q25`). This is exploratory and only covers accounts with at least
  50 messages.

## 5. Design (`build_design`)
- **Query:** one per eligible account per cell. The query is that account's questioned window.
- **Gallery:** every eligible account's known window. The same window is used wherever that
  account appears.
- **Topic-matched impostors:** for query author Q in topic T, the impostor pool is every other
  eligible account in T whose known window shares no thread with Q's questioned window.
  Impostors are ordered by `sha256("t08|<design_seed>|Q|C")`, with design_seed = 8.
- **Truth absent, K:** the first K impostors.
- **Truth present, K:** Q's own known window plus the first K - 1 impostors.
- **Nested:** the sets for smaller K are prefixes of those for larger K, and absent(K) is
  present(K) with the truth swapped for impostor number K. Each query enters a given K only if
  it has at least K impostors. Present and absent therefore always hold the same queries.
- **K values:** 5, 10, 25, 50, 100. **Conditions:** present, absent.
- There is no other sampling. Every eligible account is a query once per stratum.

## 6. Scoring (frozen; nothing is fitted)
- **Path:** the deployed forum path of `profile-luar-1668bbdc`. LUAR-MUD at revision
  `f1db50251805ed69b43cf4f72ea2f0e231f36a1c` gives the E2 cosine (comparator parameters from the
  profile). The forum route's size-conditioned fusion and Platt log10 LR are then applied
  through the profile pickle's own objects, as in R7 (`fitted.log10_lr`).
- **Bundle:** `data/models/profile-luar-1668bbdc.pkl`. Its sha256
  `34abd6443bcc12bce60b07b566e639b5b31003dae63f8afd868949a488c1ce0a` equals `bundle_sha256` in
  the metadata and is checked before scoring.
- **Frozen thresholds:** read at run time from `artifacts/models/profile-luar-1668bbdc.json`
  (sha256 `7b5a02c1cc8b4ab7fea94e50175d91a923fdfb59bdfc44876b64d14e029bd64f`), route `forum`:
  - `support_log10_lr` = 0.5899083826717423
  - `inconsistent_log10_lr` = -0.6609450174486697
  - `min_questioned_messages` = 5
  - calibration population "convokit_subreddit val calibration-half authors"

  `load_frozen_thresholds` refuses to run if any value differs from the config. Later profile
  JSONs (`3f026c40`, `8fe6e5d4`, `d88978b3`) carry the same forum values. 1668bbdc is named
  because it is the deployed profile (MODEL_CARD, README, compose).
- **Decision rule:** SUPPORTS if log10 LR ≥ support; INCONSISTENT if log10 LR ≤ inconsistent;
  otherwise INCONCLUSIVE. A missing score is INCONCLUSIVE. This equals `DecisionPolicy.decide`
  with the gates off (tested).
- **Gates:** the register gate and the AI gate are off, the same as the deployed case-validation
  tables and R7. All candidates are the same genre.
- **Score semantics:** calibrated log10 LR. Its calibration population is the one named above,
  not this pool. Raw cosine is "uncalibrated similarity" and is never reported as a probability.

## 7. Outcomes, tie rules and denominators
Per query (`query_outcomes`):
- `any_false_supports`: at least one impostor got SUPPORTS. Measured in both conditions.
- `n_false_supports`: the number of impostors with SUPPORTS.
- `top1` (present only): the truth's log10 LR is STRICTLY greater than every impostor's.
  - A tie at the top counts as not retrieved, and ties are counted (`top1_ties`).
  - A candidate without a score ranks below every scored candidate. If the truth has no score,
    it is not retrieved.
  - Ranking uses the calibrated log10 LR. Within one query every candidate has the same sizes,
    so this ranking equals the ranking by fused score.
- `truth_supports` (present only), and `truth_supports_and_no_false_supports`.
- `all_impostors_inconsistent`: every impostor was excluded.

**Primary outputs** (cell 25 × 5, each K), each with a 95% CI and denominators given as distinct
query authors:
1. P(any false SUPPORTS | truth absent)
2. P(any false SUPPORTS | truth present)
3. P(top-1 retrieval | truth present)

**Secondary outputs:**
- truth SUPPORTS rate, and truth SUPPORTS with no false SUPPORTS
- mean false SUPPORTS per query
- all impostors INCONSISTENT
- the pair-level false SUPPORTS and false INCONSISTENT rates over the distinct comparisons
- the independence reference 1 - (1 - p)^n_impostors
- the common-query sensitivity
- per-topic rows
- the 25 × 25 cell

Every stratum reports: number of queries, distinct query authors, distinct impostor authors,
distinct authors overall, and number of topics.

## 8. Uncertainty and strata with too few authors
- **Per-query rates:** query-author cluster bootstrap, B = 1000, seed 0, percentile 95%. Each
  query author has exactly one query per stratum, so the query author is the cluster. At 0/n and
  n/n the interval is the exact Clopper-Pearson bound with authors as n, the same convention as
  `case_validation._rate`. Mean counts use the same bootstrap.
- **Pair-level rates:** two-way author-grouped vertex bootstrap (`author_grouped_bootstrap` via
  `case_validation._rate`). Both query and candidate authors are resampled.
- **Known limitation, stated in advance:** impostors are shared across queries. The per-query
  bootstrap resamples query authors only, so its CIs can be too narrow. The pair-level two-way
  bootstrap shows how much the candidate side adds. No product decision rests on these CIs.
- **Too few authors:** a stratum (cell × condition × K, and each per-topic row) needs **at least
  30 distinct query authors**, the R7 rule. Below that, its rates are null with status
  "insufficient authors", and only raw counts are kept. A query that cannot field K impostors
  does not enter K, and the count of such queries is recorded per K. Pooled rows mix whichever
  topics can field K.
- **Common-query sensitivity:** the same strata restricted to the queries that can field the
  largest K. This keeps topic composition from confounding the trend over K.
- The 1% exploratory rule from CLAUDE.md does not apply (there is no FPR operating point here).

## 9. Reading the results (descriptive only)
- For each K, the run says whether the upper 95% CI of P(any false SUPPORTS) is at or below 0.10
  (R7's ceiling). This is a reading aid only. It does not activate screening, does not change
  Cross-compare, and does not create a threshold.
- If false SUPPORTS rise with K, the recommended product wording is "exploratory list; per-pair
  error rates do not apply to the list". Any change to the product is a separate, owner-approved
  task.

## 10. Research-only guarantees
- Output goes to `artifacts/analyses/t08_screening_forum-<hash8>/`: `config.json`,
  `provenance.json`, `design.parquet`, `pair_scores.parquet`, `per_query.parquet`,
  `report.json` and `checksums.sha256`. Author IDs are hashed and no text is stored.
- `report.json` and `provenance.json` carry `research_only: true`,
  `activates_product_screening: false` and `writes_threshold: false`. `verify_run` checks these
  flags.
- Nothing is written to `artifacts/models/`, `data/models/` or app code.
- `verify_run` re-derives every decision from the recorded frozen thresholds, checks the profile
  JSON hash, and recomputes `per_query.parquet` and `report.json`.

## 11. Execution (stage 2, only after owner approval)
1. Owner approves this plan, or amends it in writing first.
2. `pool-counts`, then the adapter audit and `select_cohort` for each cell. Counts go into
   provenance.
3. Encode every known and questioned window once with the pinned LUAR. Apply the profile's
   forum fusion and log10 LR, after checking the bundle hash.
4. Call `run(...)` once with the config. Then run `python -m textstyle_eval.t08_screening verify
   <run_dir>`.
5. Write `experiments/notes/T08.md` with results, each number traced to `report.json`.
6. A rerun is allowed only after a crash, with an identical config. The run hash must be
   unchanged.

## 12. Known limits
- Topic is the subreddit, which is coarse. Two people in the same hobby forum can still write
  about different things.
- The 2017 accounts are older and possibly in LUAR's pretraining data. The forum route was
  calibrated on 2018 Q1 accounts, so a year-scale time shift is part of what is measured.
- Only the forum genre is covered. No fresh pool exists locally for IRC, email, SMS or technical
  email (section 3).
- The gates are off. Cross-compare in the product may abstain on some pairs that are scored here.

## Amendment 1 (2026-12-13, written before any T08 pair was encoded or scored)
**Deviation: where the thread ID comes from.** In stage 2, the first attempt stopped at the
driver's own guard before any encoding. The local ConvoKit files use the older field names:
the speaker is `user` (the adapter already falls back to it) and the thread is `root`. There is
no `conversation_id` field. The adapter reads only `conversation_id`, so every 2017 message had
none (650,876 audited messages). Section 4's thread rule ("whose thread (`conversation_id`)
does not appear in the known window") and section 5's thread-disjoint impostor rule therefore
cannot run as written. Without a thread ID, every message would count as one shared thread and
no account would be eligible.

**Change:** the stage-2 driver (`scripts/t08_score.py`) reads `id` and `root` from the same
`utterances.jsonl` files (metadata only) and uses `root` as the message's `conversation_id`
whenever the adapter left it empty. `root` is the ID of the submission that starts the thread,
which is ConvoKit's definition of a conversation. Nothing else changes: same cohort rule, design,
seed, thresholds, cells, K values, gates, bootstrap and minimum author count. The shared adapter
is not edited, because other recorded builds depend on it. The count of messages that took their
thread from `root` goes into provenance.

**Side note, not acted on:** the deployed forum population (2018 Q1, same files) was built with
the same adapter, so its messages also carry no thread ID. Same-thread structure was therefore
never used there. This does not affect the frozen thresholds and is reported only.
