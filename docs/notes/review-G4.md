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
  case's pool until the new case loads. This is outside these findings. (Fixed in round 2 below.)

## Round 2

A second review found four more HIGH issues. All four are fixed, with no contract or wording-table
change and no visual redesign.

1. **Evidence checks stayed with the previous case.** (`ComparisonBench.tsx`, `PairOptions.tsx`)
   - `useCasePool` now empties the pool and both sides when the case changes, and names each loaded
     pool (`<case>#<load>`).
   - The evidence-check key and the result key both include that name, so the same E1/E2 account
     names in another case are checked again, and the old result and late runs are dropped.
   - Compare waits until the current case's files have loaded.
   - `useEvidenceChecks` clears the review whenever its key changes.
   - Earlier comparisons ("others") are cleared when the case changes.
2. **A late "Save as a new specification" replaced a spec the user had since opened.**
   - Each save takes a token. Changing the case or reference invalidates it.
   - A stale success, error or `saving` reset is dropped.
3. **An old Cross-compare screen could make Bench links for the wrong case.** (`CrossCompare.tsx`)
   - A result now stores the case it ran in, and its Bench links use that case.
   - A run sequence number drops responses that arrive after another run starts or the case changes.
   - Loading a case is also cancelled when the case changes.
4. **A failed model lookup left Cross-compare stuck on "Counting…".**
   - The plan line now shows "Could not load the comparison models. Is the Ryuzaki service
     running?", using the existing error style, with a "Try again" button that asks again.

Tests: 2 more in `e2e/bench.spec.ts` and 2 in `e2e/cross-compare.spec.ts` (`G4 …`). All four fail
on the earlier code.

## Round 3

A third review found three more HIGH web issues. All three are fixed, with no contract,
wording-table or visual change.

1. **A pending upload could overwrite another case's evidence pool.** (`ComparisonBench.tsx`)
   - `useCasePool` keeps a pool generation, bumped whenever the case changes.
   - `addFiles` (and `loadDemo`) capture it when they start. If the case has changed by the time an
     upload or preview finishes, the result is dropped, and the remaining files are not sent. The
     exhibit ID is no longer enough to place a completion, because the same ID (for example E3) in
     another case is other evidence.
2. **Client URL navigation left Cross-compare on the previous case.** (`CrossCompare.tsx`)
   - The case now follows the `case` search parameter, through router navigation and browser
     history as well as the picker. Without a case in the URL, the current case (or the first
     one) stays, as before. The existing case-switch effect then cancels the old run and loads the
     new case.
3. **UI ratio formatters turned finite LRs into Infinity.** (`BenchResult.tsx`, `CrossResults.tsx`)
   - The Bench evidence scale and the Cross-compare pair detail now use `times()` from
     `lib/reportFormat.ts`. Above 10^15 it writes "m × 10^e" from the log, so log10 LR ±400 shows
     "1.0 × 10^400" instead of "Infinity". Below that, the output is unchanged. No other ratio
     formatter in `apps/web` raises 10 to an LR (searched for `Math.pow`, `10 **`).

Tests: 2 more in `e2e/bench.spec.ts` (a held upload in case A finishing after navigation to
case B, which has its own E3; the evidence scale at ±400) and 2 in `e2e/cross-compare.spec.ts`
(router push and browser back between two `?case=` URLs; matrix pair detail at ±400).
