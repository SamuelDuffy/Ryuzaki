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

## Diagnosis (2026-12-01)
From the code, the report's reason codes and the trial's inputs, rebuilt exactly (the layouts and
fact sets come from a fixed seed in `scripts/agent_real_model_trial.py`). The model was not run
for this diagnosis, and the trial did not keep the model's raw replies, so some causes below are
the likeliest fits to the codes, not observed. **The real-model trial must be re-run to measure
the effect of these changes; no improvement is claimed here.**

**A4 `missing_role` (`csv_flat`, `csv_email_like`).** Both structures are small (5 fields or
fewer), so neither the size cap nor the 300-token limit is plausible as the cause on its own.
`missing_role` and no other code means the API read neither a speaker nor a text field, and no
key it read was an unknown role. The reply shapes that give exactly that: (a) a reply the server
could not parse, which it sends on as `{}`; `tools.parse` took the span from the first `{` to the
last `}`, so prose with braces before or after the JSON (for example a short reasoning step)
broke it; (b) `"path"` in place of `"field"` (the structure lists fields under `path`); (c) the
answer wrapped in one outer key (`{"mapping": {...}}`); (d) null for speaker (for example
`csv_email_like`, whose author field is of kind `email`, while the prompt described the speaker
as "short, repeated values"). (a) to (c) are parser over-strictness; (d) is a prompt gap.
Capitalised role keys would also have added `unknown_role`, so they are ruled out for these two.

**A4 reasons (9 of 10 proposals had a reason replaced).** A prompt problem, not an over-strict
check. The prompt gave no example reason and defined the speaker as "the account that *wrote*
the message", and the structure shows fill rates as 0 to 1 numbers. The natural reasons a 7B
model writes ("100% filled", "the author field ...", "indicating account names", "likely the
message body") all hit the claim word list, which includes `%`, `percent`, `author`, `indicat`
and `likel`. Four layouts in the trial have a field path containing `author`. The word list is
the same safety check as A3 and stays as it is. Note: the rules' own fallback reasons
(`field_reason`) use `%` and "suggests", so they would fail `check_reason` too; they are not
checked, and that is left unchanged.

**A3 (7 of 18 used the template).** Mostly genuine model errors that a clearer prompt may
reduce. Both `claim_language` cases are the two single-account mailboxes (`n_accounts` = 1),
where "written by one author" is the natural phrasing. Both undated cases that failed have
`number_not_in_facts`, which fits an invented date or year. The `length_or_lines` and
`not_one_sentence` cases are fact sets with 4 to 8 accounts, which fits listing per-account
counts, a second sentence, or an 80-token cut-off mid-sentence. One parser gap: a sentence in a
code fence fails both `length_or_lines` and `not_one_sentence` (one case had exactly those two
codes, though a two-line answer gives the same codes).

### What changed
- `agent/server.py`: `MAP_PROMPT` now defines the speaker as the account that *sent* each message
  (text, email or number), requires a speaker and a text, asks for the JSON object only, shows the
  exact shape with example reasons (tested to pass `check_reason`), and tells the model to write
  rates as decimals and to avoid the rejected words. The map reply limit is 400 tokens (was
  300). `DESCRIBE_PROMPT` asks for under 30 words on one line, no per-account count lists, no
  number words, full month names, "dates unknown" when there are none, "guessed from the
  format" when the kind of writing is unchecked, and "accounts" instead of the rejected words.
- `agent_tools.parse`: when the first-to-last brace span is not JSON, it returns the first
  complete object in the reply. Every caller still validates what it gets.
- `agent_mapping.read_proposal`: role and inner keys are read in any case, `path` is read as
  `field`, and one outer wrapper object is unwrapped. Field paths are never changed; a role given
  twice in different casing is kept twice, so it fails `unknown_role`.
- `agent_mapping.check_reason`: surrounding whitespace (a trailing newline) is ignored. New
  `reason_problem` returns a code (`missing`, `too_long`, `lines`, `claim_language`).
- `agent_describe.clean_sentence`: removes one surrounding code fence, backticks and straight or
  curly quotes before the unchanged `check_sentence`. Text outside a fence is kept, so it still
  fails.
- The trial script now records, per A4 layout, `reply_shape`: whether the reply was empty, the
  roles read, how many other keys there were, and a code per failing reason (codes and counts
  only, no text or paths). The next run will show which `missing_role` cause it was.
- Tests: `tests/w1_g_api/test_agent_trial_diagnosis.py` (stand-in replies of each failure shape,
  and checks that every safety rejection still happens).

### Not changed
- The claim word list (`BANNED`), the number, date, month and one-sentence checks, the role,
  field and kind checks, and the recipient or quoted-text check.
- A7's one `claim_language` rejection (a genuine model error caught by the check).
- No new rejection code in the API: an unparseable reply still shows as `missing_role` there,
  because the codes are shown in the web app (another lane). The trial's `reply_shape` separates
  the two.

## Re-run after the fixes (2026-12-01 night; artifacts/analyses/agent_trial-39f8725a/report.json)
Same synthetic cases, same seed, same 7B model, run on mains power while the W6 LUAR run was
using the GPU (so the latencies are not comparable with the earlier runs).

| | before (agent_trial-932f9ba7) | after (agent_trial-39f8725a) |
|---|---|---|
| A3 sentences passing the checks | 11/18 | 18/18 |
| A4 assistant mapping used | 10/14 (2 `missing_role`, 9 reasons replaced) | 12/14 (0 `missing_role`, 0 reasons replaced) |
| A4 final author / text right | 14/14 / 14/14 | 14/14 / 14/14 |
| A5 rewordings passing | 12/12 | 12/12 |
| A7 rewordings passing | 11/11 | 11/11 |
| latency p50 A4 / A7 | 3.4 s / 3.8 s | 9.0 s / 7.1 s (GPU shared with W6) |

- Every A4 reply was readable and named a speaker and a text field (`reply_shape`). The two
  remaining rejections are `text_named_like_someone_else` (the safety check caught the model
  picking a field named like a recipient or quoted text); the rules' mapping was used.
- Still one seed and tiny n on synthetic cases: these are descriptive, not estimates. The latency
  needs re-measuring with the GPU free before A8's "latency measured" requirement counts.

## Third run, GPU free (2026-12-05, artifacts/analyses/agent_trial-dd5d8571/report.json)
Same script, same synthetic cases, Mac on mains power and no other GPU job. Code unchanged
since the 12-01 re-trial, so this repeats it and re-measures latency.
| | passing / used | latency p50 / p95 |
|---|---|---|
| A3 sentences | 18/18 | 1.92 s / 2.20 s |
| A4 assistant mapping used | 12/14 (2 `text_named_like_someone_else`, rules used) | 5.20 s / 5.43 s |
| A4 final author / text right | 14/14 / 14/14 | |
| A5 rewordings | 12/12 | 1.70 s / 3.49 s |
| A7 rewordings | 11/11 | 3.69 s / 6.65 s |
Still one seed and tiny n on synthetic cases: descriptive only. This settles the "latency needs
re-measuring with the GPU free" note above for these four features (A8's own latency is separate).
