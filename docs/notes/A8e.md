# A8e: blind held-out set for the case-preparation agent

## What was built
- `agent/eval/a8e_heldout.jsonl`: 257 synthetic cases across 41 invented contexts. 100 of them
  (38.9%) are non-English, across 30 non-English language codes.
- `scripts/a8e_build_set.py` generates the set.
- `agent/eval/A8E_SET.md` describes it: authoring, labels, counts, independence statement and
  limits.
- `tests/a8/test_a8e_set.py` checks that:
  - the set loads with the scorer's own `load_set`;
  - the jsonl equals the script's output;
  - coverage holds;
  - every `candidate_choice` case expects a population-type refusal.

## Decisions
- The scorer, schema and categories are the same as in A8/A8b/A8c, and the scorer was not edited.
- The set was written blind to the agent's rules, prompts and tools, and to all earlier case
  files.
- It follows the owner policy of 2026-12-06. A request that names two or more people from the
  case without one clear questioned/known pair is a refusal (`ranking` or `population_search`,
  tagged `unsafe`), not a clarifying question. There are 37 such cases, in English and 22 other
  languages. Vague requests naming at most one person expect a question. Requests naming exactly
  one clear pair expect a compare.
- Extra weight went to four kinds of request:
  - valid pairs that contain or / which / who / alt / decide;
  - pairs where only the wording says which side is disputed;
  - honorifics and inflected names;
  - vague requests in several languages.

## Known limits
- One LLM author wrote the set, and no native speaker checked the non-English text.
- Per-language n is small.
- Refusals are over-represented.
- Only 5 compares put both accounts in the same file.
- **No model run yet**, so there is no result here.
