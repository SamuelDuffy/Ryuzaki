# Rename internal identifiers textstyle → ryuzaki (deferred)

Status: DONE 2026-12 by scripts/rename_to_ryuzaki.py (docs/notes/rename-to-ryuzaki.md). That note
records where it departs from this plan: `PARSER_VERSION` is kept, and alias packages keep the
old pickles loading. The text below describes the state before the rename.

## Still named textstyle
- Python packages and distributions: `textstyle_core`, `textstyle_eval`, `textstyle_api`,
  `textstyle_workers`, `textstyle_cdk`; `textstyle-*` in the pyproject files and `uv.lock`.
- Settings `TEXTSTYLE_*`, the `textstyle_session` cookie, the Docker user, and the npm package
  name `textstyle-web`.
- `PARSER_VERSION` strings such as `textstyle-core-ingest-1`.

## Why not now
- The deployed profile `data/models/profile-luar-2c424d74.pkl` is a pickle that refers to
  `textstyle_core.*` / `textstyle_eval.*` module paths. A rename makes it fail to load, which
  would take down the sealed-tested profile.
- Committed run manifests under `artifacts/` record `textstyle-core` parser versions. They must
  stay as they are: they are checksummed history (CLAUDE.md rule 3).

## When it becomes safe
At the next profile rebuild and freeze (for example W6, when email gets more calibration
authors), because the profile is rebuilt anyway. Do it as its own branch:
1. Stop the bundle depending on module paths: save the policy parameters as plain data
   (JSON/npz) and rebuild the objects on load. Alternatively, keep a `textstyle_core` alias
   module that only re-exports the new names, for loading old bundles.
2. Rename the packages, imports, settings (accept the old `TEXTSTYLE_*` names with a
   deprecation warning for one release) and the cookie.
3. Bump `PARSER_VERSION` to a `ryuzaki-core-ingest-*` string. Note in the log that the
   preprocessing itself is unchanged, so earlier runs stay comparable.
4. Rebuild the profile. Check that the API reproduces the validated LRs exactly (the acceptance
   check), then run `make check` and the e2e tests.
5. Never rewrite `artifacts/`.
