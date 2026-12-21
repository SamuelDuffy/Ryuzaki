"""Indexed case search (review platform RP04). POST only: the query never travels in a URL.

- `POST /v1/cases/{id}/search {query, scope, filters, snapshot_id?}`: one run over the case's
  index (`search_index.py`), in the workspace's shared scope. Before reading, the index is
  brought in line with the case (each source `indexed`, `reindexed` or `unavailable`). The
  grammar (`ryuzaki_core.search`) refuses bad or pathological queries with 400
  `invalid_query` / `pattern_refused`, a fixed reason and a character position, never the
  query. Results are spans, never snippets. The run is stored with its breadcrumb (the last
  200), and the audit records `search_run{search_id, query_sha256, query_length, n_hits}`.
- `GET /search/runs/{search_id}`: the stored run for a reload (`s=`), with its breadcrumb and
  whether the case still matches it. `POST /search/runs/{id}/rerun`: run it again now.
  `GET /search/runs/{id}/breadcrumb?artifact_id=`: the breadcrumb of one hit (with its rank).
- `POST /search/context {search_id, artifact_id}`: the audited view of a hit's units with the
  spans marked (`content_viewed`, kind `search_context`, recorded before anything returns).
- `POST /search/saved {search_id}` / `GET /search/saved[/{saved_id}]`: saved queries (the
  examiner's text, kept in case storage; audited `search_saved` as a hash).

A `search_id` from another case gives 422 `search_other_case`; an unknown one 404
`search_not_found`; a deleted or expired case 404. Nothing here logs a query, term or text.
"""

from __future__ import annotations

import csv
import io
import re
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from typing import Annotated, Any, cast

from fastapi import Path as PathParam
from fastapi import Query, Response
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from ryuzaki_core.schemas import CaseSnapshot
from ryuzaki_core.schemas.artifacts import (
    ArtifactRef,
    ImageLocator,
    MessageLocator,
    Polygon,
    RecordLocator,
    WholeLocator,
)
from ryuzaki_core.schemas.evidence import DIGEST_ID_PATTERN, digest_id
from ryuzaki_core.search import (
    QueryError,
    compile_sql,
    evaluate,
    parse_query,
    tokenize,
    utf16_offsets,
)

from . import derivatives, speech
from .artifacts_routes import _load_exhibits, scope_rows
from .audit import sha256_hex
from .case_manifest import read_artifact_exhibit
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, _get, artifact_entries, cases_router
from .errors import ApiError, ErrorDetail, error_response, error_responses
from .evidence_events import _load, case_snapshot, check_availability, resolve_scope
from .parsing import UnusableUpload, parse_upload
from .routes import Services, Svc, _mapping_dict
from .search_index import (
    INDEX_REVISION,
    Doc,
    DocRow,
    SourceKey,
    candidates,
    fields,
    get_run,
    get_saved,
    has_run,
    index_lock,
    open_index,
    put_run,
    put_saved,
    saved,
    sync,
    unit_of,
)
from .timeline import _cached_load
from .transport import ChatFormat, FieldMapping
from .transport_artifacts import ArtifactRow, ArtifactScope
from .transport_search import (
    SAVED_QUERIES_MAX,
    SEARCH_CONTEXT_MAX_CHARS,
    SEARCH_HITS_MAX,
    SEARCH_RUNS_KEPT,
    ArtifactSearchInfo,
    ContextSpan,
    DerivativeProvenance,
    DiscoveryBreadcrumb,
    IndexSourceStatus,
    RowHits,
    SavedQuery,
    SavedQueryList,
    SavedQueryRequest,
    SearchContext,
    SearchContextRequest,
    SearchContextUnit,
    SearchExhibitCount,
    SearchFacets,
    SearchFieldCount,
    SearchFilters,
    SearchHit,
    SearchRequest,
    SearchRerunRequest,
    SearchResponse,
    SearchRun,
    SearchScope,
    SearchSourceCount,
    Sidecar,
)

SearchIdPath = Annotated[str, PathParam(pattern=DIGEST_ID_PATTERN)]
SORT = "evidence_order"
BASE_FIELDS = frozenset({"text", "text_ocr", "text_transcript", "text_translation"})
_COLUMN = re.compile(r"[a-z_][a-z0-9_]{0,39}")
_SOURCE_ORDER = {
    "original:text": 0,
    "original:field": 1,
    "derivative:text_ocr": 2,
    "derivative:text_transcript": 3,
    "derivative:text_translation": 4,
}


# -- reading the searched units from the kept bytes --------------------------------------------


def _field_name(column: str, j: int, used: set[str]) -> str:
    """A record column as a query field: lower case, `[a-z_][a-z0-9_]*`; otherwise (or on a
    clash with the message and OCR fields) `column_<n>`."""
    name = re.sub(r"[^a-z0-9_]+", "_", column.strip().lower()).strip("_")
    if not _COLUMN.fullmatch(name) or name in BASE_FIELDS or name in used:
        name = f"column_{j + 1}"
    used.add(name)
    return name


def _csv_rows(data: bytes) -> tuple[list[str], list[list[str]]]:
    """Header and records, read the way the device-log reader reads them (blank rows skipped)."""
    reader = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""))
    header = next(reader, None) or []
    return header, [row for row in reader if row]


_Units = dict[tuple[str, str, int], Doc] | None
"""(artifact id, field, unit) -> the unit, or None when the source can't be read now. `unit` is
the transcript segment of a speech unit, -1 for every other unit."""


def _key(d: Doc) -> tuple[str, str, int]:
    return (d.artifact_id, d.field, unit_of(d.locator))


class _Reader:
    """Produces the searched units of a source (for the index and for verification), each
    source read at most once per request."""

    def __init__(self, svc: Services, store: CaseStore, case: dict[str, Any]) -> None:
        self.svc, self.store, self.case = svc, store, case
        self.case_id: str = case["case_id"]
        self.cache: dict[tuple[str, str], list[Doc] | None] = {}
        self.derivs = {r.derivative_id: r for r in derivatives.approved(store, self.case_id)}
        self.speech_cache: dict[str, speech.Loaded | None] = {}

    def speech(self, derivative_id: str) -> speech.Loaded | None:
        """LE10: an approved transcript or translation as kept now, read once per request."""
        if derivative_id not in self.speech_cache:
            rec = self.derivs.get(derivative_id)
            self.speech_cache[derivative_id] = (
                speech.load(self.store, self.case_id, rec)
                if rec is not None and rec.kind in speech.SPEECH_KINDS
                else None
            )
        return self.speech_cache[derivative_id]

    def __call__(self, key: SourceKey) -> list[Doc] | None:
        k = (key.file_id, key.derivative_id)
        if k not in self.cache:
            try:
                self.cache[k] = self._read(key)
            except (OSError, UnicodeDecodeError, csv.Error):
                self.cache[k] = None
        return self.cache[k]

    def _ref(self, key: SourceKey, locator: Any) -> ArtifactRef:
        return ArtifactRef(
            case_id=self.case_id,
            file_id=key.file_id,
            file_sha256=key.file_sha256,
            parse_revision=key.parse_revision,
            locator=locator,
        )

    def _read(self, key: SourceKey) -> list[Doc] | None:
        if key.derivative_id:
            return self._derivative(key)
        f = next((x for x in self.case["files"] if x["file_id"] == key.file_id), None)
        if f is not None:
            return self._messages(key, f)
        a = next((x for x in artifact_entries(self.case) if x["file_id"] == key.file_id), None)
        return self._records(key, a) if a is not None else None

    def _derivative(self, key: SourceKey) -> list[Doc] | None:
        rec = self.derivs.get(key.derivative_id)
        if rec is not None and rec.kind in speech.SPEECH_KINDS:
            ld = self.speech(key.derivative_id)
            if ld is None:
                return None
            return speech.search_docs(ld, self._ref(key, WholeLocator()).artifact_id())
        sc = derivatives.sidecar(self.store, self.case_id, rec) if rec else None
        if sc is None:
            return None
        ref = self._ref(key, ImageLocator())
        text = derivatives.ocr_text(sc)
        loc = {"derivative_id": key.derivative_id}
        return [Doc(ref.artifact_id(), "text_ocr", "derivative:text_ocr", loc, text)]

    def _messages(self, key: SourceKey, f: dict[str, Any]) -> list[Doc] | None:
        loaded = _load(self.svc, self.store, self.case_id, f)
        if loaded.problem is not None or loaded.parsed is None:
            return None
        if loaded.source.file_sha256 != key.file_sha256:
            return None
        events = {e.ref.row_index: e for e in loaded.events}
        out = []
        for m in loaded.parsed.messages:
            e = events.get(m.index)
            if e is not None:
                aid = ArtifactRef.from_message_ref(e.ref).artifact_id()
                out.append(Doc(aid, "text", "original:text", {"row_index": m.index}, m.text))
        return out

    # -- verification: only the candidate units, read again from the kept bytes ----------------

    def units(self, key: SourceKey, wanted: dict[str, tuple[set[str], ArtifactRow]]) -> _Units:
        """The docs `_read` would produce for these (artifact id -> fields, scope row) of one
        source, without building the source's other units (perf-artifacts-search). The text is
        read from the kept bytes now (hash-checked); None when the source can't be read."""
        try:
            if not key.derivative_id:
                f = next((x for x in self.case["files"] if x["file_id"] == key.file_id), None)
                if f is not None:
                    return self._message_units(key, f, wanted)
                a = next(
                    (x for x in artifact_entries(self.case) if x["file_id"] == key.file_id), None
                )
                if a is not None:
                    return self._record_units(key, a, wanted)
                return None
        except (OSError, UnicodeDecodeError, csv.Error):
            return None
        docs = self(key)
        return None if docs is None else {_key(d): d for d in docs}

    def _message_units(
        self, key: SourceKey, f: dict[str, Any], wanted: dict[str, tuple[set[str], ArtifactRow]]
    ) -> _Units:
        loaded = _cached_load(self.svc, self.store, self.case_id, f)
        if loaded.problem is not None or loaded.source.file_sha256 != key.file_sha256:
            return None
        parsed = loaded.parsed
        if parsed is None:
            # Served from the projection cache: these exact bytes (hash checked again below)
            # passed the full `_parse` when they were projected, and its mapping check is a
            # pure function of the bytes and the mapping, so the parser alone reads them again.
            data = self.store.file_bytes(self.case_id, key.file_id)
            if data is None or sha256_hex(data) != key.file_sha256:
                return None
            raw = f.get("mapping")
            try:
                mapping = None if raw is None else _mapping_dict(FieldMapping.model_validate(raw))
                parsed = parse_upload(
                    data,
                    cast(ChatFormat, loaded.source.importer),
                    source_id=key.file_id,
                    max_bytes=self.svc.settings.max_file_bytes,
                    mapping=mapping,
                )
            except (UnusableUpload, ValidationError):
                return None
        rows = {
            loc.row_index: aid
            for aid, (_, row) in wanted.items()
            if isinstance(loc := row.ref.locator, MessageLocator)
        }
        out: dict[tuple[str, str, int], Doc] = {}
        for m in parsed.messages:
            aid = rows.get(m.index)
            if aid is not None and "text" in wanted[aid][0]:
                at = {"row_index": m.index}
                out[(aid, "text", -1)] = Doc(aid, "text", "original:text", at, m.text)
        return out

    def _record_units(
        self, key: SourceKey, a: dict[str, Any], wanted: dict[str, tuple[set[str], ArtifactRow]]
    ) -> _Units:
        read = read_artifact_exhibit(self.store, self.case_id, a)
        if read.exhibit.state not in ("readable", "unsupported"):
            return None
        if read.exhibit.artifact_kind != "record":
            return {}
        data = self.store.file_bytes(self.case_id, key.file_id)
        if data is None or sha256_hex(data) != key.file_sha256:
            return None
        header, rows = _csv_rows(data)
        time_column = (a.get("declaration") or {}).get("time_column")
        position = {r.record_index: i for i, r in enumerate(read.records)}
        out: dict[tuple[str, str, int], Doc] = {}
        for aid, (want, row) in wanted.items():
            loc = row.ref.locator
            i = position.get(loc.record_index) if isinstance(loc, RecordLocator) else None
            if i is None or i >= len(rows):
                continue  # `_records` zips the records with the CSV rows
            r = read.records[i]
            locator = RecordLocator(
                record_index=r.record_index,
                source_line=r.source_line,
                native_record_id=r.native_record_id,
                native_time=r.native_time,
            )
            if self._ref(key, locator).artifact_id() != aid:
                continue
            used: set[str] = set()
            for j, value in enumerate(rows[i]):
                column = header[j] if j < len(header) else ""
                name = _field_name(column, j, used)
                if name in want and column != time_column and value.strip():
                    loc_j = {"record_index": r.record_index, "column": j}
                    out[(aid, name, -1)] = Doc(aid, name, f"original:field:{name}", loc_j, value)
        return out

    def _records(self, key: SourceKey, a: dict[str, Any]) -> list[Doc] | None:
        read = read_artifact_exhibit(self.store, self.case_id, a)
        if read.exhibit.state not in ("readable", "unsupported"):
            return None
        if read.exhibit.artifact_kind != "record":
            return []  # an image has no original text (only an approved derivative does)
        data = self.store.file_bytes(self.case_id, key.file_id)
        if data is None or sha256_hex(data) != key.file_sha256:
            return None
        header, rows = _csv_rows(data)
        time_column = (a.get("declaration") or {}).get("time_column")
        out = []
        for r, cells in zip(read.records, rows, strict=False):
            locator = RecordLocator(
                record_index=r.record_index,
                source_line=r.source_line,
                native_record_id=r.native_record_id,
                native_time=r.native_time,
            )
            aid = self._ref(key, locator).artifact_id()
            used: set[str] = set()
            for j, value in enumerate(cells):
                column = header[j] if j < len(header) else ""
                name = _field_name(column, j, used)
                if column != time_column and value.strip():
                    loc = {"record_index": r.record_index, "column": j}
                    out.append(Doc(aid, name, f"original:field:{name}", loc, value))
        return out


def _expected(case: dict[str, Any], reader: _Reader) -> list[SourceKey]:
    """Every exhibit of the snapshot, plus the approved derivatives of its current revisions."""
    snap = case_snapshot(case)
    keys = [SourceKey(s.file_id, "", s.file_sha256, s.parse_revision) for s in snap.sources]
    current = {(k.file_id, k.file_sha256, k.parse_revision) for k in keys}
    for r in reader.derivs.values():
        if (r.file_id, r.file_sha256, r.parse_revision) in current:
            keys.append(SourceKey(r.file_id, r.derivative_id, r.file_sha256, r.parse_revision))
    return keys


def _derivative_state(keys: list[SourceKey]) -> list[str]:
    return sorted(k.derivative_id for k in keys if k.derivative_id)


# -- one run ----------------------------------------------------------------------------------


def _refusal(e: QueryError) -> JSONResponse:
    """400 with the fixed reason and the position (1-based in the message), never the text."""
    return error_response(
        400,
        e.kind,
        f"The query was refused at character {e.position + 1} ({e.reason}).",
        [ErrorDetail(loc=["query", e.position], type=e.reason)],
    )


def _index_failed() -> ApiError:
    return ApiError(500, "internal_error", "The case's search index could not be read.")


def _source_kind(match_source: str) -> str:
    return match_source if not match_source.startswith("original:field:") else "original:field"


def _passes(h: SearchHit, f: SearchFilters) -> bool:
    ok_source = not f.match_sources or any(
        h.match_source == m or h.match_source.startswith(m + ":") for m in f.match_sources
    )
    return ok_source and (not f.fields or h.field in f.fields)


def _facets(hits: list[SearchHit]) -> SearchFacets:
    src: Counter[tuple[str, str]] = Counter((h.kind, h.match_source) for h in hits)
    src_a = Counter(k for k in {(h.kind, h.match_source, h.artifact_id) for h in hits})
    ex: Counter[str] = Counter(h.ref.file_id for h in hits)
    ex_a = Counter(f for f, _ in {(h.ref.file_id, h.artifact_id) for h in hits})
    fl: Counter[tuple[str, str]] = Counter((h.field, h.match_source) for h in hits)
    by_src_a: Counter[tuple[str, str]] = Counter()
    for kind, source, _ in src_a:
        by_src_a[(kind, source)] += 1
    return SearchFacets(
        n_hits=len(hits),
        n_artifacts_hit=len({h.artifact_id for h in hits}),
        by_source=[
            SearchSourceCount(kind=k, match_source=m, n_hits=n, n_artifacts=by_src_a[(k, m)])
            for (k, m), n in sorted(src.items())
        ],
        by_exhibit=[
            SearchExhibitCount(file_id=f, n_hits=n, n_artifacts=ex_a[f])
            for f, n in sorted(ex.items(), key=lambda x: int(x[0][1:]))
        ],
        by_field=[
            SearchFieldCount(field=f, match_source=m, n_hits=n) for (f, m), n in sorted(fl.items())
        ],
    )


@dataclass
class _Run:
    response: SearchResponse
    body: dict[str, Any] = field(default_factory=dict)


def _hits_of(
    node: Any,
    row: ArtifactRow,
    doc_field: str,
    match_source: str,
    text: str,
    prov: DerivativeProvenance | None,
    words: list[tuple[int, int, Polygon]] | None,
    segment: tuple[int, ArtifactRef] | None = None,
) -> list[SearchHit]:
    """The unit's matched spans as hits; `words` (OCR) = each word's code-point range in the
    joined text and its polygon, so a span maps to the words it covers."""
    spans = evaluate(node, doc_field, tokenize(text))
    if not spans:
        return []
    u16 = utf16_offsets(text)
    view = sha256_hex(text)
    out = []
    for s, e in spans:
        idx = None
        regions = None
        if words is not None:
            idx = [i for i, (ws, we, _) in enumerate(words) if ws < e and we > s]
            regions = [ImageLocator(region=words[i][2]) for i in idx]
        out.append(
            SearchHit(
                artifact_id=row.artifact_id,
                ref=row.ref,
                kind=row.kind,
                field=doc_field,
                match_source=match_source,
                view_sha256=view,
                start=u16[s],
                end=u16[e],
                word_indexes=idx,
                regions=regions,
                derivative=prov,
                segment_index=segment[0] if segment else None,
                segment_ref=segment[1] if segment else None,
            )
        )
    return out


def _word_ranges(sc: Sidecar) -> list[tuple[int, int, Polygon]]:
    out = []
    pos = 0
    for w in sc.words:
        out.append((pos, pos + len(w.text), Polygon(points=tuple(w.polygon))))
        pos += len(w.text) + 1
    return out


def _admitted_rows(
    svc: Services,
    store: CaseStore,
    case: dict[str, Any],
    snapshot: CaseSnapshot,
    scope: ArtifactScope,
) -> dict[str, tuple[int, ArtifactRow]]:
    """The scope's rows (the Evidence table's, kinds applied) by artifact id, with their
    position in the table's order (the table's own sorted scope, kept per snapshot)."""
    exhibits = _load_exhibits(svc, store, case, scope)
    availability = check_availability([x.loaded for x in exhibits], None, None)
    return scope_rows(store, snapshot, scope, exhibits, availability).positions()


def _verified_hits(
    node: Any,
    cands: list[DocRow],
    rows: dict[str, tuple[int, ArtifactRow]],
    keys: list[SourceKey],
    reader: _Reader,
) -> list[SearchHit]:
    """The index's candidates in scope, verified on their text read again, in table order."""
    key_of = {(k.file_id, k.derivative_id): k for k in keys}
    # Each source is read once, for its in-scope candidate units only.
    wanted: dict[tuple[str, str], dict[str, tuple[set[str], ArtifactRow]]] = {}
    for c in cands:
        got = rows.get(c.artifact_id)
        if got is not None and (c.file_id, c.derivative_id) in key_of:
            src = wanted.setdefault((c.file_id, c.derivative_id), {})
            src.setdefault(c.artifact_id, (set(), got[1]))[0].add(c.field)
    units = {s: reader.units(key_of[s], w) for s, w in wanted.items()}
    hits: list[SearchHit] = []
    for c in cands:
        got = rows.get(c.artifact_id)
        k = key_of.get((c.file_id, c.derivative_id))
        if got is None or k is None:
            continue
        unit_key = (c.artifact_id, c.field, c.unit)
        doc = (units.get((c.file_id, c.derivative_id)) or {}).get(unit_key)
        if doc is None:
            continue
        prov = None
        words = None
        segment = None
        if c.derivative_id:
            rec = reader.derivs[c.derivative_id]
            ld = reader.speech(c.derivative_id)
            if ld is not None:
                prov = DerivativeProvenance(**speech.provenance(ld))
                segment = (c.unit, speech.clip_ref(got[1].ref, ld.transcript, c.unit))
            else:
                prov = DerivativeProvenance(**derivatives.provenance(rec))
                sc = derivatives.sidecar(reader.store, reader.case_id, rec)
                words = _word_ranges(sc) if sc else []
        hits += _hits_of(node, got[1], c.field, c.match_source, doc.text, prov, words, segment)
    hits.sort(
        key=lambda h: (
            rows[h.artifact_id][0],
            _SOURCE_ORDER[_source_kind(h.match_source)],
            h.segment_index or 0,
            h.start,
        )
    )
    return hits


def _execute(
    svc: Services,
    store: CaseStore,
    case: dict[str, Any],
    query: str,
    sscope: SearchScope,
    filters: SearchFilters,
    snapshot_id: str | None,
) -> _Run | JSONResponse:
    case_id: str = case["case_id"]
    snapshot, base = resolve_scope(
        case,
        snapshot_id,
        sscope.file_ids,
        sscope.account_refs,
        start=sscope.start,
        end=sscope.end,
        undated=sscope.undated,
    )
    scope = ArtifactScope(base=base, kinds=tuple(sscope.kinds))
    sscope = SearchScope(
        file_ids=list(base.file_ids),
        account_refs=list(base.account_refs),
        start=base.start,
        end=base.end,
        undated=base.undated,
        kinds=list(scope.kinds),
    )
    filters = SearchFilters(
        match_sources=sorted(set(filters.match_sources)), fields=sorted(set(filters.fields))
    )
    reader = _Reader(svc, store, case)
    keys = _expected(case, reader)
    with index_lock(), open_index(store._case_dir(case_id)) as db:
        if db is None:
            raise ApiError(404, "not_found", "Resource not found.")
        try:
            states = sync(db, keys, reader)
            allowed = frozenset(fields(db) | BASE_FIELDS)
            try:
                node = parse_query(query, allowed)
            except QueryError as e:
                return _refusal(e)
            sql, params = compile_sql(node)
            cands = candidates(db, sql, params)
        except sqlite3.Error:
            raise _index_failed() from None

    rows = _admitted_rows(svc, store, case, snapshot, scope)
    hits = _verified_hits(node, cands, rows, keys, reader)
    facets = _facets(hits)
    kept = [h for h in hits if _passes(h, filters)]
    derivs = _derivative_state(keys)
    search_id = digest_id(
        {
            "case_id": case_id,
            "query": query,
            "scope": scope.model_dump(mode="json"),
            "filters": filters.model_dump(mode="json"),
            "sort": SORT,
            "snapshot_id": snapshot.snapshot_id,
            "index_revision": INDEX_REVISION,
            "derivatives": derivs,
        }
    )
    sources = [
        IndexSourceStatus(
            file_id=f,
            derivative_id=d or None,
            status=st,
            n_units=n,
        )
        for (f, d), (st, n) in sorted(states.items(), key=lambda x: (int(x[0][0][1:]), x[0][1]))
    ]
    rank = list(dict.fromkeys(h.artifact_id for h in kept))
    response = SearchResponse(
        search_id=search_id,
        snapshot=snapshot,
        scope=sscope,
        filters=filters,
        sort=SORT,
        index_revision=INDEX_REVISION,
        n_hits=len(kept),
        n_artifacts_hit=len(rank),
        facets=facets,
        hits=kept[:SEARCH_HITS_MAX],
        hits_truncated=len(kept) > SEARCH_HITS_MAX,
        sources=sources,
    )
    body = {
        "search_id": search_id,
        "case_id": case_id,
        "query": query,
        "scope": sscope.model_dump(mode="json"),
        "filters": filters.model_dump(mode="json"),
        "sort": SORT,
        "snapshot_id": snapshot.snapshot_id,
        "index_revision": INDEX_REVISION,
        "derivatives": derivs,
        "created_at": store.now().isoformat(),
        "n_hits": len(kept),
        "n_artifacts_hit": len(rank),
        "facets": facets.model_dump(mode="json"),
        "sources": [s.model_dump(mode="json") for s in sources],
        "hits": [h.model_dump(mode="json") for h in kept],
        "rank": rank,
    }
    return _Run(response, body)


def _store_and_audit(store: CaseStore, case_id: str, run: _Run) -> SearchResponse:
    body = run.body
    with index_lock(), open_index(store._case_dir(case_id)) as db:
        if db is None:
            raise ApiError(404, "not_found", "Resource not found.")
        try:
            put_run(db, body["search_id"], body, SEARCH_RUNS_KEPT)
        except sqlite3.Error:
            raise _index_failed() from None
    try:
        store.record(
            case_id,
            "search_run",
            search_id=body["search_id"],
            query_sha256=sha256_hex(body["query"]),
            query_length=len(body["query"]),
            n_hits=body["n_hits"],
        )
    except OSError:
        raise _audit_failed() from None
    return run.response


# -- stored runs ------------------------------------------------------------------------------


def find_run(store: CaseStore, case: dict[str, Any], search_id: str) -> dict[str, Any]:
    """This case's stored run; 422 `search_other_case` when another case holds it, else 404."""
    case_id: str = case["case_id"]
    with index_lock(), open_index(store._case_dir(case_id), create=False) as db:
        run = get_run(db, search_id) if db is not None else None
    if run is not None:
        return run
    for other in store._ids():
        if other != case_id and has_run(store._case_dir(other), search_id):
            raise ApiError(422, "search_other_case", "The search belongs to another case.")
    raise ApiError(404, "search_not_found", "No search run has that id in this case.")


def _is_current(store: CaseStore, case: dict[str, Any], run: dict[str, Any]) -> bool:
    if run["snapshot_id"] != case_snapshot(case).snapshot_id:
        return False
    if run["index_revision"] != INDEX_REVISION:
        return False
    snap = case_snapshot(case)
    current = {(s.file_id, s.file_sha256, s.parse_revision) for s in snap.sources}
    derivs = sorted(
        r.derivative_id
        for r in derivatives.approved(store, case["case_id"])
        if (r.file_id, r.file_sha256, r.parse_revision) in current
    )
    return bool(derivs == run["derivatives"])


def _stale() -> ApiError:
    return ApiError(
        409, "search_stale", "The case changed since this search ran: run it again to read it."
    )


def _breadcrumb(run: dict[str, Any], artifact_id: str | None = None) -> DiscoveryBreadcrumb:
    rank = None
    if artifact_id is not None:
        if artifact_id not in run["rank"]:
            raise ApiError(404, "ref_not_found", "That artifact is not a hit of this search.")
        rank = run["rank"].index(artifact_id) + 1
    return DiscoveryBreadcrumb(
        search_id=run["search_id"],
        query=run["query"],
        scope=SearchScope.model_validate(run["scope"]),
        filters=SearchFilters.model_validate(run["filters"]),
        sort=run["sort"],
        snapshot_id=run["snapshot_id"],
        index_revision=run["index_revision"],
        derivatives=run["derivatives"],
        rank=rank,
        artifact_id=artifact_id,
        created_at=run["created_at"],
    )


@dataclass(frozen=True)
class SearchPageFilter:
    """One run's hits by artifact, for the artifact table (`search_id=`)."""

    search_id: str
    n_hits: int
    n_artifacts: int
    rows: dict[str, RowHits]

    def info(self, page: list[ArtifactRow]) -> ArtifactSearchInfo:
        return ArtifactSearchInfo(
            search_id=self.search_id,
            n_hits=self.n_hits,
            n_artifacts_hit=self.n_artifacts,
            rows=[self.rows[r.artifact_id] for r in page if r.artifact_id in self.rows],
        )


def page_filter(store: CaseStore, case: dict[str, Any], search_id: str) -> SearchPageFilter:
    """The artifact route's `search_id` filter: 404/422 as `find_run`, 409 `search_stale`."""
    run = find_run(store, case, search_id)
    if not _is_current(store, case, run):
        raise _stale()
    spans: Counter[str] = Counter()
    fl: dict[str, set[str]] = {}
    ms: dict[str, set[str]] = {}
    for h in run["hits"]:
        a = h["artifact_id"]
        spans[a] += 1
        fl.setdefault(a, set()).add(h["field"])
        ms.setdefault(a, set()).add(h["match_source"])
    rows = {
        a: RowHits(
            artifact_id=a, fields=sorted(fl[a]), match_sources=sorted(ms[a]), n_spans=spans[a]
        )
        for a in spans
    }
    return SearchPageFilter(search_id, run["n_hits"], run["n_artifacts_hit"], rows)


# -- routes -----------------------------------------------------------------------------------


@cases_router.post(
    "/{case_id}/search",
    response_model=SearchResponse,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Search the case (POST only; results are spans, never snippets; audited as a hash)",
)
def search_case(
    case_id: CaseIdPath, body: SearchRequest, response: Response, svc: Svc, store: Store
) -> SearchResponse | JSONResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    run = _execute(svc, store, case, body.query, body.scope, body.filters, body.snapshot_id)
    if isinstance(run, JSONResponse):
        return run
    return _store_and_audit(store, case_id, run)


@cases_router.get(
    "/{case_id}/search/runs/{search_id}",
    response_model=SearchRun,
    responses=error_responses(400, 404, 422),
    summary="A stored search run and its breadcrumb (for a reload; not run again)",
)
def get_search_run(
    case_id: CaseIdPath, search_id: SearchIdPath, response: Response, store: Store
) -> SearchRun:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    run = find_run(store, case, search_id)
    return SearchRun(
        breadcrumb=_breadcrumb(run),
        status="current" if _is_current(store, case, run) else "stale",
        n_hits=run["n_hits"],
        n_artifacts_hit=run["n_artifacts_hit"],
        facets=SearchFacets.model_validate(run["facets"]),
        sources=[IndexSourceStatus.model_validate(s) for s in run["sources"]],
        hits=[SearchHit.model_validate(h) for h in run["hits"][:SEARCH_HITS_MAX]],
        hits_truncated=len(run["hits"]) > SEARCH_HITS_MAX,
    )


@cases_router.get(
    "/{case_id}/search/runs/{search_id}/breadcrumb",
    response_model=DiscoveryBreadcrumb,
    responses=error_responses(400, 404, 422),
    summary="How one hit was found: the run's breadcrumb with the artifact's rank",
)
def get_search_breadcrumb(
    case_id: CaseIdPath,
    search_id: SearchIdPath,
    response: Response,
    store: Store,
    artifact_id: Annotated[str, Query(pattern=DIGEST_ID_PATTERN)],
) -> DiscoveryBreadcrumb:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    return _breadcrumb(find_run(store, case, search_id), artifact_id)


@cases_router.post(
    "/{case_id}/search/runs/{search_id}/rerun",
    response_model=SearchResponse,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Run a stored search again on the case as it is now (optionally another scope)",
)
def rerun_search(
    case_id: CaseIdPath,
    search_id: SearchIdPath,
    body: SearchRerunRequest,
    response: Response,
    svc: Svc,
    store: Store,
) -> SearchResponse | JSONResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    old = find_run(store, case, search_id)
    scope = body.scope or SearchScope.model_validate(old["scope"])
    filters = body.filters or SearchFilters.model_validate(old["filters"])
    run = _execute(svc, store, case, old["query"], scope, filters, None)
    if isinstance(run, JSONResponse):
        return run
    return _store_and_audit(store, case_id, run)


@cases_router.post(
    "/{case_id}/search/context",
    response_model=SearchContext,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="A hit's searched text with its spans (recorded as viewed before it is returned)",
)
def search_context(
    case_id: CaseIdPath, body: SearchContextRequest, response: Response, svc: Svc, store: Store
) -> SearchContext:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    run = find_run(store, case, body.search_id)
    if not _is_current(store, case, run):
        raise _stale()
    mine = [h for h in run["hits"] if h["artifact_id"] == body.artifact_id]
    if not mine:
        raise ApiError(404, "ref_not_found", "That artifact is not a hit of this search.")
    ref = ArtifactRef.model_validate(mine[0]["ref"])
    reader = _Reader(svc, store, case)
    units: dict[tuple[str, str, str, int], list[dict[str, Any]]] = {}
    for h in mine:
        d = (h.get("derivative") or {}).get("derivative_id") or ""
        seg = h.get("segment_index")
        unit = seg if isinstance(seg, int) else -1
        units.setdefault((h["field"], h["match_source"], d, unit), []).append(h)
    out = []
    for (fld, source, d, unit), hs in units.items():
        key = SourceKey(ref.file_id, d, ref.file_sha256, ref.parse_revision)
        doc = next(
            (x for x in reader(key) or [] if _key(x) == (body.artifact_id, fld, unit)),
            None,
        )
        if doc is None or sha256_hex(doc.text) != hs[0]["view_sha256"]:
            raise ApiError(409, "source_unavailable", "The searched text can't be read now.")
        prov = hs[0].get("derivative")
        out.append(
            SearchContextUnit(
                field=fld,
                match_source=source,
                view_sha256=hs[0]["view_sha256"],
                text=doc.text[:SEARCH_CONTEXT_MAX_CHARS],
                truncated=len(doc.text) > SEARCH_CONTEXT_MAX_CHARS,
                spans=[ContextSpan(start=h["start"], end=h["end"]) for h in hs],
                derivative=DerivativeProvenance.model_validate(prov) if prov else None,
                segment_index=hs[0].get("segment_index"),
                segment_ref=ArtifactRef.model_validate(hs[0]["segment_ref"])
                if hs[0].get("segment_ref")
                else None,
            )
        )
    # Recorded before the text is returned: no unrecorded viewing (500 and no text on failure).
    try:
        store.record(
            case_id,
            "content_viewed",
            kind="search_context",
            file_id=ref.file_id,
            file_sha256=ref.file_sha256,
            parse_revision=ref.parse_revision,
            artifact_id=body.artifact_id,
            search_id=body.search_id,
            n_shown=len(out),
        )
    except OSError:
        raise _audit_failed() from None
    return SearchContext(search_id=body.search_id, artifact_id=body.artifact_id, ref=ref, units=out)


@cases_router.post(
    "/{case_id}/search/saved",
    status_code=201,
    response_model=SavedQuery,
    responses=error_responses(400, 404, 422, 500),
    summary="Save a run's query and filters in the case (audited as a hash)",
)
def save_search(case_id: CaseIdPath, body: SavedQueryRequest, store: Store) -> SavedQuery:
    case = _get(store, case_id)
    run = find_run(store, case, body.search_id)
    filters = SearchFilters.model_validate(run["filters"])
    saved_id = digest_id({"query": run["query"], "filters": filters.model_dump(mode="json")})
    item = SavedQuery(
        saved_id=saved_id, query=run["query"], filters=filters, created_at=store.now()
    )
    with index_lock(), open_index(store._case_dir(case_id)) as db:
        if db is None:
            raise ApiError(404, "not_found", "Resource not found.")
        try:
            put_saved(db, saved_id, item.model_dump(mode="json"), SAVED_QUERIES_MAX)
        except sqlite3.Error:
            raise _index_failed() from None
    try:
        store.record(
            case_id,
            "search_saved",
            search_id=body.search_id,
            query_sha256=sha256_hex(run["query"]),
            query_length=len(run["query"]),
        )
    except OSError:
        raise _audit_failed() from None
    return item


@cases_router.get(
    "/{case_id}/search/saved",
    response_model=SavedQueryList,
    responses=error_responses(400, 404),
    summary="The case's saved queries, newest first (the examiner's own text)",
)
def list_saved(case_id: CaseIdPath, response: Response, store: Store) -> SavedQueryList:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    with index_lock(), open_index(store._case_dir(case_id), create=False) as db:
        items = saved(db) if db is not None else []
    return SavedQueryList(saved=[SavedQuery.model_validate(x) for x in items])


@cases_router.get(
    "/{case_id}/search/saved/{saved_id}",
    response_model=SavedQuery,
    responses=error_responses(400, 404),
    summary="One saved query (for a reload with `sq=`)",
)
def get_saved_query(
    case_id: CaseIdPath, saved_id: SearchIdPath, response: Response, store: Store
) -> SavedQuery:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    with index_lock(), open_index(store._case_dir(case_id), create=False) as db:
        item = get_saved(db, saved_id) if db is not None else None
    if item is None:
        raise ApiError(404, "saved_query_not_found", "No saved query has that id.")
    return SavedQuery.model_validate(item)
