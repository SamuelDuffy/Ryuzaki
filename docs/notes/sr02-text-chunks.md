# SR02: typed text chunks, coverage and the Hybrid development baseline

Lane `w7-sr02`. It follows SR01 v1.0 (frozen; `docs/roadmap/sr01-retrieval-protocol.md`, local) and
the "First handoff for Opus" in `semantic-retrieval.md`.

## What was built

- **Contract** `packages/core/ryuzaki_core/schemas/text_chunks.py` (new module): `TextChunk`
  (`text-chunk-v1`), `ChunkingConfig`, `EmbedderPin`, `ChunkCoverageRow`. A chunk is a position
  and never text. It holds the Evidence row's `ArtifactRef`, a UTF-16 span bound to the unit's SHA-256
  (the same `view_sha256` exact search reports), the window index of n, the neighbouring units,
  OCR polygons on the original pixel grid, the derivative id and hash, the extraction kind, and the
  language and extraction confidence (`None` = unknown, never guessed).
- **Pure parts** `packages/core/ryuzaki_core/search/chunks.py`: token windows on exact search's
  tokenizer (64 tokens, stride 48, `text-chunker-v1`), `SyntheticHashEmbedder`
  (`ryuzaki/synthetic-hash-embedding` v1, 256 dims, float32, marked `synthetic`), exact flat
  cosine top-k with a deterministic tiebreak, RRF (k=60), and the literal-identifier routing rule.
- **Store** `apps/api/ryuzaki_api/chunk_index.py`: `<case>/index/chunks.sqlite`, beside the
  unchanged FTS5 index. It uses the same lock, permissions, WAL and secure_delete, and holds no text. A change
  to the record version or the chunker empties it. Exhibit deletion and derivative revocation purge rows
  at once (hooks in `cases.delete_file` and `derivatives.revoke_derivative`).
- **Routes** `apps/api/ryuzaki_api/semantic_search.py` (wire types in `transport_semantic.py`):
  - `POST /v1/cases/{id}/search/chunks/jobs`: an incremental build. It uses exact search's own
    sources (snapshot exhibits plus approved OCR of current revisions). It chunks a source again
    only when its revision or embedding changed, and removes sources that are gone. Audited as
    `chunk_index_built`.
  - `GET .../search/chunks/jobs` and `GET .../search/chunks/coverage`. Coverage reports available,
    indexed, skipped, failed, pending and unsupported counts by source type and language. Chunk
    counts are kept separate from independent unit counts.
  - `POST .../search/hybrid {mode: "hybrid", ...}`: the explicit Hybrid mode, with Exact left
    unchanged. It runs exact search plus exact cosine over the authorized, current chunk vectors,
    fused with RRF. It follows SR01: branch depth 100, final cap 100, reviewer depth 25, and reports
    shortfalls. Identifier queries route to Exact, and the route is kept in the response and audit.
    A missing model gives a specific `unavailable` state. Every semantic candidate's unit is read
    again from the kept bytes and must hash as recorded. Citations are original positions.
    Audited as `hybrid_search_run`, with the query stored as a hash.
- **SR01 step 1** `packages/eval/ryuzaki_eval/retrieval/sr01_fixtures.py` and
  `scripts/sr01_fixtures.py`:
  - Assigns 36 families with the protocol's SHA-256 split: 12 development, 24 evaluation.
  - Generates development families only: 1,000 units each, 8 query slots, hard negatives and a
    restricted unit.
  - Keeps the runtime bundle (opaque query ids, no slot or grade) apart from the evaluator manifest
    (slots, graded qrels, no-answer controls, restricted target).
  - Validates the split, the schema, unit identity and the separation, and applies canonical-unit
    dedup for metric credit.
  - The manifest is under `artifacts/runs/sr01_dev_fixtures-95b86669/`.
- Research journal entry `docs/research-journal/entries/sr02-text-chunks-dev-smoke.json`.

## Decisions

- **Hybrid is disabled by default.** The route returns 409 `hybrid_disabled` with the gate text.
  `RYUZAKI_HYBRID_DEVELOPMENT=1` enables it for development, and `RYUZAKI_CHUNK_EMBEDDER=synthetic-hash-v1`
  picks the only embedding. No case UI module was added. SR01 says case results and claims stay
  disabled until the gates pass. Chunk builds and coverage are infrastructure, not results.
- No download and no runtime model selection. A learned embedding joins only through the
  model registry once SR01 picks one.
- Lexical candidates enter RRF in evidence order, because Exact ranks no hit above another. The
  response says so (`lexical_order`). The FTS5 bm25 rank baseline that SR01 asks to pin separately is
  not built yet.
- The build is synchronous and per source. Exhibit revisions are immutable, so a source is the unit
  of change.

## Not done / limits

- No reranker (SR04) and no fake reranker scores. There is no media (SR03) and no ASR, because ASR
  derivatives are not on main yet. ASR start/end and sample fields wait for the ASR lane's
  DerivativeRef. FF04 and ASR will emit derivatives to enroll.
- Language is always `unknown` and extraction confidence is `None`, because sidecars carry neither.
- Hybrid runs are not stored for replay. `hybrid_id` is a reproducible digest of the inputs and
  versions, but there is no replay log yet.
- Citations go through the shared resolver (`w7-citations`, merged into this branch). Every result
  citation is resolved against exact case, revision and locator, and OCR citations also against
  the derivative's current approval. An unavailable citation is dropped and counted
  (`n_citations_unavailable`). A kept citation carries `opens_with`.
- There is no UI module and no Playwright e2e. With case results disabled by the SR01 gate, there
  is nothing to show in a case yet. The API tests cover the flow.
- No benchmark and no quality claim. The fixtures and fakes test contracts only.

## Tests

    uv run --frozen --offline pytest tests/test_sr02_chunks_core.py tests/w1_g_api/test_semantic_chunks.py tests/w1_g_api/test_review_sessions.py
    uv run --frozen --offline python scripts/sr01_fixtures.py
