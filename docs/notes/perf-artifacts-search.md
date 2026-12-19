# perf-artifacts-search: manifest, artifact table and search at 100k artifacts

Problem (RP12, `docs/notes/RP12.md`): at 100k artifacts the first artifact page and a quoted-phrase
search were seconds per request, and a 100-row page cost about as much as the whole scope. Back
end only. No change to product behaviour, the UI or the OpenAPI.

## Profile (cProfile on the RP12 workload, handlers called directly, warm)

At 100k rows (7 message exhibits, 3 device logs, images, unsupported files), every request did
work proportional to the whole case:

- **Artifact table.** It rebuilt every `ArtifactRow` on every request:
  - 100k `artifact_id()` digests (`json.dumps` + sha256): about 2.6 s under the profiler;
  - pydantic construction of every row, plus `_field_split`;
  - a full re-read of every device log (`read_device_log` / `native_seconds`): about 1.4 s;
  - a sort of the whole scope, and facets, coverage and `coverage_counts` over the whole scope.
- **Manifest.** It used the uncached `_load`, so every request ran the full parse of every
  message exhibit: the mapping check (`field_mapping.inspect`), eligibility `classify`, and
  `project_events`.
- **Search.**
  - `_admitted_rows` rebuilt and sorted the whole table.
  - Verification called the index producer for each source that had a candidate. That ran the
    full `_load` per message exhibit and built a `Doc` (with its artifact-id digest) for every
    record cell.
  - Each candidate then did a linear scan of its source's docs.
  - At 100k: 11.3 of 16.5 s in verification and 5.4 s in `_admitted_rows`.
- The super-linear growth from 10k to 100k comes from per-object costs rising with heap size:
  `iterencode` went from 8 to 19 µs per call between the 20k and 100k profiles. That fits
  garbage-collection pressure from allocating several hundred thousand objects per request.
  This is a reading of the profile, not a separate measurement.

## What changed

New module `apps/api/textstyle_api/artifact_cache.py`. It holds two bounded LRU caches per case
store (one per app, like the Phase 02 projection cache), process memory only, metadata only.

1. **Per exhibit revision.**
   - **Non-message exhibits.** `read_artifact_exhibit` keeps a readable or unsupported read per
     exact revision: case, exhibit, file SHA-256, parse revision, reader, media type and size.
     Every hit first re-reads the kept bytes and checks their hash (`kept_bytes_problem`). On a
     mismatch the entry is dropped and the exhibit is read in full again, so the state reported
     (`source_missing`, `source_changed`, `source_inaccessible`, ...) is the uncached one.
   - **Message exhibits.** The manifest now uses the projection cache (`_cached_load`), which has
     its own hash re-check.
   - **Rows.** The table rows of an exhibit and the manifest entry of a message exhibit are
     derived values. Each is tied to the identity of the hash-checked object it came from (the
     projected events tuple or the cached read), so it is rebuilt whenever that object is.
2. **Per scope.** `scope_rows` keeps the sorted rows of one `ArtifactScope` (`based`, plus
   `in_scope` with kinds applied). Facets, coverage, `message_coverage` and the position index
   are computed on first use.
   - **Key:** snapshot id, scope digest, search run id and the source-availability token. All
     of these are computed fresh on every request, after the hash checks. A changed exhibit
     changes the snapshot; an exhibit that becomes unreadable changes the availability token.
     Either way the entry is never reused.
   - **Review state** is not in the key. With a review filter, the filtered rows, facets and
     coverage are computed per request from the cached rows.
   - **Review facets** walk only the scope rows that have a review record, in table order.
     Every other row is counted as unreviewed. The totals still cover the whole scope.
3. **Search.**
   - `_admitted_rows` uses the table's cached scope.
   - Verification reads each source once and builds only its in-scope candidate units:
     - **Messages:** projection cache, plus `parse_upload` of the hash-checked bytes when the
       projection came from the cache. The mapping check already passed for those exact bytes
       and mapping, and it is a pure function of them.
     - **Records:** one CSV pass. The record's artifact id is recomputed and must match.
   - Candidates are looked up in a dict, not by a linear scan.
   - The index stays contentless, and the text is never cached. It is read from the kept
     bytes on each run, as before.
4. Smaller fixes:
   - `_load_exhibits` builds the account set only when the scope filters on accounts.
   - `bench_mixed_evidence.py` records the host load average (1/5/15 min) at start and end in
     `bench_manifest.json`.

Guarantees kept:

- **Binding.** Snapshot binding, revision checks, cursor encoding and cursor/availability
  checks are unchanged.
- **Totals.** Facet totals still cover the whole scope.
- **No text in caches.** A test walks every object reachable from both caches and finds neither
  the planted phrase nor the planted contact value.
- **Identical bytes.** Responses are byte-identical (see Tests).

## Tests

`tests/w1_g_api/test_artifact_cache.py` (fast):

- **Warm equals cold.** Warm answers equal cold answers byte for byte. The Harbour Dispatch
  fixture and a seeded 2,000-row workload, both with review states and tags, are queried with:
  - manifest;
  - artifact pages with every filter (kinds, has/lacks, undated, range, exhibits, accounts,
    review state, bookmark, tag), walked by cursor;
  - search with three scopes, and the table filtered by a search run;
  - timeline.

  "Cold" means a fresh app per request, which is the uncached code path. The warm app is filled
  in reverse order and then asked twice. The only differences allowed are the `request_id` of
  the two error answers.
- **Changed sources.** A rewritten message exhibit, a rewritten device log and a deleted image
  on a warm app give the same answers as a cold app (`source_changed` / `source_missing`), and
  an earlier cursor gets 409 `snapshot_changed`. With the hash re-check disabled, two of the
  three cases fail. The message case is covered by the projection cache's own check.
- **Review changes** show on a warm table.
- **No text** is held in the caches.

Before/after check against the code before this change: a one-off script captured 288 responses
(the same request families, cold and warm, on two cases) from `origin/main` 52e42d5 and from
this branch on copies of the same stored cases. All 288 are identical; the 4 error bodies differ
only in `request_id`. The response sizes in the two benchmark runs below also match route by
route.

Full `pytest -m "not slow"`: 2004 passed, 2 skipped. ruff, ruff format and mypy are clean. The
OpenAPI export is unchanged.

## Results (from the committed runs; all generator checks passed in both)

The machine is shared with the other lanes and was not quiet. Load averages are recorded in each
`bench_manifest.json`:

- after: 1-minute load 4.10 at start, 5.38 at end;
- before: 4.03 at start, 2.29 at end;
- both on 10 CPUs.

Both runs: 5 cold and 20 warm requests per route, seed 12, in process (TestClient).

- **Before:** `artifacts/runs/mixed_bench-20261219T172705Z`, run on `origin/main` 52e42d5 with
  this branch's benchmark script copied in (only the load-average fields differ from that
  commit's script).
- **After:** `artifacts/runs/mixed_bench-20261219T172042Z`, run on commit 353f566.

Warm p50 / p95 ms, before -> after:

| route | 10k before | 10k after | 100k before | 100k after |
|---|---|---|---|---|
| manifest | 218.6 / 245.4 | 4.4 / 5.0 | 2379.3 / 2807.6 | 17.0 / 25.3 |
| artifacts first page | 240.9 / 265.4 | 5.3 / 6.0 | 3678.9 / 6046.2 | 16.5 / 18.7 |
| artifacts kind=record | 236.7 / 248.0 | 5.2 / 6.3 | 2779.1 / 3355.1 | 14.9 / 16.3 |
| artifacts second page | 243.9 / 274.4 | 5.7 / 6.6 | 2975.3 / 3859.7 | 17.8 / 19.9 |
| search, quoted planted phrase | 550.6 / 639.0 | 45.7 / 51.1 | 5648.3 / 7116.5 | 456.7 / 488.1 |
| timeline (day) | 8.5 / 11.1 | 14.5 / 16.8 | 104.4 / 112.2 | 157.0 / 174.4 |
| timeline records page | 6.5 / 7.5 | 11.2 / 12.6 | 65.4 / 69.2 | 179.9 / 230.3 |

**Proposed budgets at 100k (warm p95):**

- first artifact page: **within**, 18.71 ms against 500 ms (was 6046.2);
- quoted-phrase search: **within**, 488.05 ms against 750 ms (was 7116.53).

**Memory:**

- The tracemalloc peak of one warm table request went from 304.5 MiB to 1.3 MiB at 100k.
- For search it went from 420.8 MiB to 11.4 MiB.
- Process peak RSS after the last route is higher with the caches held: 1726 MiB against
  1551 MiB.

## Known limits

- **Cold requests are not faster.** The first request after an app starts, or after the case
  changes, still projects, reads and sorts everything, plus filling the caches. Cold p95 at 100k
  was higher in the after run (first page 11608.5 ms against 6172.8 ms). These cold numbers come
  from different load windows; separating cache-fill cost from load needs a quiet host. A
  persistent, on-disk row index would be the next step and is out of scope here.
- **The timeline got slower warm.** Its code is unchanged, but its warm numbers were worse in
  the after run (100k p95 174.4 against 112.2 ms). One explanation is that the larger retained
  heap makes garbage collection costlier. The load windows also differ. Not investigated
  further.
- **Search still parses message sources.** Search re-parses the message exhibits that hold a
  candidate (`parse_upload`, linear in their size), because the text is never cached and the
  index is contentless. That is most of the remaining ~460 ms at 100k. A query that hits every
  source pays this in full.
- **Cache size limits.** The exhibit cache holds 400k row-weights, and the scope cache holds
  800k row references (about eight 100k-row scopes). Two 100k cases used alternately will
  evict each other.
- **Unchanged routes.** `POST /search/context` still reads its hit's source in full; it is not
  on the benchmark. The audited view routes are also unchanged.
- **Not measured.** Latency is in process (no network or browser), on a shared, loaded host.
  These numbers are not release limits.
