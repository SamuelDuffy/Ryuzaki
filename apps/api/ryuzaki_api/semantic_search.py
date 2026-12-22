"""Typed text chunks, their coverage, and an explicit Hybrid search mode (semantic retrieval
SR02, with the first case-local exact-vector baseline). Exact search (`search.py`) is unchanged.

- `POST /v1/cases/{id}/search/chunks/jobs`: one incremental build over the case as it is now.
  The sources are exact search's own (`search._expected`: every exhibit of the snapshot plus
  the approved OCR derivatives of its current revisions), read by the same reader from the kept
  bytes. A source whose revision, chunk record or embedding changed is chunked again, the
  others are reused, and sources no longer in the case are removed. Audited
  `chunk_index_built{job_id, counts}`.
- `GET .../search/chunks/jobs`: the recent builds. `GET .../search/chunks/coverage`: available,
  indexed, skipped, failed, pending and unsupported counts by source type and language (no
  build is run, so `pending` is honest).
- `POST .../search/hybrid {mode: "hybrid", query, scope, snapshot_id?}`: a few artifacts
  fused by reciprocal rank fusion from two channels: exact search (the case's own run, in
  evidence order) and exact cosine over every chunk vector in scope (a flat scan: the rank
  oracle). Only chunks of sources that are current and authorized now are read; every semantic
  candidate's unit is read again from the kept bytes and must hash as recorded. Citations are
  original positions (ref, UTF-16 span bound to the unit's hash, OCR polygons), never text.
  Audited `hybrid_search_run{hybrid_id, query_sha256, query_length, n_results}`.

The only embedding here is `synthetic-hash-v1` (a deterministic lexical stand-in, set with
`RYUZAKI_CHUNK_EMBEDDER`); with none configured, chunks are recorded without vectors and the
semantic channel says it is unavailable. SR01 has not frozen an evaluation: no retrieval quality
is claimed (`validation: unvalidated`). Nothing here logs a query, term or text.
"""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from collections.abc import Callable, Sequence
from typing import Any, Protocol

import numpy as np
import numpy.typing as npt
from fastapi import Response
from fastapi.responses import JSONResponse
from ryuzaki_core.schemas import CaseSnapshot
from ryuzaki_core.schemas.artifacts import ArtifactRef, DerivativeRef, ImageLocator, Polygon
from ryuzaki_core.schemas.discovery import SearchFilters, SearchScope
from ryuzaki_core.schemas.evidence import digest_id
from ryuzaki_core.schemas.text_chunks import (
    CHUNK_RECORD_VERSION,
    ChunkCoverageRow,
    ChunkSourceType,
    EmbedderPin,
    TextChunk,
)
from ryuzaki_core.search.chunks import (
    CHUNKING,
    LITERAL_ROUTING_RULE,
    RRF_K,
    SyntheticHashEmbedder,
    exact_top,
    is_literal_identifier,
    reciprocal_rank_fusion,
    windows,
)

from . import chunk_index, derivatives
from .audit import sha256_hex
from .case_manifest import read_artifact_exhibit
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, _get, artifact_entries, cases_router
from .citations import resolve_citation
from .errors import ApiError, error_responses
from .evidence_events import case_snapshot, resolve_scope
from .routes import Services, Svc
from .search import _admitted_rows, _execute, _expected, _Reader, _word_ranges
from .search_index import INDEX_REVISION, Doc, SourceKey
from .transport_artifacts import ArtifactRow, ArtifactScope
from .transport_search import DerivativeProvenance
from .transport_semantic import (
    BRANCH_DEPTH,
    FINAL_CAP,
    HYBRID_GATE,
    PROTOCOL_VERSION,
    REVIEWER_DEPTH,
    SCORE_SEMANTICS,
    ChunkCoverage,
    ChunkJob,
    ChunkJobList,
    ChunkJobSource,
    HybridChannel,
    HybridCitation,
    HybridResult,
    HybridSearchRequest,
    HybridSearchResponse,
    HybridVersions,
)

TEXT_TYPES = frozenset({"message", "record", "ocr"})
UNKNOWN_LANGUAGE = "unknown"


class Embedder(Protocol):
    @property
    def pin(self) -> EmbedderPin: ...
    def embed(self, texts: Sequence[str]) -> npt.NDArray[np.float32]: ...


EMBEDDERS: dict[str, Callable[[], Embedder]] = {"synthetic-hash-v1": SyntheticHashEmbedder}
"""The embeddings a case may be vectorized with, by `RYUZAKI_CHUNK_EMBEDDER` name. A learned
model joins only through the model registry (pinned revision and hash) after SR01."""


def embedder(svc: Services) -> Embedder | None:
    name = svc.settings.chunk_embedder
    make = EMBEDDERS.get(name) if name else None
    return make() if make is not None else None


def _pin(e: Embedder | None) -> EmbedderPin | None:
    return None if e is None else e.pin


# -- what a source is -------------------------------------------------------------------------


def _source_type(store: CaseStore, case: dict[str, Any], key: SourceKey) -> ChunkSourceType:
    if key.derivative_id:
        return "ocr"
    if any(f["file_id"] == key.file_id for f in case["files"]):
        return "message"
    a = next((x for x in artifact_entries(case) if x["file_id"] == key.file_id), None)
    if a is None:
        return "other"
    kind = read_artifact_exhibit(store, case["case_id"], a).exhibit.artifact_kind
    if kind in ("record", "image", "document", "video", "audio"):
        return kind
    return "other"


def _is_current(s: chunk_index.StoredSource | None, k: SourceKey, ekey: str) -> bool:
    return s is not None and (s.sha, s.parse_revision, s.embedder) == (
        k.file_sha256,
        k.parse_revision,
        ekey,
    )


# -- one source, chunked ----------------------------------------------------------------------


def _all_rows(svc: Services, store: CaseStore, case: dict[str, Any]) -> dict[str, ArtifactRow]:
    """Every artifact row of the current snapshot (no scope), by artifact id."""
    snapshot, base = resolve_scope(case, None, None, None, start=None, end=None, undated="include")
    rows = _admitted_rows(svc, store, case, snapshot, ArtifactScope(base=base))
    return {a: r for a, (_, r) in rows.items()}


def _chunk_source(
    key: SourceKey,
    source_type: ChunkSourceType,
    reader: _Reader,
    rows: dict[str, ArtifactRow],
    emb: Embedder | None,
) -> chunk_index.NewSource:
    def out(
        state: str, n_units: int = 0, n_skipped: int = 0, chunks: list[TextChunk] | None = None
    ) -> chunk_index.NewSource:
        chunks = chunks or []
        vectors = None
        if emb is not None and chunks:
            texts = [texts_of[c.chunk_id] for c in chunks]
            vectors = emb.embed(texts)
        return chunk_index.NewSource(
            key.file_id,
            key.derivative_id,
            key.file_sha256,
            key.parse_revision,
            source_type,
            UNKNOWN_LANGUAGE,
            state,
            n_units,
            n_skipped,
            chunks,
            vectors,
            chunk_index.embedder_key(_pin(emb)),
        )

    texts_of: dict[str, str] = {}
    if source_type not in TEXT_TYPES:
        return out("unsupported")
    docs = reader(key)
    if docs is None:
        return out("failed")
    words: list[tuple[int, int, Polygon]] = []
    deriv_sha = None
    if key.derivative_id:
        rec = reader.derivs[key.derivative_id]
        deriv_sha = rec.derivative_sha256
        sc = derivatives.sidecar(reader.store, reader.case_id, rec)
        if sc is None:
            return out("failed")
        words = _word_ranges(sc)
    by_field: dict[str, list[Doc]] = defaultdict(list)
    for d in docs:
        by_field[d.field].append(d)
    chunks: list[TextChunk] = []
    n_units = n_skipped = 0
    for d in docs:
        row = rows.get(d.artifact_id)
        ws = windows(d.text) if row is not None else []
        if not ws:
            n_skipped += 1
            continue
        n_units += 1
        same = by_field[d.field]
        i = same.index(d)
        view = sha256_hex(d.text)
        u16_len = len(d.text.encode("utf-16-le")) // 2
        for wi, w in enumerate(ws):
            regions = None
            if key.derivative_id:
                regions = [p for s, e, p in words if s < w.end and e > w.start]
            cid = digest_id(
                {
                    "record_version": CHUNK_RECORD_VERSION,
                    "chunker_revision": CHUNKING.chunker_revision,
                    "artifact_id": d.artifact_id,
                    "field": d.field,
                    "derivative_id": key.derivative_id,
                    "view_sha256": view,
                    "start": w.start16,
                    "end": w.end16,
                }
            )
            texts_of[cid] = d.text[w.start : w.end]
            chunks.append(
                TextChunk(
                    chunk_id=cid,
                    chunker_revision=CHUNKING.chunker_revision,
                    ref=row.ref,  # type: ignore[union-attr]
                    artifact_id=d.artifact_id,
                    source_type=source_type,
                    field=d.field,
                    match_source=d.match_source,
                    derivative_id=key.derivative_id or None,
                    derivative_sha256=deriv_sha,
                    view_sha256=view,
                    start=w.start16,
                    end=w.end16,
                    unit_length=u16_len,
                    window_index=wi,
                    n_windows=len(ws),
                    previous_artifact_id=same[i - 1].artifact_id if i > 0 else None,
                    next_artifact_id=same[i + 1].artifact_id if i + 1 < len(same) else None,
                    regions=regions,
                    extraction="ocr" if key.derivative_id else "original",
                )
            )
    return out("indexed", n_units, n_skipped, chunks)


# -- the build job ----------------------------------------------------------------------------


def _case_dir(store: CaseStore, case_id: str) -> Any:
    return store._case_dir(case_id)


def build(svc: Services, store: CaseStore, case: dict[str, Any]) -> ChunkJob:
    case_id: str = case["case_id"]
    started = store.now()
    reader = _Reader(svc, store, case)
    keys = _expected(case, reader)
    snapshot = case_snapshot(case)
    emb = embedder(svc)
    ekey = chunk_index.embedder_key(_pin(emb))
    want = {(k.file_id, k.derivative_id): k for k in keys}
    out: list[ChunkJobSource] = []
    rows: dict[str, ArtifactRow] | None = None
    try:
        with chunk_index.open_chunks(_case_dir(store, case_id)) as db:
            if db is None:
                raise ApiError(404, "not_found", "Resource not found.")
            have = chunk_index.stored(db)
            gone = sorted(set(have) - set(want))
            chunk_index.remove(db, gone)
            for f, d in gone:
                s = have[(f, d)]
                out.append(
                    ChunkJobSource(
                        file_id=f,
                        derivative_id=d or None,
                        source_type=s.source_type,
                        action="removed",
                        n_units=0,
                        n_skipped=0,
                        n_chunks=0,
                    )
                )
            for key, k in sorted(want.items(), key=lambda x: (int(x[0][0][1:]), x[0][1])):
                cur = have.get(key)
                if _is_current(cur, k, ekey) and cur is not None and cur.state != "failed":
                    out.append(
                        ChunkJobSource(
                            file_id=k.file_id,
                            derivative_id=k.derivative_id or None,
                            source_type=cur.source_type,
                            action="reused",
                            state=cur.state,
                            n_units=cur.n_units,
                            n_skipped=cur.n_skipped,
                            n_chunks=cur.n_chunks,
                        )
                    )
                    continue
                if rows is None:
                    rows = _all_rows(svc, store, case)
                st = _source_type(store, case, k)
                new = _chunk_source(k, st, reader, rows, emb)
                chunk_index.replace(db, new)
                out.append(
                    ChunkJobSource(
                        file_id=k.file_id,
                        derivative_id=k.derivative_id or None,
                        source_type=st,
                        action="built" if cur is None else "rebuilt",
                        state=new.state,
                        n_units=new.n_units,
                        n_skipped=new.n_skipped,
                        n_chunks=len(new.chunks),
                    )
                )
            finished = store.now()
            n = {a: sum(1 for s in out if s.action == a) for a in ("built", "rebuilt", "reused")}
            job_id = digest_id(
                {
                    "case_id": case_id,
                    "started_at": started.isoformat(),
                    "seq": len(chunk_index.jobs(db)),
                }
                | {
                    "snapshot_id": snapshot.snapshot_id,
                    "sources": [s.model_dump(mode="json") for s in out],
                }
            )
            job = ChunkJob(
                job_id=job_id,
                snapshot_id=snapshot.snapshot_id,
                started_at=started,
                finished_at=finished,
                record_version=CHUNK_RECORD_VERSION,
                chunking=CHUNKING,
                embedder=_pin(emb),
                n_built=n["built"],
                n_rebuilt=n["rebuilt"],
                n_reused=n["reused"],
                n_removed=len(gone),
                n_failed=sum(1 for s in out if s.state == "failed"),
                sources=out,
            )
            chunk_index.put_job(db, job_id, job.model_dump(mode="json"))
    except sqlite3.Error:
        raise ApiError(
            500, "internal_error", "The case's chunk store could not be written."
        ) from None
    try:
        store.record(
            case_id,
            "chunk_index_built",
            job_id=job.job_id,
            n_built=job.n_built,
            n_rebuilt=job.n_rebuilt,
            n_reused=job.n_reused,
            n_removed=job.n_removed,
            n_failed=job.n_failed,
        )
    except OSError:
        raise _audit_failed() from None
    return job


# -- coverage ---------------------------------------------------------------------------------


def _coverage(
    store: CaseStore,
    case: dict[str, Any],
    keys: list[SourceKey],
    have: dict[tuple[str, str], chunk_index.StoredSource],
    ekey: str,
) -> tuple[list[ChunkCoverageRow], int]:
    acc: dict[tuple[str, str], dict[str, int]] = {}
    pending = 0
    for k in keys:
        s = have.get((k.file_id, k.derivative_id))
        current = _is_current(s, k, ekey)
        st = s.source_type if current and s is not None else _source_type(store, case, k)
        lang = s.language if current and s is not None else UNKNOWN_LANGUAGE
        c = acc.setdefault((st, lang), defaultdict(int))
        c["sources_available"] += 1
        if st not in TEXT_TYPES:
            c["sources_unsupported"] += 1
        elif not current or s is None:
            c["sources_pending"] += 1
            pending += 1
        elif s.state == "indexed":
            c["sources_indexed"] += 1
            c["units_indexed"] += s.n_units
            c["units_skipped"] += s.n_skipped
            c["n_chunks"] += s.n_chunks
        else:
            c["sources_failed"] += 1
    rows = [
        ChunkCoverageRow(
            source_type=st,
            language=lang,
            sources_available=c["sources_available"],
            sources_indexed=c["sources_indexed"],
            sources_failed=c["sources_failed"],
            sources_pending=c["sources_pending"],
            sources_unsupported=c["sources_unsupported"],
            units_indexed=c["units_indexed"],
            units_skipped=c["units_skipped"],
            n_chunks=c["n_chunks"],
        )
        for (st, lang), c in sorted(acc.items())
    ]
    return rows, pending


def _read_coverage(
    svc: Services, store: CaseStore, case: dict[str, Any]
) -> tuple[
    list[SourceKey], dict[tuple[str, str], chunk_index.StoredSource], list[ChunkCoverageRow], int
]:
    reader = _Reader(svc, store, case)
    keys = _expected(case, reader)
    ekey = chunk_index.embedder_key(_pin(embedder(svc)))
    try:
        with chunk_index.open_chunks(_case_dir(store, case["case_id"]), create=False) as db:
            have = chunk_index.stored(db) if db is not None else {}
    except sqlite3.Error:
        raise ApiError(500, "internal_error", "The case's chunk store could not be read.") from None
    rows, pending = _coverage(store, case, keys, have, ekey)
    return keys, have, rows, pending


# -- hybrid -----------------------------------------------------------------------------------


def _lexical(
    svc: Services, store: CaseStore, case: dict[str, Any], body: HybridSearchRequest
) -> tuple[HybridChannel, list[str], dict[str, dict[str, Any]]]:
    run = _execute(svc, store, case, body.query, body.scope, SearchFilters(), body.snapshot_id)
    if isinstance(run, JSONResponse):
        code = json.loads(bytes(run.body)).get("code", "invalid_query")
        reason = f"The exact grammar refused the query ({code}); exact lookup gave no candidates."
        return _channel("lexical", "refused", 0, reason), [], {}
    rank = list(run.body["rank"])[:BRANCH_DEPTH]
    first: dict[str, dict[str, Any]] = {}
    for h in run.body["hits"]:
        first.setdefault(h["artifact_id"], h)
    return _channel("lexical", "used", len(rank)), rank, first


def _channel(name: str, state: str, n: int, reason: str | None = None) -> HybridChannel:
    return HybridChannel(
        channel=name,
        state=state,
        reason=reason,
        n_candidates=n,
        depth=BRANCH_DEPTH,
        shortfall=max(0, BRANCH_DEPTH - n),
    )


def _unavailable(reason: str) -> HybridChannel:
    return _channel("semantic", "unavailable", 0, reason)


def _semantic(
    svc: Services,
    store: CaseStore,
    case: dict[str, Any],
    query: str,
    snapshot: CaseSnapshot,
    scope: ArtifactScope,
    keys: list[SourceKey],
    have: dict[tuple[str, str], chunk_index.StoredSource],
) -> tuple[HybridChannel, list[tuple[TextChunk, float, int]], int, int, int]:
    """(channel, [(best chunk, cosine, windows matched)] best first, units searched, chunks
    searched, candidates dropped because their unit no longer hashes as recorded)."""
    emb = embedder(svc)
    if emb is None:
        return (
            _unavailable("No embedding model is configured: chunks are recorded without vectors."),
            [],
            0,
            0,
            0,
        )
    ekey = chunk_index.embedder_key(emb.pin)
    current = [
        (k.file_id, k.derivative_id)
        for k in keys
        if _is_current(s := have.get((k.file_id, k.derivative_id)), k, ekey)
        and s is not None
        and s.state == "indexed"
    ]
    try:
        with chunk_index.open_chunks(_case_dir(store, case["case_id"]), create=False) as db:
            chunks, matrix = (
                chunk_index.load(db, current, emb.pin.dims)
                if db is not None
                else ([], np.zeros((0, 0), np.float32))
            )
    except sqlite3.Error:
        raise ApiError(500, "internal_error", "The case's chunk store could not be read.") from None
    rows = _admitted_rows(svc, store, case, snapshot, scope)
    idx = [i for i, c in enumerate(chunks) if c.artifact_id in rows]
    n_units = len({(chunks[i].artifact_id, chunks[i].field, chunks[i].derivative_id) for i in idx})
    if not idx:
        return (
            _unavailable("No chunk with a vector is in scope: run a chunk build first."),
            [],
            0,
            0,
            0,
        )
    q = emb.embed([query])[0]
    if not np.any(q):
        return _unavailable("The query has no words to embed."), [], n_units, len(idx), 0
    scored = [(chunks[idx[r]], cos) for r, cos in exact_top(q, matrix[idx], len(idx)) if cos > 0]
    windows_of: dict[str, int] = defaultdict(int)
    for c, _ in scored:
        windows_of[c.artifact_id] += 1
    best: list[tuple[TextChunk, float]] = []
    seen: set[str] = set()
    for c, cos in scored:
        if c.artifact_id not in seen:
            seen.add(c.artifact_id)
            best.append((c, cos))
        if len(best) == BRANCH_DEPTH:
            break
    # Read each candidate's unit again from the kept bytes: it must hash as recorded.
    reader = _Reader(svc, store, case)
    key_of = {(k.file_id, k.derivative_id): k for k in keys}
    wanted: dict[tuple[str, str], dict[str, tuple[set[str], ArtifactRow]]] = {}
    for c, _ in best:
        src = wanted.setdefault((c.ref.file_id, c.derivative_id or ""), {})
        src.setdefault(c.artifact_id, (set(), rows[c.artifact_id][1]))[0].add(c.field)
    units = {s: reader.units(key_of[s], w) for s, w in wanted.items()}
    kept: list[tuple[TextChunk, float, int]] = []
    dropped = 0
    for c, cos in best:
        doc = (units.get((c.ref.file_id, c.derivative_id or "")) or {}).get(
            (c.artifact_id, c.field)
        )
        if doc is None or sha256_hex(doc.text) != c.view_sha256:
            dropped += 1
            continue
        kept.append((c, cos, windows_of[c.artifact_id]))
    return _channel("semantic", "used", len(kept)), kept, n_units, len(idx), dropped


def _provenance(
    store: CaseStore, case_id: str, derivative_id: str | None
) -> DerivativeProvenance | None:
    if not derivative_id:
        return None
    rec = next(
        (r for r in derivatives.approved(store, case_id) if r.derivative_id == derivative_id), None
    )
    return DerivativeProvenance(**derivatives.provenance(rec)) if rec else None


def _resolved(
    svc: Services, store: CaseStore, case: dict[str, Any], cites: list[HybridCitation]
) -> tuple[list[HybridCitation], int]:
    """Every citation through the shared resolver (w7-citations): exact case, revision and
    locator, and for OCR the derivative's current approval. An unavailable one is dropped and
    counted; a kept one carries the audited view that opens its original."""
    kept: list[HybridCitation] = []
    for c in cites:
        ref = c.ref
        if c.derivative is not None:
            ref = ref.model_copy(
                update={
                    "derivative": DerivativeRef(
                        derivative_id=c.derivative.derivative_id,
                        kind=c.derivative.kind,
                        derivative_sha256=c.derivative.derivative_sha256,
                    )
                }
            )
        got = resolve_citation(svc, store, case, ref)
        if got.status == "available":
            kept.append(c.model_copy(update={"opens_with": got.opens_with}))
    return kept, len(cites) - len(kept)


def hybrid(
    svc: Services, store: CaseStore, case: dict[str, Any], body: HybridSearchRequest
) -> HybridSearchResponse:
    case_id: str = case["case_id"]
    if not svc.settings.hybrid_development:
        raise ApiError(409, "hybrid_disabled", HYBRID_GATE)
    s = body.scope
    snapshot, base = resolve_scope(
        case,
        body.snapshot_id,
        s.file_ids,
        s.account_refs,
        start=s.start,
        end=s.end,
        undated=s.undated,
    )
    scope = ArtifactScope(base=base, kinds=tuple(sorted(set(s.kinds))))
    norm = SearchScope(
        file_ids=list(base.file_ids),
        account_refs=list(base.account_refs),
        start=base.start,
        end=base.end,
        undated=base.undated,
        kinds=list(scope.kinds),
    )
    route = "exact" if is_literal_identifier(body.query) else "hybrid"
    lex_ch, lex_rank, lex_first = _lexical(svc, store, case, body)
    keys, have, coverage, pending = _read_coverage(svc, store, case)
    sem: list[tuple[TextChunk, float, int]] = []
    if route == "exact":
        sem_ch = _channel(
            "semantic", "not_run", 0, "A literal identifier query is answered by Exact."
        )
        n_units = n_chunks = dropped = 0
    else:
        sem_ch, sem, n_units, n_chunks, dropped = _semantic(
            svc, store, case, body.query, snapshot, scope, keys, have
        )
    rows = _admitted_rows(svc, store, case, snapshot, scope)
    order = {a: p for a, (p, _) in rows.items()}
    sem_rank = [c.artifact_id for c, _, _ in sem]
    fused = reciprocal_rank_fusion({"lexical": lex_rank, "semantic": sem_rank}, order)
    final = fused[:FINAL_CAP]
    sem_of = {c.artifact_id: (c, cos, n) for c, cos, n in sem}
    results: list[HybridResult] = []
    n_bad = 0
    for i, (aid, score) in enumerate(final[:REVIEWER_DEPTH], start=1):
        row = rows[aid][1]
        cites: list[HybridCitation] = []
        if aid in lex_first:
            h = lex_first[aid]
            cites.append(
                HybridCitation(
                    channel="lexical",
                    ref=ArtifactRef.model_validate(h["ref"]),
                    field=h["field"],
                    match_source=h["match_source"],
                    view_sha256=h["view_sha256"],
                    start=h["start"],
                    end=h["end"],
                    regions=[ImageLocator.model_validate(r) for r in h["regions"]]
                    if h.get("regions")
                    else None,
                    derivative=DerivativeProvenance.model_validate(h["derivative"])
                    if h.get("derivative")
                    else None,
                )
            )
        got = sem_of.get(aid)
        if got is not None:
            c = got[0]
            cites.append(
                HybridCitation(
                    channel="semantic",
                    ref=c.ref,
                    field=c.field,
                    match_source=c.match_source,
                    view_sha256=c.view_sha256,
                    start=c.start,
                    end=c.end,
                    regions=[ImageLocator(region=p) for p in c.regions] if c.regions else None,
                    derivative=_provenance(store, case_id, c.derivative_id),
                    chunk_id=c.chunk_id,
                    window_index=c.window_index,
                    n_windows=c.n_windows,
                )
            )
        cites, bad = _resolved(svc, store, case, cites)
        n_bad += bad
        results.append(
            HybridResult(
                rank=i,
                artifact_id=aid,
                ref=row.ref,
                kind=row.kind,
                rrf_score=round(score, 9),
                lexical_rank=lex_rank.index(aid) + 1 if aid in lex_rank else None,
                semantic_rank=sem_rank.index(aid) + 1 if aid in sem_rank else None,
                semantic_similarity=round(got[1], 6) if got else None,
                n_windows_matched=got[2] if got else 0,
                citations=cites,
            )
        )
    emb = embedder(svc)
    versions = HybridVersions(
        record_version=CHUNK_RECORD_VERSION,
        store_revision=chunk_index.STORE_REVISION,
        chunking=CHUNKING,
        embedder=_pin(emb),
        exact_index_revision=INDEX_REVISION,
        protocol=PROTOCOL_VERSION,
        rrf_k=RRF_K,
        branch_depth=BRANCH_DEPTH,
        final_cap=FINAL_CAP,
        reviewer_depth=REVIEWER_DEPTH,
        routing_rule=LITERAL_ROUTING_RULE,
        tie_rule="RRF score, then best channel rank, then evidence order, then artifact id; "
        "within the vector channel equal cosines keep chunk store order.",
    )
    ekey = chunk_index.embedder_key(_pin(emb))
    chunked = sorted(
        [f, d, v.sha, v.parse_revision]
        for (f, d), v in have.items()
        if any(_is_current(v, k, ekey) for k in keys if (k.file_id, k.derivative_id) == (f, d))
    )
    hybrid_id = digest_id(
        {
            "case_id": case_id,
            "mode": "hybrid",
            "route": route,
            "query": body.query,
            "scope": norm.model_dump(mode="json"),
            "snapshot_id": snapshot.snapshot_id,
            "versions": versions.model_dump(mode="json"),
            "chunked": chunked,
        }
    )
    response = HybridSearchResponse(
        hybrid_id=hybrid_id,
        mode="hybrid",
        route=route,
        validation="unvalidated",
        gate=HYBRID_GATE,
        score_semantics=SCORE_SEMANTICS,
        snapshot=snapshot,
        scope=norm,
        versions=versions,
        channels=[lex_ch, sem_ch],
        n_fused=len(fused),
        final_shortfall=max(0, FINAL_CAP - len(final)),
        results=results,
        n_units_searched=n_units,
        n_chunks_searched=n_chunks,
        n_unverified=dropped,
        n_citations_unavailable=n_bad,
        coverage=coverage,
        n_sources_pending=pending,
    )
    try:
        store.record(
            case_id,
            "hybrid_search_run",
            hybrid_id=hybrid_id,
            query_sha256=sha256_hex(body.query),
            query_length=len(body.query),
            route=route,
            n_results=len(results),
        )
    except OSError:
        raise _audit_failed() from None
    return response


# -- routes -----------------------------------------------------------------------------------


@cases_router.post(
    "/{case_id}/search/chunks/jobs",
    status_code=201,
    response_model=ChunkJob,
    responses=error_responses(400, 404, 500),
    summary="Chunk the case's text incrementally (changed sources only; audited)",
)
def build_chunks(case_id: CaseIdPath, response: Response, svc: Svc, store: Store) -> ChunkJob:
    response.headers["Cache-Control"] = "no-store"
    return build(svc, store, _get(store, case_id))


@cases_router.get(
    "/{case_id}/search/chunks/jobs",
    response_model=ChunkJobList,
    responses=error_responses(400, 404, 500),
    summary="The recent chunk builds of the case (ids, versions and counts; no text)",
)
def list_chunk_jobs(case_id: CaseIdPath, response: Response, store: Store) -> ChunkJobList:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    try:
        with chunk_index.open_chunks(_case_dir(store, case_id), create=False) as db:
            items = chunk_index.jobs(db) if db is not None else []
    except sqlite3.Error:
        raise ApiError(500, "internal_error", "The case's chunk store could not be read.") from None
    return ChunkJobList(jobs=[ChunkJob.model_validate(x) for x in items])


@cases_router.get(
    "/{case_id}/search/chunks/coverage",
    response_model=ChunkCoverage,
    responses=error_responses(400, 404, 500),
    summary="What the chunk store covers, by source type and language (no build is run)",
)
def chunk_coverage(
    case_id: CaseIdPath, response: Response, svc: Svc, store: Store
) -> ChunkCoverage:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    _, _, rows, pending = _read_coverage(svc, store, case)
    return ChunkCoverage(
        snapshot_id=case_snapshot(case).snapshot_id,
        record_version=CHUNK_RECORD_VERSION,
        chunking=CHUNKING,
        embedder=_pin(embedder(svc)),
        rows=rows,
        n_sources_pending=pending,
    )


@cases_router.post(
    "/{case_id}/search/hybrid",
    response_model=HybridSearchResponse,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Hybrid mode (explicit, unvalidated): exact and vector channels fused by rank",
)
def hybrid_search(
    case_id: CaseIdPath, body: HybridSearchRequest, response: Response, svc: Svc, store: Store
) -> HybridSearchResponse:
    response.headers["Cache-Control"] = "no-store"
    return hybrid(svc, store, _get(store, case_id), body)
