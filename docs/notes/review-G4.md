# Review G4: Bench gating and LR population (fixes to T02, T03, T04, T07)

An independent review found four HIGH issues in the Bench. All four are fixed here, with no
contract, scoring or wording-table change.

## What was fixed

1. **Direct Bench comparisons skipped the T07 evidence checks.** (`ComparisonBench.tsx`)
   - A Bench without a spec now runs `useEvidenceChecks` on exactly what Compare sends:
     `pairInput()` builds side A, the pooled known accounts and the questioned side for both the
     checks and `runComparison`.
   - It shows the workspace's `EvidenceChecks` box, and Compare waits for the review it needs.
     Compare stays off for `not_comparable`.
   - Compare sends `evidence_review`.
   - `evidenceBlockText` moved from `CaseWorkspace.tsx` to `PairOptions.tsx` so both screens share it.
   - Spec mode is unchanged: it still uses the checks pinned in the spec.
2. **The genre rerun ignored a withdrawn spec confirmation.**
   - `compare()` now refuses to submit unless the path is allowed: a ready, unedited, confirmed
     spec in spec mode, or unblocked evidence checks otherwise.
   - `GenreConfirm` takes `disabled` and is off whenever the spec is not ready.
   - A result is also keyed to the spec it ran on, so it can't carry over to another spec.
3. **`useSpec` loaded only once per case.**
   - Loading is now keyed to the case and the reference (`spec:<id>` / `pair:<ref>`). A new
     reference drops the old spec, its applied sides and its confirmation, then loads the new one.
   - When the URL is only rewritten to the spec already shown (after pinning or "Save as a new
     specification"), nothing reloads.
4. **The LR's reference population showed only when validation results existed.**
   (`BenchResult.tsx`)
   - With an LR and no `case_validation`, the Bench now shows "Calibrated on <population>" from the
     existing `population` fact, followed by the existing `validation` fact ("Unavailable: no
     validation results match this comparison's conditions.").
   - No fact key or wording changed. The T04 golden files are unchanged.

## Tests

`apps/web/e2e/bench.spec.ts` has 5 new tests (`G4 bench: …`):
- the direct evidence review, its request and the review sent;
- identical evidence turns Compare off;
- an unticked spec confirmation disables the genre rerun;
- client navigation from the direct Bench to spec A, then to spec C, in the same case;
- the LR population without validation results.

## Also changed

- `pyproject.toml`: `transformers` was added to the mypy missing-imports override, next to
  `torch`. On the base commit, `uv run mypy` failed on `scripts/t08_score.py` in an environment
  without the model stack.

## Known limits

- Changing the *case* (not only the reference) during client navigation still keeps the earlier
  case's pool until the new case loads. This is outside these findings.
