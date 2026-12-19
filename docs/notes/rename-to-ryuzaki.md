# rename-to-ryuzaki: internal `textstyle` identifiers renamed to `ryuzaki`

Owner request (2026-12): "its ryuzaki now, eventually replace all that". Follows
docs/backlog/rename-identifiers.md, except where noted below.

## What was built
- `scripts/rename_to_ryuzaki.py`: a deterministic, re-runnable rename. It does everything in
  this change. Nothing was renamed by hand. A second run on the renamed tree changes nothing
  (`--dry-run` reports `rewrote 0 files`).
  1. `git mv` of the five packages: `textstyle_core`, `textstyle_eval`, `textstyle_api`,
     `textstyle_workers` and `textstyle_cdk` become `ryuzaki_*`.
  2. A case-sensitive text rewrite of tracked files: `textstyle` → `ryuzaki` and `TEXTSTYLE` →
     `RYUZAKI`. This covers imports, the `ryuzaki-*` distribution names, the uv workspace
     sources, the mypy override module list, ruff per-file paths, Docker (paths, `--package`,
     the container user `ryuzaki`, still uid 10001), compose, the CDK stack, the npm package name
     `ryuzaki-web`, logger names, docs, notes, tests and e2e specs.
  3. The compatibility layer, written from templates in the script (see below).
  4. Post steps: `uv lock`, `uv sync --frozen`, ruff import sort and format of the rewritten
     Python files, `python -m ryuzaki_api.openapi_export` and `npm run gen:api`.
  It stages every path explicitly and never uses `git add -A`.
- Counts for this run: 287 renames, 397 modified files and 7 added files (693 paths). The
  rewrite pass changed 1,968 occurrences in 545 files.
- `uv.lock` was regenerated on purpose because the distribution names changed. The diff only
  renames packages and re-sorts them. The multiset of lock lines, after mapping the old names to
  the new ones, is identical, so no dependency version moved. `uv sync --locked` passes.
- `tests/test_rename_compat.py` checks the following:
  - Old-path pickles resolve to the renamed classes, as the same objects.
  - `textstyle_core.X`, `textstyle_eval.X` and `textstyle_api.X` are the same module objects as
    the renamed ones.
  - The deployed `data/models/profile-luar-bac18e3a.pkl` loads, with every project class from
    `ryuzaki_*`. This part is skipped where `data/` is absent. It ran and passed locally.
  - The committed experiment config paths resolve.
  - The committed profile metadata still reads, and the kept version strings are unchanged.
  - TEXTSTYLE_* migrates to RYUZAKI_* and the log names variables but never their values.

## Kept on purpose (and why)
- **artifacts/ and experiments/ are not touched.** Committed run outputs, manifests and
  checksums stay byte-identical (CLAUDE.md rule 3). Codex's research is read-only.
- **`PARSER_VERSION` stays `textstyle-core-ingest-<rev>+<tokenizer>`.** It is recorded in every
  saved case, manifest and run (`preproc_revision`). Changing it only to rename would make
  every saved reference look like a different parser and invalidate it. The backlog's step 3
  ("bump to `ryuzaki-core-ingest-*`") is deliberately NOT done. Bump it only together with a
  real ingest change.
- **`UNPINNED_BUILD_PREFIX` stays `"textstyle-api "`.** Saved manifests record unpinned builds
  as `textstyle-api 0.1.0`, and `build_is_pinned` tests for this prefix. With a new prefix,
  every old unpinned manifest would be misread as a pinned build.
- **`MetricRecord.defined_at` values stay `textstyle_eval.metrics.*@<version>`.** They are
  stored in every committed `metrics.json`, and `verify_run` compares the recomputed records
  byte for byte. With them kept, `scripts/verify_artifacts.py` still returns OK for committed
  runs that have local predictions. Two such runs were checked after the rename.
- **History stays as written:** docs/LOG.md, the TASKS.md line that names this work, and
  docs/backlog/rename-identifiers.md, which gained a status line only. The capitalised
  historical spellings `TextStyle`/`Textstyle` in docs are left alone.
- **Committed `.pyc` files under `scripts/__pycache__/`** are binary and are skipped. They are
  stale build output and need a separate clean-up.

## Compatibility layer (deprecated, for one release)
- `ryuzaki_core/_legacy.py` provides two things:
  - A `sys.meta_path` alias finder. `textstyle_core.X`, `textstyle_eval.X` and
    `textstyle_api.X` resolve to the existing `ryuzaki_*.X` modules, as the same objects, with
    the real `__spec__` restored. So pickled profiles and gates (`textstyle_core.calibration`,
    `.decision`, `.fusion`, `.quality.register`, `textstyle_eval.fusion_run`) load into the
    current classes.
  - `migrate_legacy_env()`, run when `ryuzaki_core` is imported. Each `TEXTSTYLE_X` moves to
    `RYUZAKI_X`. An explicit `RYUZAKI_X` wins. The old name is removed so child processes, and
    the offline guards that clear `RYUZAKI_*`, see one name only. A warning names the variable,
    never its value.
- The alias packages `packages/core/textstyle_core`, `packages/eval/textstyle_eval` and
  `apps/api/textstyle_api` each hold only an `__init__.py`. It installs the finder, emits a
  `DeprecationWarning` and aliases itself to the new package. They ship in the same wheels.
  `textstyle_api` is included because read-only `experiments/` code imports it. Workers and
  CDK have no persisted or external references, so they have no alias.
- `packages/eval/textstyle_eval/datasets/configs` is a symlink to the renamed configs
  directory. The committed experiment configs and run records name
  `packages/eval/textstyle_eval/datasets/configs/*.yaml` (155 references), and they still
  resolve.
- Remove all of this at the next profile rebuild, as the backlog plans, once no saved
  pickle names the old modules.

## Session cookie
The cookie `textstyle_session` is now `ryuzaki_session`. A browser that still holds the old
cookie is issued a new session on its next call. Sessions and comparison jobs are in memory and
per session. A deploy restarts the API and drops them anyway, so the only effect is that a job
started before the deploy is not visible afterwards. Saved cases are on disk and not keyed by
session, so they are unaffected.

## Re-running after PR #68 merges
Run in a fresh worktree, because stale `__pycache__` folders left in `ryuzaki_*` dirs would block
`git mv`:

    git fetch origin
    git worktree add -B rename-to-ryuzaki ../ryuzaki-rename origin/main && cd ../ryuzaki-rename
    git checkout origin/rename-to-ryuzaki -- scripts/rename_to_ryuzaki.py \
        tests/test_rename_compat.py docs/notes/rename-to-ryuzaki.md \
        docs/backlog/rename-identifiers.md
    python3 scripts/rename_to_ryuzaki.py        # stdlib only until its uv/npm post steps
    git add -- scripts/rename_to_ryuzaki.py tests/test_rename_compat.py \
        docs/notes/rename-to-ryuzaki.md docs/backlog/rename-identifiers.md
    git commit -m "Rename internal textstyle identifiers to ryuzaki"
    git push --force-with-lease origin rename-to-ryuzaki

Run `python3 scripts/rename_to_ryuzaki.py --dry-run` first to see the counts. Any new file that
mentions `textstyle` is renamed the same way. A new recorded value that must keep the old
spelling needs an entry in `KEEP_PATTERNS`.

## Known limits
- The slow test `tests/w1_g_api/test_build_profile_default.py` rebuilds the profile and
  compares its bytes with the deployed pickle. A rebuild now pickles `ryuzaki_*` module paths,
  so the bytes and hash differ even though the content is the same. This is expected until the
  next profile rebuild and freeze records a new hash. The test only runs where the local inputs
  exist.
- Shell profiles, `.env` files or deploy configs that still export `TEXTSTYLE_*` keep working
  through the Python fallback. Compose interpolation (`${RYUZAKI_BUILD_COMMIT}`) happens on the
  host and has no fallback, so rename the variable there.
- `uvicorn textstyle_api.main:app` still works through the alias. Use
  `ryuzaki_api.main:app`.
