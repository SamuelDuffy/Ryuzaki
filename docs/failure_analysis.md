# Failure analysis (W3-E): why the deployed method gets cases wrong

Data: the **validation** evaluation half of each genre's reference run, with the deployed
profile `profile-luar-4ca64b1d` (author-counted thresholds) and ≥ 5 questioned messages. The
sealed test was not mined. Script `scripts/w3e_failures.py`; artifacts
`artifacts/analyses/w3e_failures-forum-238bb3a1/` and `w3e_failures-irc-c241c0b8/`. Only
counts and medians, no text.

## 1. Forum: false SUPPORTS (different people labelled "supports common authorship")
24 of 606 different-author pairs (23 authors).

| Driver | Errors | Correct negatives |
|---|---|---|
| False-SUPPORTS rate by negative type | same subreddit **14/188 (7.4%)**; length-matched 7/220 (3.2%); random 3/198 (1.5%) | |
| Topic overlap (content-word Jaccard), median | **0.112** | 0.079 |
| Questioned side, median tokens per message | **44** | 27 |
| Readable habits "unusually different", median | **0** | 1 |

- **Topic is the leading cause.** People writing about the same hobby are matched about 5×
  as often as random pairs. Of everything measured, topic overlap correlates most with the LR
  of different-author pairs (Spearman 0.13), after questioned-side length (0.20).
- **The errors concentrate on a few authors:** 24 errors involve 16 author pairs, and one
  author is in 8 of them. That's a writer whose style looks generic for the community, and
  the "community homogeneity" risk in `docs/backlog/community-homogeneity.md`.
- **Longer messages**: long, content-heavy posts carry more topic signal into LUAR's
  embedding.
- **The readable habits don't flag these errors**: when the model is fooled, the habits look
  alike too. The habit table is no safeguard against topic-driven false matches.
- Not a factor: copy-paste or shared lines, quoting, links (all near zero).

## 2. IRC: false INCONSISTENT (the true author excluded)
27 of 955 same-author pairs (18 nicks).

| Driver | Errors | Correct positives |
|---|---|---|
| Condition | **14 of 27 at 10 known × 5 questioned**; 6 at 10×10; 5 at 25×5; 2 at 25×10 | |
| Topic overlap, median | **0.032** | 0.074 |
| Readable habits "unusually different", median | **2** | 0 |
| Days between the two samples, median | 54 | 71 |

- **Short samples plus a change of subject.** The same person on a different topic, with 5
  lines, can look like a stranger. This mirrors the forum false matches: topic dominates in
  both directions.
- **The person's habits really differed between the samples** (2 unusually different, against
  0 for correctly recognised pairs). That fits context-dependent style (helping someone vs
  chatting).
- **Not time drift:** errors are not further apart in time than correct pairs.
- On different-author IRC pairs, the readable habits agree with the model: unusually
  different habits correlate with lower LRs (Spearman −0.50).

## What this means for an examiner (and the report)
1. **Same-topic comparisons need extra caution.** A SUPPORTS between two writers in the same
   niche community is the most likely false match. Candidate improvement: a topic-overlap
   check in the report, e.g. "the two sides share unusually many content words; validation
   false-match rate for same-topic pairs is X%". It must be validated before use.
2. **INCONSISTENT on short samples about different subjects is weak evidence**. That was
   already known from X7 and X8; now there's a concrete pattern to report.
3. **The readable-habit table helps in the other direction** (it shows real differences) but
   cannot catch topic-driven false matches.
4. **Community-specific calibration** (backlog) is the structural fix for "generic" authors in
   tight communities.

## Limits
- Small error counts (24 and 27) from one community per genre; medians, no CIs.
- Topic overlap by content words is a rough proxy (subreddit membership is the exact label
  for forum pairs and agrees with it).
