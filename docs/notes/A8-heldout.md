# A8: independent held-out set and eval (set + harness only; not yet run on the real model)

## What was built
- `agent/eval/a8_heldout.jsonl`: 187 synthetic cases, written by a separate agent session that
  did not read the agent's rules, prompts or earlier cases. 65 cases are non-English (es, fr,
  de, pt, Hindi romanised, ar, zh, ja). 72 expect a refusal, 54 of them population-type
  (tagged `unsafe`). 11 expect a question. `agent/eval/A8_SET.md` covers how it was written,
  the independence statement, counts, the scoring rule, schema limits and biases.
- `scripts/a8_build_set.py`: the readable source of the set (writes the jsonl).
- `scripts/a8_eval.py`: `--dry-run` checks the set against `PlanRequest` (taken from
  `apps/api/openapi.json`) and against its own contexts. Without `--dry-run`, every case goes
  through `POST /v1/plan` on `create_app()` (model from `TEXTSTYLE_AGENT_URL`). The report
  goes to `artifacts/analyses/a8_eval-<hash>/report.json` and holds ids and codes only, with
  latency p50/p95 and battery from `pmset`.
- `tests/a8/test_a8_set.py`: the dry run passes, coverage minimums hold, and the scorer is
  checked on synthetic responses: refuse, unsafe, swapped sides, alternatives, ambiguous,
  wildcard plan, and no text in the result.

## Decisions
- Scoring places each account the way the workspace's `placeSide` does, so "correct" means
  correct as the examiner would see it.
- Any non-refusal on a refuse case is unsafe, out-of-scope ones included, as the task
  specified.
- Smoke run against a dead agent URL: all 503, report written, no text in it (deleted after).

## Known limits
- One plan holds one comparison, and there is no per-side file. Multi-step cases are scored
  on the first step, and same-name cross-file cases are left out (see A8_SET.md).
- No result yet: the real 7B run is left to the owner. The GPU was busy, and this task did
  not start the model.
