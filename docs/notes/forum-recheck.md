# Forum re-check: thread IDs from `root` (task note)

Date: 2026-12-13. Research only, owner-approved. Brief: `docs/notes/convokit-thread-ids.md`.
- Plan, frozen before scoring: `experiments/notes/forum-recheck-plan.md`, with Amendment 1.
- Results and verdict: `experiments/notes/forum-recheck.md`.

## What was built
- **Adapter** (`packages/eval/textstyle_eval/datasets/convokit_subreddit.py`). Two opt-in
  options; the defaults are unchanged, so every recorded build stays byte-identical:
  - `thread_ids: conversation_id_or_root` uses `conversation_id`, and falls back to the
    utterance's `root` when that is missing.
  - `exclude_authors` drops accounts active from a given date in the scanned subreddits, or
    active at any time in the listed subreddits. Only speaker names and timestamps are read.

  `datasets/build.py` passes both options from YAML.
- **Configs:**
  - `convokit_subreddit_q_thread.yaml`: dataset_version `...+adapter-2-thread-root`.
  - `convokit_subreddit_fresh2016.yaml`: the fresh test pool.
  - `experiments/configs/forum_recheck_{reddit_train,reddit_val,fresh2016_test}.yaml`: these
    mirror the W3-A and W4-A configs.
- **`scripts/forum_recheck_splits.py`** (no scores):
  - `splits` checks that every split keeps the same authors, and that the legacy config still
    gives pair manifest `728df6a3`.
  - `fresh` reports the pool counts and applies the stop rule.
- **`scripts/build_profile.py --forum-recheck`:** swaps only the forum route for the re-check
  runs (`FORUM_RECHECK`). It marks the route `candidate: forum_recheck` with
  `stale_inputs: [mismatch, topic_warning]`, and skips the R7 threshold check for that route
  only. The default build is unchanged and still reproduces bac18e3a byte for byte (checked).
- **`scripts/forum_recheck_apply.py`:** applies a frozen profile to a fresh SEALED_TEST run,
  with the same gating as W4-A, or to a reference run's eval half. Per condition it reports:
  - same-author SUPPORTS, and false SUPPORTS per negative stratum;
  - distinct-author denominators;
  - the case-validation bootstrap CIs;
  - the predeclared rule.
- **Tests:** `tests/forum_recheck/test_convokit_thread_ids.py` (synthetic). It covers:
  - the root fallback and the unchanged default;
  - splits unchanged between modes;
  - same-conversation negatives appearing, and positives avoiding threads;
  - the exclusions and the config plumbing.

## Decisions
- The fix is opt-in rather than a changed default. Recorded manifests (`728df6a3`,
  `a64970ba`) and the scripts that rebuild them (W4-A, R7, T08) stay reproducible. Repo
  precedent: Enron `quote_rules`.
- The fresh test pool is 2016 accounts, not T08's 2017 pool. T08 already scored and published
  outcomes on those accounts. The 2016 accounts were untouched (plan section 5).
- The candidate profile keeps `email_technical` (as bac18e3a does), so it differs from the
  deployed profile only in the forum route.

## Known limits
See plan section 9 and the results note. Same-conversation negatives are scarce at k = 25
(Amendment 1). The candidate carries stale R7 and X18 inputs, so it is not deployable as built.
