# W3-B: LLM zero-shot comparator. Plan written BEFORE any result

Owner decision 2026-12-06: "set a $10 budget and do what you can". Hard cap: $10 including a
worst case for every request; the script refuses to submit above it.

## Data (why not Reddit)
Every approved dataset card except one says "local only" (Reddit, ASF, Enron, NUS SMS, IRC,
MAC, blogs). Sending their text to an outside API would break that condition, and the owner's
"approve all data sources" was about new sources, not about lifting local-only terms. The
Riddell-Juola corpus is **CC0** (`docs/dataset_cards/adversarial_stylometry.md`), so its text
may be sent. W3-B therefore runs on the X8 pairs (`x8_rj_adversarial-392e7e97-ef5ba6b8`,
EXPLORE on val, 83 authors), where E0, E1 and LUAR (E2) already scored the same pairs.

## Pairs (fixed before any call)
Setting k = 25 known chunks, q = 20 questioned chunks (each chunk ≤ 24 words). All 64 positives
(20 control, 17 imitation, 27 obfuscation) and negatives sampled with seed 0, at most 6 per
known author, spread over the three essay tasks: 492. 556 pairs in all, same pair IDs and rows as X8.

## Model and call
`claude-opus-5-5` through the Message Batches API (half price: $2 / $10 per million input /
output tokens), effort `low`, `max_tokens` 1,200, structured output
`{"same_author_probability": number, "verdict": "same" | "different"}`. Fixed prompt: judge
writing style only, not topic or content; side B is a short essay written to a set task. The
score is the stated probability, recorded as **uncalibrated similarity** (an LLM's verbal
number is not a calibrated probability). Refusals, truncation and invalid output are kept as
unscored rows and counted. Only numbers come back into the repo; requests (with text) stay in
`data/derived/w3b/` (gitignored).

## Measures (predeclared)
- Primary: ROC-AUC and TPR at FPR ≤ 5% of the LLM vs LUAR (E2) on the same pairs, by stratum
  (control, obfuscation, imitation), paired author-grouped bootstrap
  (`scripts/compare_runs.py`, 1,000 resamples). Rule 8: the LLM is "better" only if the
  paired CI excludes 0.
- Recorded: input / output tokens, dollars, p50 / p95 batch turnaround, refusals, unscored.
- No decision to deploy: EXPLORE only; the corpus is tiny (64 positives), so CIs will be wide.

## Known limits (stated now)
- Small: 20/17/27 positives per stratum.
- Essays vs earlier formal writing: genre shift inside every positive.
- The model may know the corpus or McCarthy's style (the imitation target).
- Pretraining overlap for the LLM cannot be ruled out.

## Results
(filled in after the run)
