# W1-C - Stylometric feature registry

## Built
- `textstyle_core.features` (outline 07.1-07.3, 07.5):
  - `registry.py`: `FEATURES` / `REGISTRY` (version `REGISTRY_VERSION = "1"`). Each
    `FeatureSpec` has name, group, definition, units, version, aggregations, language
    (`"en"` for English-specific features, `None` otherwise) and an extractor.
    41 features in 5 groups: length/rhythm (char/token/sentence counts, mean word
    length, unique-token fraction, one-word messages), orthographic (uppercase ratio,
    lowercase-only / ALL-CAPS / initial-capital messages, repeated letters,
    apostrophe omission, contractions, informal abbreviations), punctuation (terminal
    class period/question/exclaim/ellipsis/none; comma, ellipsis, dash, semicolon,
    parenthesis, double-quote, `!`, `?` rates; repeated `!?` runs), emoji (emoji
    clusters, emoji-bearing messages, ASCII emoticons, face/heart/gesture shares),
    English function words (pronoun, article, preposition, conjunction, auxiliary,
    negation, total), each normalised by token count.
  - `text.py`: regex tokenizer (letter/digit runs with internal apostrophes), emoji
    cluster matcher (ZWJ sequences, skin tones, VS16, flags count once), standalone
    ASCII emoticon matcher. Punctuation and token features run on text with emoji
    and emoticons removed.
  - `aggregate.py`: per corpus, `<feature>.<agg>` statistics where agg is
    `median`/`q25`/`q75` (counts), `pooled` (sum num / sum den) + `median`
    (ratios), or `pooled` only (indicators/rates); plus `<feature>.missing` = share of
    messages where the feature does not apply.
  - `distance.py`: `RobustFeatureScaler` and `StylometricDistance` (Scorer protocol).

## Decisions
- Every feature returns `(numerator, denominator)` per message. Denominator 0 means
  "not applicable" (no tokens, no cased letters, no emoji, no contractions...). Those
  messages are excluded from statistics and counted in `.missing`. A statistic with no
  applicable message is `None`, never 0 / NaN / Inf.
- Scale per statistic = IQR / 1.349 across train corpora' aggregates, falling back to
  sample std when IQR is 0; statistics that are still constant (< 1e-9) or seen in
  fewer than 2 train corpora are dropped.
- Score = mean over statistics defined in both corpora of min(|a - b| / scale, 10).
  Cap stops a single statistic dominating. `score_semantics="uncalibrated_distance"`
  (higher = less similar). `raw_score=None` when nothing is comparable.
- `fit` (rule 2): requires >= 2 corpora and every message to have `split == "train"`
  (messages with `split=None` are rejected too), and freezes: a second `fit` raises.
  `score` before `fit` raises `ScalerNotFittedError`. Errors carry counts and corpus
  ids only, never text.
- `.missing` indicators are reported but not used in the distance (many share the
  same denominator, e.g. "no tokens", so they would be double-counted).
- `contributions(a, b)` exposes per-statistic standardized diffs (model behaviour,
  not causal facts, per 07.6).

## Tests (`tests/w1_c_features/`)
- `test_registry.py`: hand-computed (num, den) cases for every registered feature
  (a test asserts the case table covers the whole registry).
- `test_aggregate_distance.py`: hand-computed quantiles/pooled/missingness, None on
  empty/inapplicable, scorer protocol, unfitted error, non-train rejection, frozen
  fit, constant-statistic dropping, symmetry/ordering, persona fixture sanity check
  (same-persona halves closer on average than different personas).
- `test_properties.py`: hypothesis on arbitrary Unicode and an emoji/punctuation-heavy
  alphabet, incl. empty strings and empty corpora: no NaN/Inf anywhere.

## Schema change requests
- `ComponentScore.n_windows` is required, but this scorer works on whole corpora,
  not windows; it currently reports `n_windows=0`. Suggest an optional `n_messages`
  (or making `n_windows` optional) so whole-corpus scorers can report their sample.

## Known limits
- Function-word, abbreviation and contraction lists are English only
  (`language="en"`); no language detection here. POS n-grams, parse depth,
  spelling variants, burst / response-time features (07.1, need timestamps) and
  topic-control features (07.4) are not implemented.
- Heuristics: "to" counts as a preposition, sentence splitting breaks on
  abbreviations like "e.g. ", emoji ranges are Unicode-block based (some
  non-emoji symbols in U+2300-27BF / U+2B00-2BFF count as emoji), emoticon list
  is ASCII only.
- Type-token ratio is length-dependent; corpora of very different message lengths
  are not length-normalised.
- No bootstrap feature-stability analysis yet (07.5); that belongs with evaluation.
- No dependencies added.
