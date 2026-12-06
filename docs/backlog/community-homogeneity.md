# Backlog: stylometric homogeneity inside communities

Status: PARKED (raised by the project owner 2026-11-23). Step 1 DONE as an analysis on
existing val predictions (2026-12-01): `experiments/notes/community-slices.md`,
`artifacts/analyses/community_slices-25a64da5/report.json`. ASF (community = list, topic held
at project): same-list negatives point harder (LUAR k10 ΔAUC −0.035 [−0.091, +0.004]), CI
includes 0, so not shown. Reddit (community = topic): same-subreddit negatives give about 10%
false alarms at the 5% val threshold vs ≤ 2% across subreddits (LUAR, STAR, char n-grams).
Community vs topic is still unresolved. Step 2 = X4/X5 (cohort S-norm). Step 3 DONE as X24
(2026-12-05, `experiments/notes/X24.md`): within-community feature scaling for E1 not shown to
help (Reddit k10 ΔTPR@5% +0.010 [−0.064, +0.058]); E1 unchanged. Step 4 needs an owner decision
(the examiner would have to declare a community); step 5 is last resort; both need community data.

## Concern
In a tight community (e.g. a Discord server), members converge on shared slang,
casing, emoji and phrasing. They look alike compared with the general population
but are still distinct from each other. Similarity judged against a general
population will then produce **false positives inside the community**: "SUPPORTS"
for two different members.

## Why the current models are exposed
- **StylometricDistance (W1-C):** feature scales come from spread across all
  training authors. The features that separate members within a community vary
  much less inside it, so they get scaled down and look like noise.
- **CharNgramTfidf (W1-D):** IDF is fit on general training data. The
  community's in-group vocabulary is rare there, gets high weight, and is shared
  by every member, which inflates similarity.
- **LUAR / STAR (W1-D):** trained on Reddit to tell authors apart. Embeddings also
  carry community and topic signal, so raw cosine is likely higher for any two
  members of the same community.
- **Thresholds/calibration:** a threshold chosen on general pairs would be too
  lenient inside a homogeneous community.

## What already helps
- The predeclared primary metric is TPR at FPR <= 5% on same-topic
  different-author pairs (hard negatives).
- In `convokit_subreddit`, topic = subreddit, so "same-topic" negatives are
  effectively same-community negatives.
- `PairDifficulty` already has `same_community`. Nothing samples it yet.
- CLAUDE.md rule 5: calibrated scores must name their calibration population.

## Known gap
Topic and community are conflated in the Reddit data, so we can't tell whether a
model struggles because people share a *topic* or share a *dialect*. Discord-style
chat has both.

## Planned changes

### 1. W2-B: separate same-community slice (DONE as analysis, see status)
- Report same-community different-author negatives as their own slice, distinct
  from same-topic wherever metadata allows (e.g. the same subreddit across
  different topics/threads, or a community with multiple channels).
- Report it in distinct authors with an author-grouped bootstrap CI (rule 7).
  Mark it `insufficient` when there are too few negative authors.

### 2. W3-A: cohort (score) normalization experiment
- Standard in speaker verification (S-norm / AS-norm).
- Score A vs B. Also score A and B each against a cohort of other members of the
  same community. Report a z-normalized score: how much more similar A and B are
  than each is to their peers.
- Candidate variants: z-norm on A's cohort, on B's cohort, symmetric S-norm, and
  top-k adaptive S-norm.
- Rule 8 applies: keep it only if it beats the simpler model on the primary
  metric beyond its CI.

### 3. Community-local feature scaling (W1-C follow-up)
- Option to standardize stylometric features by within-community spread instead
  of global spread.
- The fit must still use train-split authors only (rule 2).

### 4. Per-community evaluation and abstention
- If a community is too homogeneous to separate members at the target FPR, the
  decision policy should return INCONCLUSIVE with a specific abstention reason
  (e.g. `community_too_homogeneous`) rather than a guess (rule 6).

### 5. Hard-negative training (last resort, most expensive)
- Fine-tune with negatives mined within communities (`model_mined` difficulty).
  Consider it only after options 1–4 have been measured.

## Open decision (needs the project owner)
**Using other chat participants as a cohort.** A Discord export naturally contains
other members, which would make a ready-made cohort. But the outline (06.2 step 7)
excludes other participants' messages from the style corpus. Using them for cohort
normalization is a different use of their text and needs its own consent and
privacy policy decision before it is built. Alternatives: a public same-community
reference cohort, or a cohort drawn from licensed data only.

## Data needed
Owner 2026-12-06: "approve all data sources". No consented community-chat dataset has been
identified yet; scraping Discord stays out of scope (CLAUDE.md). A candidate still needs a card.

- A dataset where community and topic vary independently (multi-channel
  communities, or the same people across topics). A consented/authorized Discord
  source would need a dataset card and approval (W1-F process).
