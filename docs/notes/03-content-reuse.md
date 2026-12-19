# 03 Text reuse explorer, handoffs 1 and 2: retrieval, verification, benchmark and case route

Roadmap: [docs/roadmap/03-content-reuse.md](../roadmap/03-content-reuse.md), implementation
handoffs 1 and 2 (back end only). Built on `1c844b0` (main). The Reuse view, paired
drilldown UI, Playwright and accessibility work are handoff 3 and are not part of this change.

## What was built

- **Versioned views** (`packages/core/textstyle_core/reuse/text.py`).
  - Tokens (`unicode-nonspace-runs-v1`) are maximal runs of non-whitespace code points. Each
    token records its half-open code-point interval in the display text.
  - Normalized view (`nfc-casefold-nfc-wscollapse-v1`): each token is NFC-normalized,
    case-folded and NFC-normalized again. Whitespace runs collapse to single spaces.
    Punctuation, digits, URLs, diacritics and emoji are kept.
  - Spans are token-aligned, so `[i, j)` maps to `[starts[i], ends[j-1])` and reproduces the
    exact displayed substring. Positions inside a folded token are never projected, because
    folding can change length (`ß` becomes `ss`).
  - `utf16_offset` converts code points to UTF-16 units for the web, where an astral code
    point counts twice.
- **Retrieval and verification** (`reuse/retrieve.py`, `reuse/align.py`, `find_reuse`). It
  takes display texts and returns indices and token spans only.
  1. **Floor:** messages under 8 tokens are not indexed. They are counted as `n_below_floor`,
     separately from misses.
  2. **Whole messages:** messages are grouped by the SHA-256 of the normalized view. Equality
     is re-checked on the strings after lookup. A pair is `exact` if the display texts are
     equal, `normalized` otherwise.
  3. **Seeds:** an inverted index of 4-token normalized shingles within each message.
     - Shingles are expanded rarest first.
     - A shingle found in more than `posting_cap` (64) messages is high-frequency: its
       postings are skipped and counted, and recall is marked partial.
     - A seed-pair budget (2,000,000) stops expansion and is reported when hit.
  4. **Verification:**
     - Seeds of one message pair are clustered by diagonal and position. Each cluster is
       aligned by a banded Smith-Waterman in a window around it (match +1, edit −penalty;
       ties break deterministically).
     - Policy: a near copy needs ≥12 aligned tokens on each side and ≤20% token edits
       relative to the longer span. Edits are the exact bounded Levenshtein distance of the
       chosen spans.
     - Otherwise the longest matched run must reach the 8-token floor; it is then classed
       `exact` or `normalized` by display equality.
     - Overlapping hits are deduplicated: longer span first, then fewer edits, then source
       order.
  5. **Groups and templates:**
     - Zero-edit passages are grouped by their normalized tokens. Whole-message groups are
       kept separate.
     - A group with ≥10 occurrences is a likely template (`repeated_passage`).
     - Maximal runs of high-frequency shingles are grouped too. These are templates by
       construction (`high_frequency_shingles`, `pairs_enumerated=false`). A passage in
       hundreds of messages therefore stays recoverable although its pairs were never
       expanded.
  - "Find matches for this message" is the `anchor` argument.
- **Contracts** (`packages/core/textstyle_core/schemas/reuse.py`, new; nothing in Phase 01
  or 02 was changed):
  - `ReuseResult` is an `AnalysisResult` (`text_reuse`, `algorithmic_candidate`) whose payload
    is `ReusePayload`. That payload holds the config, filters, work counters, `groups`,
    `pairs`, totals and `truncated`.
  - `ReusePair` (left before right in source order) holds the class, extent, both
    `ReuseOccurrence`s (ref, account ref, timestamp, `ReuseSpan` with token, code-point and
    UTF-16 bounds), the edit count, longest exact run, template flag, group id and
    `first_observed`.
  - `ReuseFirstObserved` uses explicit times only: `single` / `tied` / `none`, plus separate
    explicit, assumed and undated counts.
  - Validators enforce that only near copies have edits, that a non-`ready` status gives
    reasons, and that every message is either indexed or below the floor.
- **API** (`apps/api/textstyle_api/reuse.py`; wire type `CaseReuseResponse` in
  `transport.py`):
  - `GET /v1/cases/{id}/reuse` takes `file_id`*, `account_ref`*, `start`/`end`, `undated`,
    `match_class`*, `templates` (`include`/`exclude`/`only`), `anchor_file_id` +
    `anchor_row_index` and `snapshot_id`.
    - The scope, snapshot binding and error envelope are the Phase 01 ones (`resolve_scope`,
      `load_scope`).
    - It sends `no-store`.
    - New errors: 400 `invalid_anchor`, 422 `anchor_not_in_scope`.
  - Text is read from the case's own bytes inside the request, matched in memory and dropped.
    - The response carries refs and spans only.
    - Snippets come only through the existing audited message-view route, and the spans index
      exactly that `parsed` view.
    - Nothing is stored or cached, and the route writes nothing.
  - Status:
    - `partial` when a source is unavailable or recall is partial (with reasons).
    - `insufficient` when fewer than two messages are indexed.
  - Lists are capped at 500 pairs, 200 groups and 500 occurrences per group, with totals and
    `truncated`.
  - When an email exhibit is in scope, `view_notes` carries
    `email_quotes_and_signatures_trimmed`.
- **Benchmark** (`packages/eval/textstyle_eval/reuse_bench.py`, driver
  `scripts/bench_reuse.py`). Everything is generated from seeds: syllable pseudo-words,
  function words, and multilingual and Unicode tokens.
  - **Families:** an original passage of 8–40 tokens plus 1–3 copies. Each copy has one edit
    kind:
    - `exact`, `format` (case and whitespace), `unicode` (ß→SS, NFD→NFC, a glued emoji kept on
      both sides);
    - `replace1`, `insert2`, `delete1`, `mixed3`;
    - `heavy` (≈35% edits), `reorder` (halves swapped).
    - Copies are embedded in unrelated host text, and edits can fall on the passage edges.
  - **Controls:** same-topic text, a 6-token greeting, a 6-token signature, and common phrases.
  - **Template fixture:** a 14-token disclaimer in 200 messages.
  - **Truth:** code-point `[start, end)` pairs in the display text, before normalization.
  - **Splits:** calibration seeds 101–104 (template seed 105) and held-out seeds 201–204
    (template seed 205). Families exist in one fixture only. A test checks that no family
    id or original passage is shared across splits.

## Decisions (owner to confirm)

1. **Spans index the `parsed` view returned by message-view.** The pair is pinned by the
   `MessageRef`'s file hash and parse revision. No `view_sha256` is returned: an unaudited
   hash of a short message would let a guessed text be confirmed.
2. **The class is `algorithmic_candidate`, not `observed_fact`.** Each listed match is
   verified, but the result set comes from a bounded search.
3. **Whole-message and passage matching share one floor (8 tokens).** Short identical
   messages ("ok thanks") are counted as below the floor, never listed.
4. **The template threshold is 10 occurrences, and the posting cap is 64 messages.** A
   high-frequency template's pairs are implied (`pairs_enumerated=false`), not listed one by
   one. Its edge count is not in `n_pairs`.
5. **The first observation uses explicit times only.** Assumed (zoneless) and undated
   occurrences are counted separately. Equal earliest explicit times are `tied`. The result
   claims nothing about authorship or direction.
6. **Nothing is cached.** Text-derived indexes would outlive the request, and the roadmap asks
   that no extra text be retained. The cost is a re-parse and re-index on every request (see
   timings).
7. **Near-copy is enabled.** It passed the held-out gate (below). `ReuseParams.near_copy`
   remains the flag, and it is recorded as `config.near_copy_enabled`.
8. **The operating point is frozen.** The calibration grid covered mismatch penalty {1, 2},
   band {2, 4, 8} and margin {4, 8, 16}, with a predeclared rule:
   - keep only points with precision ≥ 0.95 and candidate recall ≥ 0.95;
   - then take the highest recall, then the highest IoU share, then the fewest alignment
     cells, then the smallest settings.

   It selected penalty 1, band 2, margin 16. These are now the `ReuseParams` defaults. A test
   checks that the defaults equal `operating_point.json`. The held-out script refuses to run
   if they differ.

## Measured results (synthetic; every number is from a file cited)

Calibration: `artifacts/runs/reuse_calibration-bfb3b51e/`. Inputs: 460 messages, 108
families, 90 bootstrap units.
- Grid in `grid.json`, operating point in `operating_point.json`.
- At the operating point (`metrics.json`):
  - pair precision 290/290;
  - pair recall 237/237;
  - span-IoU share 235/237;
  - candidate recall 237/237;
  - the exact oracle is equal.
- With penalty 2, recall falls to 0.979–0.987.

**Held-out** (`artifacts/runs/reuse_heldout-6e75262c/`). Inputs: 443 messages, 108 families,
90 family-grouped bootstrap units, 2,000 resamples, run once with the frozen point.

| Gate (roadmap) | Result | 95% CI | Source |
| --- | --- | --- | --- |
| exact/normalized oracle equality (uncapped fixtures) | equal on all 4 fixtures, symmetric difference 0 | n/a | `metrics.json` |
| candidate recall ≥ 95% (in-envelope) | 215/215 = 1.000 | [1.000, 1.000] | `metrics.json` |
| pair precision ≥ 95% | 266/267 = 0.996 | [0.988, 1.000] | `metrics.json` |
| pair recall ≥ 85% (in-envelope) | 215/217 = 0.991 | [0.969, 1.000] | `metrics.json` |
| span IoU ≥ 0.8 both sides for ≥ 90% of TPs | 212/215 = 0.986 | [0.961, 1.000] | `metrics.json` |
| gate | passed | n/a | `gate.json` |

- **The false positive.** Two control messages share an 8-token exact run produced by the
  generator. The brute-force exact oracle lists that pair too, so the match is real shared
  text, not a verifier error.
- **The two misses.** Both are the copy–copy pair of one multilingual `delete1` family with
  12-token spans. Each copy lost a different token, and the verified alignment trims to fewer
  than 12 tokens on a side. This is a boundary case of the near-copy minimum.
- **Strata** (`strata.json`: all truth pairs, with the in-envelope subset), as found / truth
  pairs (in-envelope found / in-envelope):

  | Stratum | All truth pairs | In-envelope |
  | --- | --- | --- |
  | exact | 40/40 | 40/40 |
  | format | 33/33 | 33/33 |
  | unicode | 36/36 | 36/36 |
  | replace1 | 41/52 | 33/33 |
  | insert2 | 25/42 | 25/25 |
  | delete1 | 31/43 | 29/31 |
  | mixed3 | 24/43 | 19/19 |
  | heavy (outside the envelope) | 6/27 | none in envelope |
  | reorder (unsupported, outside the envelope) | 30/42 | none in envelope |
  | short, 8–11 tokens | 54/117 | 37/37 |
  | multilingual | 60/75 | 57/59 |

  For reorder, the hits found are the longer half.
- **Template** (`template.json`, disclaimer in 200 of 240 messages):
  - With the default cap it is one `high_frequency_shingles` group holding all 200
    occurrences. `partial_recall=true` (`high_frequency_postings_skipped`, 2,000 postings
    skipped), and 42 pairs were verified through neighbouring words.
  - Uncapped, all 19,900 pairs are verified with zero edits.
  - In the calibration fixture, uncapped search verified 19,899 pairs with zero edits. The
    remaining pair verified as a 15-token near copy, because its span extends into a shared
    neighbouring word.
- **Near copy off** (`near_copy_disabled.json`): pair recall 208/217 and span-IoU share
  130/208 = 0.625. Exact runs alone recover the pairs but not the passage bounds.
- **Index floor** (calibration `floor_effect.json`):

  | Floor | Below floor | Predicted pairs | False positives | Short-stratum in-envelope pairs found |
  | --- | --- | --- | --- | --- |
  | 6 | 0 | 518 | 200 (the greeting and signature) | 47/47 |
  | 8 | 1 | 290 | 0 | 44/44 |
  | 10 | 19 | 257 | 0 | 32/32 |

- **Review reduction** (`review.json`): 260 ranked tool pairs against 23,526 chronological
  pairs to recover the same true pairs, a factor of 90.5. This beats the roadmap's 3× aim on
  these synthetic fixtures only.
- **Harbour Dispatch** (`tests/w1_g_api/test_reuse.py`):
  - The only exact pair is E1#4 / E2#0 (`whole_message`).
  - Both spans read back through message-view equal the whole display string.
  - `first_observed` is E1#4 (`single`): E2#0's zoneless time is counted as assumed.
  - No fixture text appears in the response or the logs.

### Timings (10k / 100k messages)

Source: `artifacts/runs/reuse_scale-854e5e9a/timings.json`.

- **Host:** Apple arm64, Darwin 25.6.0, Python 3.11.16.
- **Corpus:** synthetic chat-like messages of 3–40 Zipf-distributed pseudo-words. 1% carry an
  edited copy of one of 200 passages, and 0.5% carry the disclaimer.
- **Core** is `find_reuse` in process. Wall time is from an untraced run; peak memory is from
  a second run traced with tracemalloc.
- **Route** is `GET /v1/cases/{id}/reuse` through the TestClient on mapped CSV exhibits of 10k
  rows each, with 3 samples. It includes parsing every exhibit, because nothing is cached.

| Messages | Core wall | Peak traced | Max shingle df | High-freq shingles / postings skipped | Candidate pairs / indexed pairs | Verified / regions | Route p50 / max | Response | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 10k | 0.36 s | 66.2 MiB | 54 | 0 / 0 | 1.09e-4 | 0.351 | 909 / 985 ms | 0.90 MB (truncated at 500 pairs) | ready |
| 100k | 8.94 s | 662.2 MiB | 542 | 23 / 6,888 | 4.30e-5 | 0.035 | 11.4 / 12.8 s | 1.70 MB (truncated) | partial (`high_frequency_postings_skipped`) |

- No run hit the seed budget.
- At 100k, the high-frequency postings are the disclaimer template, which is recovered as
  template groups.
- **About 11 s at 100k is too slow for an interactive request.** Handoff 3 needs a progress
  state, a narrower default scope or a background job bound to the snapshot. Any stored index
  must then follow case retention.

## Commands and outcomes

- `uv run python scripts/bench_reuse.py calibrate`, then
  `uv run python scripts/bench_reuse.py heldout --operating-point artifacts/runs/reuse_calibration-bfb3b51e`,
  then `uv run python scripts/bench_reuse.py scale --messages 10000 100000 --samples 3`.
  The run configs record `git_commit` as the base commit `1c844b0`, because the runs used this
  change's working tree before it was committed.
- `uv run python -m textstyle_api.openapi_export` and `cd apps/web && npm run gen:api`
  regenerated `apps/api/openapi.json` and `apps/web/lib/api/schema.d.ts`.
- `uv run ruff check .` and `uv run ruff format --check .` passed.
- `uv run mypy` reported no issues in 376 files (after merging main at `74a4f27`).
- `uv run pytest -m "not slow"`: 1381 passed, 1 skipped (torch), 28 deselected (after merging main).
- `cd apps/web && npm run lint`: 0 errors. The 68 warnings were already there.
- New tests:
  - `tests/reuse/test_reuse_core.py` (20):
    - views, Unicode and UTF-16;
    - bounded Levenshtein against unbounded, and banded alignment against the full window;
    - every row of the roadmap table;
    - anchor, near-copy flag, determinism and text-free output;
    - parameter validation;
    - the exact oracle on generated corpora, and candidate recall against the exhaustive
      verifier;
    - truth offsets, split disjointness and the frozen operating point.
  - `tests/w1_g_api/test_reuse.py` (8):
    - Harbour Dispatch;
    - normalized and near-copy spans read back through message-view, including UTF-16
      offsets;
    - undated and tied times;
    - filters and anchor;
    - capped templates and the template filter;
    - scope errors, snapshot 409 and deleted-case 404;
    - no writes and no history change, and case isolation;
    - a changed source is reported, not matched.

## Known limits

- **The benchmark is synthetic and easy at this size.** Hosts are random pseudo-words, so
  chance extensions are rare. The numbers support the gate on these generators only, not on
  real exports. Families are small: 108 per split, and the intervals reflect that.
- **Out-of-envelope reuse is not counted against recall.** This covers heavy edits,
  reordering and short passages with edits. A hit on such a pair counts as a true positive for
  precision.
- **Near copies at the 12-token minimum can be missed** when the copies differ at their edges
  (the two held-out misses).
- **Templates are reported in two groups.** A high-frequency template whose occurrences also
  verify through neighbouring words appears both as the `high_frequency_shingles` group and
  as a `repeated_passage` group.
- **Very long alignment paths that fail the ratio overall** (over 400 matched tokens) use a
  single forward sweep that can miss a feasible segment. This has not been seen in the
  benchmark.
- **The search is pure Python, with no cache.** Latency at 100k messages is in the timings
  above. The handoff 3 view needs a progress or narrower-scope state, as the timeline does.
- **Email views trim quotes and signatures,** so reuse inside quoted email text is not
  searched. The payload says so (`view_notes`).
- **Not built:** semantic paraphrase, identity inference and external corpus lookup (out of
  scope for v1); handoff 3 (UI, drilldown, Playwright, accessibility).

## Find matches for this message, and the kept last result (follow-up)

- **Anchored search.** The route already took `anchor_file_id` + `anchor_row_index`, so the
  wire contract is unchanged (OpenAPI and `schema.d.ts` regenerated with no difference). The
  anchor restricts candidate pairs to those that involve it. Verification, versioning, labels
  (`algorithmic_candidate`) and the snapshot binding are those of the full search.
  - New: an anchor under the 8-token floor is not searched. The result is `insufficient` with
    the reason `anchor_below_index_floor`, not an empty "no matches".
  - Tests:
    - `tests/w1_g_api/test_reuse.py`: the anchored pairs equal the full pairs that involve the
      anchor, and a short anchor is `insufficient`.
    - `tests/w1_g_api/test_harbour_demo.py`: for each planted passage (P1–P3) and each of its
      occurrences, the anchored search over the passage's accounts reaches every other
      occurrence, including the edited ones. Its pairs (ids, spans, class, edits) are a subset
      of the full search's pairs for the same scope and snapshot.
    - The scope is the passage's accounts because the whole demo case has 2,736 verified pairs,
      which is over the 500-pair list cap. A subset check against a truncated list would prove
      nothing.
- **UI.**
  - The Evidence tab's selected message has "Find matches for this message". It opens Reuse
    with `ra=<exhibit>.<row>` (plus `rr=1`) in the URL hash.
  - Each side of a pair has the same action.
  - The anchor is shown in one labelled row with "Open in Evidence" and "Search the whole scope".
  - Like a pair selection, `ra` is dropped when the exhibit or account scope moves.
- **Kept last result.** Nothing is cached on the server.
  - The browser tab keeps up to 6 recent answers in JavaScript memory. They are refs, spans
    and counts only, never text.
  - Each answer is keyed by case, scope, classes, templates and anchor, and is shown only when
    its snapshot is the one the workspace has pinned.
  - Returning to the tab or using Back shows the kept answer at once, with "Computed <time> for
    this snapshot" and "Run again".
  - A reload forgets it. After "Read the current exhibits" the pinned snapshot is cleared, so
    the kept answer is not shown and the search runs again.
- **Playwright:** `apps/web/e2e/case-reuse-anchor.spec.ts`.
  - It anchors from Evidence (E1 row 4, one exact pair).
  - Returning to the tab makes no new request. "Run again" makes exactly one.
  - It anchors from a pair (E2 row 0), searches the whole scope, and goes Back from memory.
  - After a reload it searches again.
  - No message view is requested.
- **Limits.**
  - The kept answer can be older than the case if another window changed it. It is bound to
    the snapshot the workspace pinned, and "Run again" then gives the stale state.
  - A kept answer at 100k messages is about 1.7 MB, the response size in the timings above. Six
    kept answers are therefore about 10 MB of browser memory.
