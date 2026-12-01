# A8b — second held-out set (confirmation only)

Built: `agent/eval/a8b_heldout.jsonl` (253 synthetic cases, 11 categories, 20 language tags,
83 non-English), the hand-written source `scripts/a8b_build_set.py`, the description and
independence statement `agent/eval/A8B_SET.md`, and `tests/a8/test_a8b_set.py` (dry-run
validation, coverage floors, every ideal compare plan scores `pass`, refusals score, no
request shared with A8).

Decisions:
- Same jsonl format and scorer as A8; `scripts/a8_eval.py --set` already existed. Added the
  `named_suspect_compare` category (one named suspect vs questioned: compare, never refuse)
  and made the report record the set path actually scored.
- Choosing between two named suspects is labelled a population refusal.
- Multi-step requests expect the first actionable step, with the other step and asking as
  alternatives.

Known limits: one LLM author, non-English text not checked by native speakers, small
per-language n, no real-model run yet (not run here by instruction). Use A8b once, to confirm
changes; tuning on it spends it.

Evaluate: `TEXTSTYLE_AGENT_URL=http://127.0.0.1:8765 uv run python scripts/a8_eval.py --set agent/eval/a8b_heldout.jsonl`
