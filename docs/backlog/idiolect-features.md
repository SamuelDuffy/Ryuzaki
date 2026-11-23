# Backlog: idiolect (pet-word) features

Status: PARKED (raised by the project owner 2026-11-23; candidate W3 experiment)

## Question
Do the models notice that someone loves a particular word (e.g. "cheery")?

## Current state
- **StylometricDistance (W1-C):** no. It only counts fixed lists (function
  words, pronouns, negations, informal abbreviations). The unique-word fraction
  measures vocabulary richness, not *which* words.
- **CharNgramTfidf (W1-D):** partly.
  - "cheery" becomes char 2–5-grams that two corpora can share.
  - IDF up-weights rare n-grams, and sublinear TF damps repetition.
  - The vocab is fit on train only, so n-grams never seen in training are ignored.
  - One pet word is diluted among thousands of n-grams; several pet words add up.
- **LUAR / STAR:** probably, since they're trained to separate authors, but the
  effect isn't visible.

## Proposal
Explicit idiolect scorer:
- **Profiles:** for each corpus, find the words it overuses relative to a
  background corpus, using a weighted log-odds ratio with an informative Dirichlet
  prior (Monroe, Colaresi & Quinn 2008). The background is fit on the train split
  only (rule 2).
- **Score:** overlap or rank correlation of A's and B's distinctive-word profiles,
  reported as `uncalibrated_similarity` (rule 5).
- **Explanations:** a report could list shared distinctive words.

## Risks
- **Topic leakage:** pet words are often topical. Judge it on the primary metric
  (same-topic different-author pairs). Rule 8 applies: keep it only if fusion
  improves beyond the CI. Consider restricting it to non-topical words, e.g.
  adjectives/adverbs/interjections, or words spread evenly across topics in train.
- **Privacy:** listing words in reports surfaces fragments of user text. Rule 4
  forbids raw text in logs and saved files. Decide whether the report may show
  them, and keep them out of artifacts/metrics either way.
- **Data size:** needs enough messages per side for stable profiles. Below that
  threshold, return no score (None) rather than a noisy one.

## Where it fits
Candidate component for W3-A fusion (an E-series ablation), next to E0
(char n-gram), E1 (stylometry), E2 (LUAR) and E3 (STAR).
