# W2-A — Benchmark runner + artifact writer

## Built
- `textstyle_eval.runner`:
  - `RunConfig` (YAML): run name and category, dataset config, eval split, comparators
    (E-ids with kind char_ngram | stylometry | luar | star | mock), max FPRs, bootstrap.
  - `run_benchmark()`: builds the dataset through the W1-F adapter, which splits authors and
    samples pairs within splits. It fits comparators on TRAIN messages only, scores every
    eval-split pair, and writes `artifacts/runs/<run_id>/`.
- `textstyle_eval.artifacts`:
  - `compute_all()`: the single source of metrics, curves and slices. Both the runner and
    the verifier call it.
  - Checksums, and `verify_run()`.
- Run directory (outline 22A.1):
  - `manifest.json`: RunManifest. Git SHA and dirty flag, dataset, split and pair hashes,
    rights decision, seed, author counts, preproc/feature/encoder revisions, `uv.lock` hash.
  - `config.json`
  - `predictions.parquet`: local/restricted, gitignored. Pair IDs, strata, label, author
    IDs hashed with the pair-manifest hash as salt, raw and oriented scores, semantics.
  - `metrics.json`: MetricRecords per comparator × slice, plus the predeclared primary.
  - `curves.json`: ROC and PR.
  - `slices.json`: pairs, positives, negatives, distinct authors, unscored pairs.
  - `eval_population.json`: including the sampler's shortfalls.
  - `timings.json`: p50/p95 per pair, cache hits.
  - `checksums.sha256`
- `scripts/run_benchmark.py <config>` runs and then verifies.
  `scripts/verify_artifacts.py <run_dir>...` re-checks checksums, the schema, that no test
  rows appear outside SEALED_TEST, and that every metric/curve/slice recomputes from
  predictions.
- Embedding cache (`runner/cache.py`): keyed by encoder name, revision and a hash of the
  window content. Stored in `data/cache/embeddings/` (gitignored), vectors only.
- Make targets: `make test-slow`, `make bench-smoke`, `make verify`.

## Decisions
- **Run IDs and immutability:** `run_id = <run_name>-<config hash 8>-<pair manifest hash 8>`.
  Re-running the same config into the same artifacts root refuses (runs are immutable).
  Metrics, curves, slices and predictions are byte-identical across reruns (tested).
- **Split guard:** `eval_split: test` is only allowed with `run_category: SEALED_TEST`, and
  vice versa (rule 2).
- **Score orientation:** distance scores are negated into `score` so higher always means
  "more likely same author". `raw_score` keeps the original value and its semantics.
- **Unscored pairs:** pairs with `raw_score=None` (e.g. no windows) are excluded from metrics.
  They are counted in `slices.json` and flagged as a warning on each record.
- **Slices:**
  - Message-count values: `mps ∈ {all, 3, 10, ...}`.
  - Negative types: `neg ∈ {all, negative_same_topic, negative_random, negative_length_matched}`.
  - Every slice keeps all positives of its message count.
- **Primary metric:** `tpr_at_fpr_0p05` on `neg=negative_same_topic`. ROC-AUC and TPR@5% carry
  author-grouped bootstrap CIs. Thresholds are oracle thresholds on the evaluated split
  (stated in the manifest). No deployable threshold exists until W3-A.
- **Run categories:** the synthetic smoke run is `DEMO_FIXTURE` (outline 22A.3).

## Tests (`tests/w2_a_runner/`)
- 11 fast tests:
  - layout and verification
  - manifest provenance
  - val-only predictions, with hashed authors and equality preserved
  - distance orientation
  - no fixture text in any artifact
  - insufficient results never carry numbers
  - a tampered metric fails, both by checksum and, after re-checksumming, by recomputation
  - deterministic rerun and immutability
  - test-split guard
  - the committed config loads
  - the embedding cache hits, persists and invalidates on content change
- 1 slow test: LUAR and STAR end to end through the runner, then verified. The second run
  hits the cache with identical predictions.

## Known limits
- No same-conversation negative stratum yet (wegmann2022.md §1). That is a W1-F sampler
  addition for W2-B.
- The dataset is rebuilt in memory on every run. That's fine for synthetic and small
  subreddit sets, but there's no streaming.
- Latency includes windowing and is host-dependent, so `timings.json` is checksummed but
  not recomputed.
- `artifacts/registry/runs.jsonl` is not written (left to W3-C).
