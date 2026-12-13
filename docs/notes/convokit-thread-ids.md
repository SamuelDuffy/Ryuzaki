# ConvoKit thread IDs: what the missing `root` did to the forum numbers

Date: 2026-12-13. Read-only investigation; nothing was refitted, rethresholded or re-run.

## Summary

- The ConvoKit adapter never set a thread ID for any Reddit message. The pair sampler
  uses the thread ID in two places, so the forum pairs were built without either control.
- **Different-author error rates (false SUPPORTS)** are not made optimistic by this. Few
  negatives happened to share a thread (1.4 to 2.5%), and dropping them barely moves the
  pooled rate on the sealed test: 60/2400 = 2.50% vs 56/2305 = 2.43%.
- **Same-author rates are optimistic.** About 55% of forum positives had both sides drawing
  on at least one common thread. On the sealed test, at the frozen thresholds, same-author
  SUPPORTS was 448/512 (87.5%) for same-thread positives and 151/192 (78.6%) for the rest.
  Pooled, that is 599/704 (85.1%).
- **One stratum was never measured.** The hardest negative stratum,
  `negative_same_conversation`, came out empty in every split.
- **Verdict: (b).** Forum error rates may be optimistic, but only on the same-author side.
  The bound is about 6.5 points of sealed-test same-author SUPPORTS (85.1% vs 78.6% on
  different-thread positives). The forum LRs may also be overstated for cases where the
  known and questioned texts come from different threads. A minimal predeclared re-check is
  proposed below but was not run.

## 1. Where the thread ID is lost, and who used it

`packages/eval/textstyle_eval/datasets/convokit_subreddit.py`,
`ConvoKitSubredditAdapter._read_raw`, lines 110-114:
`conv = rec.get("conversation_id")` -> `conversation_id=str(conv) if conv else None`.
The local files under `data/raw/convokit/subreddit-*/utterances.jsonl` have the keys
`id, meta, reply_to, root, text, timestamp, user` in all 8 subreddits. None of them has
`conversation_id`. When the q config is rebuilt in memory, 0 of 136,175 cleaned messages
have a `conversation_id`, while all 136,175 map to a `root` (command in the appendix).

Every pipeline that builds the Reddit population through this adapter is affected. All of
them use `packages/eval/textstyle_eval/datasets/configs/convokit_subreddit_q.yaml` (pair
manifest `728df6a3...`) or `convokit_subreddit.yaml` (`a64970ba...`):
- W3-A forum train/val: `w3a_reddit_train-833970de-728df6a3`, `w3a_reddit_val-6999bac0-728df6a3`
  (plus the `_e1d` variants).
- The fusion/reference run behind the forum route and its case_validation tables:
  `w3a_reddit_luar_q5_slicemax_auth-621179ac`. Its calibration population is "convokit_subreddit
  val calibration-half authors". This is the source of the forum route in
  profile-luar-1668bbdc / bac18e3a (`scripts/build_profile.py` REGISTERS["forum"]).
- The SMS route's fit side. `REGISTERS["sms"]` trains on `w3a_reddit_train-833970de-728df6a3`.
  Its calibration and validation are on NUS SMS, which this note does not cover.
- R7 forum cells: `scripts/r7_mismatch_matrix.py` and `scripts/r7_cross_platform.py`
  rebuild `convokit_subreddit_q.yaml` and use `6999bac0` and `621179ac`.
- The W4-A sealed forum test: `w4a_sealed_forum-441f695e-728df6a3`, applied in
  `artifacts/analyses/w4a_apply-forum-test-a52797f6/report.json`.
- Other Reddit experiments that use the same configs: R0 (`r0_val_*`), X5, X12, X24,
  `x_reddit_to_enron_*`, and the scripts that rebuild the Reddit dataset (`community_slices`,
  `x17`, `x18`, `x20`, `register_gate`, `i5_detector`, `r5`, `r8`, `x10b`). They were not
  checked one by one.
- T08 is not affected. Its driver substitutes `root` (experiments/notes/T08-plan.md, Amendment 1).

## 2. Did any step depend on the thread ID?

- **Splits: no.** Authors are assigned before pairing (`datasets/base.py` `build_corpora`
  -> `assign_authors`). Splits do not use threads, so rule 1 (author-disjoint) holds.
- **Topic matching: no.** It uses the subreddit as the topic (`Message.topic`), not the thread.
- **Audit and duplicate checks: no.** Neither reads `conversation_id`.
- **Pair sampler: yes, in two places** (`packages/eval/textstyle_eval/pairs/sampler.py`):
  1. `_sample_avoiding` (lines 265-276) is used by every positive stratum. It makes side B
     prefer messages from threads side A did not use. With no thread IDs, the preference
     does nothing, so positives freely drew both sides from the same threads.
  2. `negative_same_conversation` (lines 377-395) needs shared thread IDs. It produced no
     pairs. The manifest's shortfalls show 936/936 missing in train, 200/200 in val and
     200/200 in test, at both k = 10 and k = 25.
- **Negatives: no thread control.** No negative stratum excludes same-thread pairs, so the
  only effect there is that same-thread negatives could occur by chance.

## 3. Size of the effect (counts only)

Method: the q config was rebuilt in memory through the same adapter. Its pair-manifest hash
is `728df6a35a5e...`, which matches the runs, and every run `pair_id` was found in it.
`root` was read for each message ID. A pair is "same-thread" when at least one `root`
appears on both sides. Counts include the q-subsampled questioned sides.

Pairs (and distinct authors) by split:

| split | negatives same-thread | positives same-thread |
|---|---|---|
| train | 372 / 22,460 (1.7%); 348 of 936 authors involved | 3,583 / 6,604 (54.3%); 889 of 936 authors |
| val | 68 / 4,796 (1.4%); 69 of 200 authors | 759 / 1,396 (54.4%); 184 of 200 authors |
| test | 121 / 4,800 (2.5%); 91 of 200 authors | 774 / 1,408 (55.0%); 189 of 200 authors |

The val calibration half covers the val pairs not in `621179ac`'s eval-half predictions.
These pairs fitted the Platt LR and thresholds. Counts with questioned size >= 5:
- negatives: 39 of 1,792 same-thread;
- positives: 264 of 352 same-thread (94 of 100 authors).

Decisions use the forum thresholds of the deployed profile (`data/models/profile-luar-bac18e3a.pkl`):
support log10 LR 0.5899, inconsistent -0.6609, minimum 5 questioned messages. These are the
same values recorded in the W4-A report.

| population | group | pairs | authors | mean log10 LR | SUPPORTS |
|---|---|---|---|---|---|
| reference eval half (621179ac, q >= 5) | neg, different-thread | 590 | 100 | -1.91 | 24 (4.1%) |
| | neg, same-thread | 16 | 23 | -1.06 | 0 |
| | pos, different-thread | 116 | 60 | 1.02 | 85 (73.3%) |
| | pos, same-thread | 230 | 90 | 1.47 | 212 (92.2%) |
| W4-A sealed test (3,104 gated pairs, matching the report) | neg, different-thread | 2,305 | 200 | -1.89 | 56 (2.4%) |
| | neg, same-thread | 95 | 91 | -1.03 | 4 (4.2%) |
| | pos, different-thread | 192 | 93 | 1.16 | 151 (78.6%) |
| | pos, same-thread | 512 | 189 | 1.46 | 448 (87.5%) |

W4-A per condition (false SUPPORTS among the same-thread negatives): 10x5: 0 of 10;
10x10: 0 of 16; 25x5: 0 of 19; 25x25: 4 of 50. The overall false-SUPPORTS counts per
condition (26, 13, 11, 10 of 600) match the W4-A report.

W3-A val, E2 raw cosine (uncalibrated similarity, all sizes). Mean:
- negatives: 0.593 for different-thread (4,728 pairs), 0.723 for same-thread (68);
- positives: 0.685 for different-thread (637), 0.787 for same-thread (759).

What this shows, descriptively: sharing a thread raises the score for both labels. The
same-thread positives make up more than half of all positives, so same-author SUPPORTS
rates and the positive side of the Platt fit come mostly from the easier case. The
same-thread negatives are too few to change the pooled false-SUPPORTS rates. The higher rate
among test same-thread negatives (4/95 vs 56/2,305) is a hint, from too few pairs to
interpret, that true same-conversation impostors, which were never sampled, would be harder.

## 4. Conclusion

**(b) Possible optimism in forum error rates, limited to the same-author side.**
- Same-author SUPPORTS at the deployed thresholds: the sealed-test bound is 85.1% pooled vs
  78.6% for different-thread positives, about 6.5 points. On the reference eval half the gap
  is larger: 297/346 = 85.8% vs 73.3%.
- The predeclared primary metric (W4-A TPR at FPR <= 5% vs same-topic negatives = 0.857) uses
  the same positives. It is probably optimistic by a similar margin. This was not recomputed,
  so no new operating point is claimed.
- False-SUPPORTS rates are not inflated by this bug: removing same-thread negatives changes
  the pooled sealed-test rate from 2.50% to 2.43%. They remain untested against
  same-conversation impostors.
- The forum LR calibration (Platt on a calibration half whose q >= 5 positives were 75%
  same-thread) may overstate LRs for cases where the known and questioned texts come from
  different threads.

Minimal predeclared re-check (proposed, not run; it needs the owner's approval because it
changes an adapter and rebuilds manifests):
1. Fix the adapter to use `conversation_id`, or `root` when that is absent. Record it as a
   dataset-version change. Splits do not move, because they do not use threads.
2. Rebuild the q manifest, so positives avoid shared threads and same-conversation negatives
   exist. Then, as two separate stages:
   - Re-run W3-A forum train/val -> fusion/reference -> a profile candidate.
   - Report the new val same-author SUPPORTS and same-conversation false SUPPORTS per
     condition.
3. Do not reopen the sealed W4-A test for tuning. Any new forum test needs fresh authors,
   which T08's 2017 population could provide.
4. Decision rule, fixed in advance: keep the current forum route if, on validation,
   false SUPPORTS in each condition stays <= 5% (upper CI), including same-conversation
   negatives, and the deployed labels' same-author rates are restated from the rebuilt pairs.
   Otherwise, mark the forum route not validated until the rebuilt profile passes.

## Appendix: reproduction

Read-only script (it writes nothing and prints only counts). Run it with
`uv run python thread_check.py` from the repo root. Its logic:
- `make_adapter` + `build_corpora` on `convokit_subreddit_q.yaml`, seed 13; check the
  pair-manifest hash;
- map each message ID to `root` from the raw `utterances.jsonl`;
- flag each pair whose two sides share a `root`;
- join the flags to the `predictions.parquet` of `6999bac0`, `621179ac` and `441f695e`;
- for W4-A, gate pairs and compute the log10 LR exactly as `scripts/w4a_sealed_apply.py`
  does, with the profile's `fitted.log10_lr` and `choose_route`;
- count SUPPORTS as LR >= the support threshold and INCONSISTENT as LR <= the inconsistent
  threshold (`case_validation._outcomes`).

Limits:
- Rerunning the script gives the same counts only if `data/raw/convokit` is unchanged.
- "Same-thread" means at least one shared submission root. It does not measure how much
  of each side comes from shared threads.
