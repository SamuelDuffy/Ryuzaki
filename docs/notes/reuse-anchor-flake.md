# reuse-anchor-flake: duplicate reuse search after Back

## Cause (a real product issue)

`ReusePanel` keeps finished answers in memory (`kept`, per key) and skips the search when one
is kept. It had no record of searches still running. When the examiner left an anchor (for
example "Search the whole scope") before that anchor's search answered, and then pressed Back,
nothing was kept for the anchor yet. The panel then sent the same search a second time while the
first was still running.

The spec's earlier steps wait for "one pair shown". That condition is already true from the
previous answer, which stays visible while the next search loads, so the steps do not wait for the
E2 search to finish. On an idle machine the API answers before Back and the kept answer is hit.
Under parallel load it often has not answered yet, so the panel sent a fifth search.

The other causes named in the brief were ruled out:
- StrictMode: the e2e suite runs a production build (`next start`).
- A stale effect: the load key was correct; only the in-flight state was missing.
- A popstate double-fire: there was one search per key change.

## Fix

In `apps/web/components/cases/ReusePanel.tsx`, a module-level `running` map holds searches that
are still running. Each entry is keyed by the full load key ("Run again" counter included) and
the pinned snapshot. A second request for the same key gets the same promise. The entry is
removed when the search settles, so the load's own retry after an error and "Run again" still
send a new search. The test was not loosened.

## Regression

`e2e/case-reuse-anchor.spec.ts` has a second test, "Back to an anchor whose search is still
running does not search again". It holds the E2-anchored search with `page.route`, switches to
the whole scope, presses Back, and only then releases the search. It asserts exactly one E2
search and three searches in total. On unmodified code it failed, with 4 searches.
With the fix it passes.

## Verification

- `--repeat-each=20 --workers=4` on the spec: 40 of 40 passed.
- Full mocked project (`--project=chromium --workers=4`): 151 of 151 passed in each of 3 runs.
- `npm run lint`: 0 errors. `tsc --noEmit`: clean.

## Limits

- The guard covers the reuse panel only. Other modules on `useLoad` have no kept-answer memory,
  so a return to them always loads again, and that is their intended behaviour.
- `case-reuse-anchor.spec.ts` calls the live API through `makeCase` but never names `LIVE_API`.
  It therefore runs in the mocked `chromium` project, next to the mocked specs, and not in
  `chromium-live`. This was left as it is.
