# Worktree cache duplication: measurements and recommendations

Investigation only (no code or config change). Host: Apple Silicon Mac, APFS, uv 0.12.9,
mypy 2.4.1, Next 15.5.4. All experiments ran in a scratch directory, never in the repo.
"Real" cost = change in `df -k` free space on /System/Volumes/Data (after `sync`), not `du`.
`du` counts APFS clones as full size, so it overstates. Numbers are single runs on a live
machine (other processes write to the volume), so treat +/- 10 MB as noise.

## Summary

| Item | `du` per worktree | Real cost | Verdict |
|---|---|---|---|
| `.venv` | 832 MB | about 7 MB | Already cheap. All 30 existing `.venv`s were made by uv (`uv =` line in pyvenv.cfg), so they are clones. No action. |
| `.mypy_cache` | 184 MB | cloneable, about 0 MB when copied with `cp -c`; 46 s cold rebuild if not | Sharing is correct but thrashes; do not share. Optional: clone-seed. |
| `artifacts/` (tracked) | 391 MB | 394 MB real | Real files written by git checkout. Sparse checkout is NOT safe for tests. |
| `apps/web/node_modules` | 429 MB | 12 of 24 worktrees have a real copy, 12 a symlink | Symlink works for build; a clone (`cp -c`) is ~6 MB and safer. |
| `apps/web/.next` | 41 to 185 MB | real | Per-worktree by design. Do not share. |

## 1. uv: venvs cost almost nothing on APFS

Two fresh venvs per link mode from `uv.lock` (`UV_PROJECT_ENVIRONMENT=<scratch> uv sync --frozen --offline`):

| `UV_LINK_MODE` | venv 1 free-space delta | venv 2 free-space delta | `du` |
|---|---|---|---|
| clone | 7 MB | 7 MB | 748 MB |
| copy | 9 MB | 12 MB | 747 MB |
| hardlink | 11 MB | 7 MB | 747 MB |

Control, copying a finished venv: plain `cp -R` costs 752 MB; `cp -cR` (clonefile) costs 3 MB.

Reading: uv on macOS already clones from `~/.cache/uv` (5.3 GB), and even `copy` mode used
clonefile in this test (only about 10 MB real). So venvs are not the problem; the 832 MB
`du` figure is mostly shared blocks. Caveats: the cost is the ~7 MB of non-cloned bytes
(bytecode, scripts, metadata). Cloned files stay shared only while unmodified, and the
shared blocks live as long as the uv cache or any venv that references them (`uv cache clean`
or `rm -rf` of the cache does not make venvs bigger, it just un-shares nothing, but a venv
made by `python -m venv` + pip, or copied with plain `cp -R`, costs the full size).
The uv cache and the worktrees must be on the same APFS volume (they are).

Recommendation: do NOT add `link-mode` to `pyproject.toml`. It is already the macOS default,
and pinning `clone` in project config would apply to Linux CI too, where it is a worse fit
(CI default is hardlink). If you want it explicit for local shells only, export
`UV_LINK_MODE=clone` in your shell profile. Never create worktree venvs with `cp -R` or
`python -m venv`; use `uv sync --frozen` (or `cp -cR` if copying).

## 2. mypy cache

Cache entries are keyed by module id and store the source path, mtime, size and a content
hash (`mypy/build.py`, `validate_meta`: if mtime or path differ it re-hashes the source and
rewrites the entry). So a shared `MYPY_CACHE_DIR` gives correct results, and it also has no
cross-tree staleness bugs, but two trees with the same module names overwrite each other's
entries. Measured with two real checkouts at different commits (350 vs 285 files), shared
cache, same mypy:

| Run | Time |
|---|---|
| tree A, cold shared cache | 35 s |
| tree A, warm | 0 s |
| tree B, first run on A's cache | 9 s (vs 46 s cold with its own cache) |
| tree B, warm | 1 s |
| tree A again | 6 s (rewrites entries B changed) |

Outputs were identical to own-cache runs (A: 2 errors, B: none). Conclusion: sharing is
safe for correctness and helps a fresh worktree start (9 s vs 46 s), but entries churn
whenever trees differ, and concurrent mypy runs write the same files (mypy writes files via
temp-and-rename, but concurrent churn is untested here). Not recommended as a default.
Cheaper option: seed a new worktree with `cp -cR <main>/.mypy_cache .` (about 0 MB real,
measured -7 MB i.e. noise), after which mypy only re-checks files that differ. Each worktree
then owns its cache. Not applied automatically. (Setting `cache_dir` in `pyproject.toml`
would affect CI and every dev; not proposed.)

## 3. Next.js `.next`

41 to 185 MB per worktree (`integration` is 185 MB). Not shareable: it holds the
production build output and webpack cache keyed to that tree's source, `next start` serves
it directly, and the Playwright config runs `npm run build` before tests. Two worktrees
building into one `.next` would clobber each other, including concurrent e2e runs. It is
gitignored, so leave it per worktree and delete it when the worktree is retired.

## 4. node_modules symlink

Main checkout `apps/web/node_modules` is 429 MB. Of the worktrees with `apps/web/node_modules`,
12 are symlinks and 12 are real directories (about 5 GB of real installs).

- Copy with clone: `cp -cR <main>/apps/web/node_modules apps/web/node_modules` cost 6 and 7 MB real
  on repeat runs (one earlier run read 169 MB, which I attribute to concurrent writes
  on the volume). Plain `cp -R` cost 300 MB. Clone avoids every risk below.
- Symlink risks (reasoned from Node/Next behaviour, not run here): Next/webpack and
  `tsc`/eslint resolve through symlinks fine; Next's Turbopack rejects a `node_modules`
  symlink pointing outside the project root, so `next dev --turbopack` would fail (the repo
  scripts use plain webpack). `npm install`/`npm ci` run inside a worktree writes through the
  symlink into the main checkout's install, so a branch that changes `package.json` or
  `package-lock.json` would silently mutate the shared install for everyone. If a worktree's
  lockfile differs from main's, the symlink is the wrong dependency set. Playwright resolves
  `@playwright/test` through the link; browsers come from `~/Library/Caches/ms-playwright`
  (already shared). If main's `node_modules` is deleted or reinstalled, every symlinked
  worktree breaks.
- Recommendation: symlink is fine for agent worktrees that do not touch the JS lockfile.
  Where a worktree changes dependencies, use the clone copy (`cp -cR`), which is
  independent and about 6 MB.

## 5. Sparse checkout of `artifacts/`

`artifacts/` has 964 tracked files; 371 MB is `artifacts/runs`, 20 MB `analyses`.
Measured, two local clones of the same commit:

| Checkout | Real free-space cost | `du` |
|---|---|---|
| full | 394 MB | 505 MB |
| sparse, excluding `artifacts/runs/` and `artifacts/analyses/` | 23 MB | 134 MB |

Safety, from running `uv run --frozen --offline pytest -m "not slow"` in the sparse clone:
6 failed, 1287 passed, 2 skipped (torch absent in this env, unrelated). Failures:
`tests/t06_demo/test_demo_offline.py::test_published_checksum_failure_withholds_values`,
`tests/w1_g_api/test_agent_review.py` (2 tests), `tests/w1_g_api/test_case_validation.py::test_eligibility_rule_reproduces_r7_per_error_verdicts`,
`tests/x20/test_x20b_selection.py` (2 tests). They read committed files under
`artifacts/analyses/` and `artifacts/runs/` (and `t08_stage2_artifact` skips). Also
`apps/web/e2e/research-errors.spec.ts` reads `artifacts/runs` and `artifacts/analyses`,
and `apps/api/textstyle_api/research.py` serves them. Excluding them breaks the committed
verification and research-page checks, which agents are expected to run.

Verdict: not safe as a default. Safe only for a worktree that will not run those tests
(docs-only or pure frontend tasks) and where sparse checkout is applied before the first
checkout (`git sparse-checkout set --no-cone '/*' '!/artifacts/runs/' '!/artifacts/analyses/'`).
`artifacts/models` and `artifacts/comparisons` (about 2.6 MB) are small and needed by tests,
so keep them. Sparse checkout cannot share blocks; the only way to avoid the 394 MB is to not
check the files out.

## Recommendations

1. Nothing to change for `.venv` (clone is already used; real cost about 7 MB). Verify `du`
   claims with `df`, not `du`.
2. When creating worktrees by hand, use `uv sync --frozen`, never `cp -R`/`python -m venv`.
3. For node_modules: prefer `cp -cR` over symlink when a worktree touches the JS lockfile;
   otherwise the existing symlink is acceptable.
4. Keep `.next` and `.mypy_cache` per worktree; seed `.mypy_cache` with `cp -cR` if wanted.
5. Do not use sparse checkout of `artifacts/` by default; the remaining real cost is the
   394 MB checkout per worktree (about 28 worktrees means about 11 GB), reducible only by
   pruning finished worktrees.
6. No config change was made, so no Python checks were required for this change.

## Limits

Single measurements on a busy volume. Not tested: Turbopack with a symlink, concurrent mypy
runs against one cache, and actual savings across existing worktrees (their sharing state
cannot be read back from APFS).
