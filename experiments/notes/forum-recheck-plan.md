# Forum re-check plan: thread IDs from `root` (FROZEN before any score)

Status: **pre-registered, not yet run.** Written and committed before any step that produces a
score. No pair has been encoded or scored for this re-check. The only real-data step so far is
a metadata count of the candidate test pool (section 5). It reads speaker names and timestamps,
not text. Any change after this commit goes in a dated "Amendment" section at the end, written
BEFORE the affected step runs.

Research only. The deployed profile (`profile-luar-bac18e3a`), its README and model-card
references, and every product setting stay unchanged. The output is a **candidate** profile and
a verdict for the owner.

Brief: `docs/notes/convokit-thread-ids.md`, "Minimal predeclared re-check" (owner-approved
2026-12-13).

## 1. Question
The ConvoKit adapter never set a thread ID for Reddit messages. So the pair sampler could not
(a) keep a positive pair's questioned side out of the known side's threads, or (b) build
`negative_same_conversation` pairs. Once thread IDs exist and the forum route is rebuilt by the
same code:
1. Does the forum route still keep false SUPPORTS at or below 5% (upper 95% CI) in every
   condition, including same-conversation impostors?
2. What are the same-author SUPPORTS rates when positives avoid shared threads?

## 2. Adapter fix (dataset-version change)
- `ConvoKitSubredditAdapter` gets an option `thread_ids`:
  - `"conversation_id"`: the default and the legacy behaviour.
  - `"conversation_id_or_root"`: use `conversation_id`, or the utterance's `root` when that is
    missing or empty. `root` is the ID of the submission that starts the thread, which is
    ConvoKit's definition of a conversation. T08 Amendment 1 used the same substitution.
- The option is opt-in, so every recorded build stays byte-identical. Examples are pair
  manifest `728df6a3...` (W3-A, W4-A, R7) and `a64970ba...`. Repo precedent: Enron
  `quote_rules`, sampler `asymmetric_positive_fallback`.
- New dataset config `packages/eval/textstyle_eval/datasets/configs/convokit_subreddit_q_thread.yaml`.
  It is a copy of `convokit_subreddit_q.yaml` with:
  - `thread_ids: conversation_id_or_root`
  - `dataset_version: convokit-local-2026-11-23+adapter-2-thread-root`

  The old file had `dataset_version: null`. Everything else is identical: subreddits, date
  range, seed 13, audit, split fractions and pair settings.
- **Splits must not move.** Authors are assigned before pairing, and the assignment does not
  read threads. `scripts/forum_recheck_splits.py` checks this. It builds both configs in
  memory and asserts that the train, val and test author sets are identical. It also checks
  that the legacy config still produces pair manifest `728df6a3...`. It writes counts and
  hashes only, to `artifacts/analyses/forum_recheck_splits-<hash8>/report.json`. If any author
  changes split, the re-check stops and the deviation is reported.
- Test: `tests/forum_recheck/test_convokit_thread_ids.py` (synthetic files). It covers the root
  fallback, the preference for `conversation_id`, the unchanged default, and the effect on the
  sampler: same-conversation negatives exist, and positives avoid shared threads.

## 3. Manifest rebuild: what changes
- The thread-aware config gives a new pair manifest. Two sampler paths now take effect:
  - `_sample_avoiding`: side B of every positive prefers threads side A did not use.
  - `negative_same_conversation`: both sides are drawn only from threads both authors posted
    in. This needs at least k such messages per author, for k = 10 and 25.
- The sampler is seeded and consumes its RNG differently once threads exist. So every pair is
  re-drawn, not only the same-thread ones. Splits do not change.
- Same-conversation negatives now also enter the fusion fit (train), the Platt calibration and
  the slice_max thresholds (val calibration half). This is a direct effect of the fix and is
  expected to raise the thresholds.
- Shortfalls per stratum come from the runs' `eval_population.json`.

## 4. Re-run (same code path as W3-A and the deployed forum route)
1. **Train:** `experiments/configs/forum_recheck_reddit_train.yaml`. Same as
   `w3a_reddit_train.yaml`: comparators E0, E1 and E2, the same parameters and bootstrap, and
   the same category (VALIDATE). Only the dataset config is new.
2. **Val:** `experiments/configs/forum_recheck_reddit_val.yaml`, mirroring `w3a_reddit_val.yaml`
   in the same way.
3. **Reference fusion run:** `scripts/run_fusion.py <train> <val> --comp E2 --name
   forum_recheck_luar_q5_slicemax_auth`, with these settings (identical to `621179ac`):
   - `--population "convokit_subreddit val calibration-half authors (thread IDs from root)"`
   - `--min-questioned 5 --size-features --threshold-mode slice_max`
   - `--threshold-rank conformal_authors`
   - `--max-fpr 0.05 --max-fnr 0.05 --min-slice-neg 20 --min-slice-pos 20 --method platt`
4. **Candidate profile:** `scripts/build_profile.py --with-candidate email_technical
   --forum-recheck`.
   - The new flag swaps only `REGISTERS["forum"]` for the three runs above. The build still
     refits through `fit_policy`, checks the refit against the reference run, and builds the
     case-validation tables and ELUB bounds from the reference eval half.
   - `--with-candidate email_technical` matches the deployed bac18e3a, so the candidate differs
     only in the forum route. The default build was checked to reproduce bac18e3a byte for
     byte (bundle sha256 `d793f136...`) before this plan.
   - Under the flag, the R7 profile check skips the forum route, because R7 measured the old
     route. The forum route keeps R7's mismatch cells and the X18 topic-warning table, but the
     candidate's metadata labels both as `stale_inputs`: they describe the deployed route, not
     this candidate. So the candidate is not deployable as built.
   - SMS still trains on the old `w3a_reddit_train` run. It is out of scope and unchanged.
   - Bundle: `/Users/samduffy/Ryuzaki/data/models/profile-luar-<hash8>.pkl` (gitignored).
     Metadata: `artifacts/models/profile-luar-<hash8>.json`.

## 5. Test population: fresh 2016 accounts (not T08's 2017 pool)
**Decision: do not use T08's 2017 pool. Use an untouched 2016 pool.**
- T08 fitted nothing on its 2017 accounts, so reusing them would not strictly break rule 2.
  But T08 scored them with the deployed forum route and published the outcomes (false SUPPORTS
  rose with K, and so on). Choosing that pool now would be a choice made after seeing how the
  route behaves on those authors. The pool would also no longer be untouched.
- An untouched pool exists, so the cleaner option wins. ConvoKit Reddit 2016 is in the same
  six subreddits as T08 and the same local files. No recorded run, config or analysis reads
  pre-2017 Reddit data: `grep` over `experiments/`, `scripts/` and `docs/notes/` finds no 2015
  or 2016 Reddit range, and every ConvoKit config and analysis starts at 2017 or 2018.
- **Pool:** subreddits Coffee, Fishing, fountainpens, gardening, knitting and woodworking.
  Messages from 2016-01-01 (inclusive) to 2017-01-01 (exclusive), UTC. Rights decision
  `convokit_subreddit-limited-2026-11-23`.
- **Exclusions,** applied in the adapter before the audit (new opt-in option
  `exclude_authors`, tested):
  - any account with any utterance on or after 2017-01-01 in any of the eight subreddits;
  - any account with any utterance in camping or chess, in any year.

  The first rule removes the T08 2017 cohort, the 2018 seed-13 split (train, val and the
  sealed test), the X23/X25 2018 Q2/Q3 cohorts and the October 2018 accounts. The audit's
  default bot and deleted-account rule still applies.
- **Config:** `packages/eval/textstyle_eval/datasets/configs/convokit_subreddit_fresh2016.yaml`.
  - audit: 40 messages and 400 tokens, as for the deployed forum population
  - `split_fractions: {train: 0, val: 0, test: 1}`
  - the same pair settings as the q config: k = 10 and 25, one pair per author per stratum,
    questioned sizes 1, 3 and 5
  - `thread_ids: conversation_id_or_root`
  - seed 13
- **Run:** `experiments/configs/forum_recheck_fresh2016_test.yaml`. It is SEALED_TEST, with E2
  only (as in W4-A), and runs once. Nothing is tuned on it.
- **Metadata count (2026-12-13, before any scoring; speaker and timestamp only):** accounts
  with at least 40 utterances in 2016 in one subreddit that survive the exclusions. Coffee 67,
  Fishing 65, fountainpens 203, gardening 98, knitting 36, woodworking 105; 571 distinct. These
  are upper bounds before the audit. The real counts go in the run's provenance.
- **Stop rule:** if fewer than 100 authors are eligible after the audit, stop before scoring
  and report.
- **Labels:**
  - "possible pretraining overlap": LUAR-MUD was trained on Pushshift Reddit.
  - The pool is two years older than the calibration population (2018 Q1), and each author's
    messages span up to a year, not a quarter. Time shift is part of what is measured.
  - Accounts stand in for people.
- The sealed W4-A test (`w4a_sealed_forum-441f695e-728df6a3`) is never reopened.

## 6. Metrics (`scripts/forum_recheck_apply.py`)
- Each population is scored at the candidate's forum thresholds. The decision rule is the
  deployed one: SUPPORTS if log10 LR ≥ support, INCONSISTENT if ≤ inconsistent, otherwise
  INCONCLUSIVE. Gates are off, as in the case-validation tables and W4-A.
- Pairs are gated as in `scripts/w4a_sealed_apply.py` (`choose_route`, size range, at least
  the minimum number of questioned messages). The log10 LR comes from the profile's own
  `fitted.log10_lr`.
- **Conditions:** known × questioned = 10×5, 10×10, 25×5 and 25×25.
- **Per condition:**
  - same-author SUPPORTS (all positives, plus each positive stratum);
  - false SUPPORTS over all different-author pairs pooled, and for each negative stratum:
    random, same_topic, length_matched and **same_conversation**;
  - INCONCLUSIVE and INCONSISTENT rates in the same structure.
- **Denominators:** pairs and **distinct authors**.
- **CIs:** `case_validation._rate`, the deployed tables' own estimator. It is a two-way
  author-grouped vertex bootstrap (1000 resamples, seed 0, 95% percentile). At 0/n or n/n it
  uses the exact Clopper-Pearson bound with the author count as n.
- **Secondary (fresh test):** the CLAUDE.md primary metric, TPR at FPR ≤ 5% of the calibrated
  LR against same-topic negatives, with an author-grouped bootstrap CI. Also reported, as
  exploratory: the same metric against same-conversation negatives, and ROC-AUC.
- **Populations:**
  - A. **Fresh 2016 test** with the candidate. This is the **verdict population**.
  - B. **Fresh 2016 test with the deployed bac18e3a forum route.** This is the like-for-like
    comparison. It is descriptive: nothing is fitted, and the deployed profile is not changed.
  - C. **Candidate reference eval half** (validation). This restates the same-author rates
    from the rebuilt pairs. The same rule is reported here, descriptively.
  - D. **Deployed reference eval half** (`621179ac`), split by stratum, for comparison. It has
    no same-conversation negatives.
- Output: `artifacts/analyses/forum_recheck-<population>-<hash8>/report.json` plus
  `checksums.sha256`. It holds counts, rates, CIs, hashes, and the profile and run IDs. Author
  IDs are the run's salted hashes. No text.

## 7. Decision rule (fixed now)
**Keep the forum route** (re-stated from the candidate) only if, on population A, **every**
one of the 8 cells below has a false-SUPPORTS upper 95% CI ≤ 0.05:
- for each of 10×5, 10×10, 25×5 and 25×25:
  - (i) all different-author pairs pooled;
  - (ii) `negative_same_conversation` pairs.

A cell with fewer than 30 distinct authors (the R7/T08 minimum) cannot show the bound, so it
**fails**. **Otherwise, recommend marking the forum route "not validated"** until a rebuilt
profile passes.

Notes fixed in advance:
- Population A is the verdict population because it is confirmatory and the largest, with
  about 4× the authors of the validation eval half. The validation eval half has about 100
  authors per condition, so one false SUPPORTS already puts the upper bound near 5%. Its
  result (C) is reported with the same rule. If C fails where A passes, the report flags this
  for the owner.
- The deployed route's own figures do not meet this rule. This is read from existing artifacts
  and is not a new score:
  - its validation tables give false-SUPPORTS upper CIs of 9.2 to 13.7% per condition
    (`artifacts/models/profile-luar-bac18e3a.json`);
  - its W4-A sealed 10×5 upper CI is 7.8% (26/600;
    `artifacts/analyses/w4a_apply-forum-test-a52797f6/report.json`).

  So a "not validated" verdict is plausible whatever the thread fix does. The rule is applied
  as given anyway.
- The verdict is about the candidate. Population B shows whether the deployed route would do
  better or worse on the same authors. It does not change the verdict.
- Same-author SUPPORTS is reported, not gated. The owner decides whether a lower rate
  changes how the route is described.

## 8. Order of work
1. Commit this plan.
2. Adapter options plus tests. Thread-aware dataset config. Split check (no scores). Commit.
3. Train and val runs. Reference fusion run. Candidate build. Apply C and D.
4. Fresh test config and audit counts. Check the stop rule. Run the test once. Apply A and B.
5. `experiments/notes/forum-recheck.md`: results, verdict and comparison. Every number must
   trace to an artifact. Plus `docs/notes/forum-recheck.md`.

## 9. Known limits
- Topic is the subreddit, as before. Thread IDs come from `root`, so a "conversation" is a
  whole submission thread, not a reply chain.
- Same-conversation negatives need k messages per author inside shared threads. At k = 25 they
  may be few. The rule then fails those cells rather than passing them.
- The candidate keeps the deployed route's R7 and X18 inputs. They are labelled stale, so it
  is not deployable as built.
- One seed, one split (seed 13), as for the deployed route.

## Amendment 1 (2026-12-13, before any fresh-test pair was encoded or scored): observation only
The fresh-pool build ran with no scoring (`artifacts/analyses/forum_recheck_fresh_pool-e6525a57`).
- It found **509 eligible authors** and 49,475 messages, so the stop rule (at least 100) passes.
- It produced **30 `negative_same_conversation` pairs** at k = 25 (shortfall 479) and 133 at
  k = 10.

With 30 pairs, the same-conversation cells at 25×5 and 25×25 have at most 60 distinct authors.
The deployed estimator uses Clopper-Pearson with authors as n. Even at 0 false SUPPORTS, the
upper bound with n authors is 1 − 0.025^(1/n). That is about 6% at n = 60, which is above 5%.
So those two cells **cannot pass**, whatever the scores turn out to be. Under section 7, the
verdict is therefore already fixed at "not validated". This follows from the sample size, not
from any result.

**No change is made.** The rule, the pool and the configs stay as frozen. The other six cells
are still run and reported, because they show whether the route would fail for a reason
other than sample size. The results note keeps two cases apart: cells that fail on their
measured rate, and cells that fail only because they are too small to show the bound.
