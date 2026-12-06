# W3-C / W3-D: research workbench (Wave 9, Phase 1 remainder)

## What was built
- **W3-C backend** (`apps/api/textstyle_api/research.py`, extends the W3-E routes, read-only):
  - `GET /v1/research/runs` now also carries `split`, `n_authors` (distinct), `n_pairs` from
    `eval_population.json` and provenance (`pair_manifest_hash`, `git_sha`, `dirty_tree`) from
    `manifest.json`. Missing → null.
  - `GET /v1/research/comparisons` and `/comparisons/{id}/comparison.json`: the committed paired
    comparisons (`artifacts/comparisons/`), same allowlist/traversal rules as runs.
  - `GET /v1/research/compatibility?a=&b=`: compares `pair_manifest_hash`, `split_manifest_hash`,
    `dataset_source` and the evaluated split; `compatible` only when all are recorded and equal,
    otherwise a warning per field. `config.json` is read for `eval_split` only, never served.
  - `GET /v1/research/score-histograms/{run_id}`: 40-bin raw-score histograms per comparator ×
    messages per side × stratum × label, aggregated on request from the run's
    `predictions.parquet`. Only bin counts, pair counts, distinct-author counts and unscored
    counts leave the API (test asserts no ids or single scores in the body).
  - `pyarrow` and `numpy` added to the API dependencies (already in the lock via the eval package).
- **W3-D frontend** (`apps/web/app/(classic)/research/`, classic layout, header link "Research workbench"):
  - `/research`: run registry (search, category, dataset, split filters; distinct authors and pairs
    with their source file), tick two runs to compare; list of paired comparisons.
  - `/research/run?id=`: provenance drawer (every manifest field), primary metric table
    (TPR@5% with CI, TPR@1% exploratory, ROC-AUC, PR-AUC, base rate, authors, pairs), slice
    explorer (size × stratum, any metric/comparator, insufficient cells "unavailable"), ROC zoomed
    to FPR 0–5% plus full ROC, precision–recall with the base-rate line, score histograms by
    stratum, fusion decision counts per size when `fusion.json` exists.
  - `/research/compare?a=&b=`: compatibility verdict and field table, primary metric side by side
    (no difference computed), and the committed paired comparisons that read either run.
  - `/research/compare?cmp=`: paired A − B differences with CI, authors, pairs and the file's verdict.
  - Every number is a `data-source` span naming its file (and record index).
- Tests: 8 new API tests (synthetic tree); `e2e/research-workbench.spec.ts` (6 tests) against the
  real committed files (compatibility derived from real manifests; histogram stub uses synthetic
  counts, labelled in the spec). Workspace header expectation updated for the new link.

## Decisions
- Side-by-side runs show no delta: a model claim needs a paired bootstrap on the same pairs
  (rule 8), so the compare page points to committed comparisons instead of subtracting numbers.
- Histograms are computed on request rather than written into run directories (runs are immutable).
- Curves and histograms load only on a click (curves.json can be tens of MB).

## Known limits
- Reliability diagrams and risk–coverage curves: run artifacts record no reliability bins or
  per-pair calibrated scores, so they are not shown (the fusion table gives decision counts).
- Runs without `eval_population.json` (the W3-A fusion runs) show sizes as "unavailable" in the registry.
- Histogram bins span each comparator's min–max in that run; panels are not comparable across runs.
- Visual design follows the existing classic/W3-E pages; not yet shown to the owner.

## Owner decision (2026-12-06)
The workbench look is approved as built.
