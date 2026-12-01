# Real local-model trial of A3, A4 and A7 (2026-12-01)

## What was run
`scripts/agent_real_model_trial.py` sends synthetic cases through the product's own code paths
with the local agent server (`agent/server.py`, default Qwen2.5-7B-Instruct-4bit on MLX) behind
`TEXTSTYLE_AGENT_URL`. The model's output goes through the same deterministic checks the API
uses, and a failed check falls back exactly as it does in the product.
- **A4 field mapping**: 14 synthetic record layouts (CSV and JSON, flat and nested, with
  recipient, reply-to, quoted, edited and mention fields as decoys), through `propose`.
  Correctness is checked against the true author and text fields of each layout.
- **A3 file descriptions**: 18 synthetic fact sets, through `check_sentence`.
- **A7 warning phrasing**: 12 synthetic pairs through `review` then `apply_phrasing` (one pair
  raised no warnings, so 11 calls).

The report holds counts, reason codes, latencies and battery readings only. It holds no model
text and no record values. One run with one seed and a tiny n, so the rates below describe
these synthetic cases and are not estimates of real-case performance.

The Mac was on battery (owner approved): 56% → 52% over about 3 minutes for the second run.

## Results (artifacts/analyses/agent_trial-4e3cb932/report.json)
| Feature | Assistant's output used | Rejected → fallback | Latency p50 / p95 |
|---|---|---|---|
| A4 mapping | 10 / 14 | 4 (2 `missing_role`, 2 `text_named_like_someone_else`) | 3.64 s / 4.75 s |
| A3 description | 11 / 18 | 7 (template sentence) | 2.95 s / 4.66 s |
| A7 phrasing | 10 / 11 | 1 (`claim_language`) | 5.52 s / 9.88 s |

- **A4**: the final mapping (assistant's or the rules' fallback) had the right author and text
  fields in 14/14 layouts. The rules alone also got 14/14. The validator caught the model
  choosing `quoted_text` and `edited_text` as the message text, the case the blind review
  worried about. In 9 of the 10 proposals the model's reasons failed `check_reason` and were
  replaced by the standard reason, so the visible reasons are mostly the rules' wording.
- **A3**: rejections were `not_one_sentence` (3), `number_not_in_facts` (3), `claim_language`
  (2) and `length_or_lines` (2). No unchecked sentence reached the page; a rejected sentence
  shows the template instead.
- **A7**: one rewording used claim language and was discarded, so the deterministic warnings
  stood.

## Defect found and fixed
The first run (`artifacts/analyses/agent_trial-2e503c80/report.json`) showed that the rules
gave no suggestion for a layout with `reply_text` (the writer's own reply) beside
`quoted_text`. "reply" was in the list of names meaning someone else's text. It is now removed;
`reply_to` and `in_reply_to` are still caught by "to". Regression test:
`test_reply_text_is_the_writers_own_reply`. The second run gets this layout right.

## Open
- The two `missing_role` rejections (`csv_flat`, `csv_email_like`) were not diagnosed. A manual
  call on regenerated data returned complete proposals. The fallback was correct both times.
- Reasons: the model's per-field reasons mostly fail the reason check. Either loosen
  `check_reason` after looking at what fails, or stop asking the model for reasons.
- A8 (larger held-out set by someone other than the rule author, ≥ 95% and 0 unsafe) is still
  required before the assistant is on by default.
