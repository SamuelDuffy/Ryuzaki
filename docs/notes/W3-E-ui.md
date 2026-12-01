# W3-E UI: error explorer (Wave 9, Phase 1 remainder)

## What was built
- **API** `apps/api/textstyle_api/research.py`, mounted in `create_app` (`artifacts_dir`
  injectable; env `TEXTSTYLE_ARTIFACTS_DIR`, default `<repo>/artifacts`). Read-only:
  - `GET /v1/research/runs`: run directories under `artifacts/runs/`, the allowlisted files
    each one has, and four manifest strings (experiment id, category, dataset, generated at).
  - `GET /v1/research/analyses`: directories under `artifacts/analyses/` with `report.json`.
  - `GET /v1/research/runs/{run_id}/{filename}` and `/analyses/{id}/{filename}`: the file
    unchanged. Allowlist: `manifest, metrics, slices, curves, fusion, eval_population, timings`
    `.json` for runs and `report.json` for analyses. Anything else is 404.
  - Traversal safety: the id has to match a directory name actually listed in the tree (not a
    path joined from user input). Symlinked directories and files are refused. The resolved
    path also has to sit inside `artifacts/<kind>`. Error bodies are the standard
    `ErrorResponse` and never echo the path.
- **Web** `apps/web/app/(classic)/research/errors/` (route `/research/errors`) and
  `apps/web/lib/research.ts`. The page uses the classic layout and is linked from the classic
  header only, not from the case workspace. It shows:
  - Run picker (kept in `?run=`). By default it opens the reference run of the first W3-E
    analysis, plus the run's manifest facts.
  - Primary metric: TPR at FPR ≤ 5% on `mps=all|neg=negative_same_topic` for each comparator,
    with the 1% figure marked exploratory. Each has a CI, distinct authors, pairs, status, score
    semantics, threshold source and CI method, all copied from the record.
  - Slice table: messages per side (rows) × negative stratum (columns), for any metric and
    comparator. Each cell gives the value, CI, authors and negative pairs (from slices.json).
  - ROC for the primary slice, loaded from curves.json only when asked (the file is up to 39 MB).
  - W3-E findings for every `artifacts/analyses/w3e_failures-*/report.json`:
    - decisions by true label;
    - false-SUPPORTS counts and strata against the stratum base;
    - errors by size condition;
    - a descriptor medians/q75 table (errors vs correctly decided pairs);
    - Spearman with the LR.

    A button opens the reference run.
- Every number is a `<span data-source title="Source: artifacts/...json · records[i]">`, and
  each panel ends with a visible "Source:" footnote. A missing or non-`ok` value renders as
  "unavailable", and its tooltip gives the file's warning. The page computes no derived rates.

## Decisions
- `predictions.parquet` is never served. I checked the schemas of all 82 local prediction
  files in the main checkout (schema only, no rows): comparator, pair_id, split, stratum,
  difficulty, messages_per_side, label, author_a/b ids, raw_score, score, score_semantics and
  questioned_size. There is no text column. The per-pair author ids are still excluded from
  the allowlist.
- `config.json` and `checksums.sha256` are excluded: the page doesn't need them.
- 41 runs record no primary of their own (`primary.note`: "oracle-threshold … deployable
  results are in fusion.json"). For those the page reads the same predeclared slice and shows
  the note and the record's `threshold_source` (oracle), so these figures are not presented as
  deployable.
- The e2e spec stubs the API with the **real committed files** read from `artifacts/`, so its
  assertions (for example 0.890, records[10], 188) exist in those files.
- The classic header gained a third link, so the workspace-mock e2e expectation now lists it.

## Known limits
- `fusion.json` (deployable decision counts per size) is served but not displayed yet.
- No authentication, the same as the rest of the local API. It serves committed aggregate files only.
- Descriptor side labels ("A (known)", "B (questioned)") follow `scripts/w3e_failures.py`
  `_describe(a, b)`.
- Full pytest: 4 real-model encoder tests fail here because torch is not installed in this
  environment (no GPU/ML deps). They are unrelated to this change.
