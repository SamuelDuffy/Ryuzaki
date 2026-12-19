"""Published judicial precedent explorer (review roadmap ER01): a local reference library.

Research and citation only. It is not case evidence (nothing here is added to a case) and it
makes no admissibility or outcome prediction. Decisions come from a corpus directory whose
manifest records each source's rights (the shared reference-corpus tooling, corpus_kind
"precedents"; the decision record is schemas/precedents.py).

Bundle rule: the records file must match the manifest hash (else the whole corpus is refused). A
decision is bundled only when its source has verified rights to store the full text and its
licence id is compatible. Every other decision is listed as excluded with a reason, and its text
is never indexed or served.

Search reuses the RP04 query grammar and verifier (`textstyle_core.search`) over a small in-memory
FTS5 index of the bundled paragraphs (rebuilt when the manifest changes), built like the RP04 case
index. The case index itself is bound to case storage, so the index is separate. Search is POST so
the query is never in a URL or an access log.
"""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from textstyle_core.reference_corpus import CorpusError, load_corpus
from textstyle_core.schemas.precedents import COMPATIBLE_LICENSES, DecisionRecord
from textstyle_core.schemas.reference_corpus import CorpusManifest, SourceRights
from textstyle_core.search import (
    MAX_QUERY_CHARS,
    QueryError,
    compile_sql,
    evaluate,
    parse_query,
    tokenize,
)

from .errors import ApiError, error_responses

PRECEDENTS_DIR_ENV = "TEXTSTYLE_PRECEDENTS_DIR"
KIND = "precedents"
SNIPPET_CONTEXT = 160  # characters either side of the first match
MAX_HITS_PER_DECISION = 5
HL_OPEN, HL_CLOSE = "⟦", "⟧"
NOT_ADVICE = (
    "Research and citation only. This library does not predict admissibility or outcomes, "
    "and it is not case evidence."
)

# ---------------------------------------------------------------------------------- bundle


@dataclass(frozen=True)
class Excluded:
    decision_id: str
    citation: str
    reason: str  # rights_not_verified | stored_form_not_full_text | incompatible_license
    #            | record_invalid | source_not_in_manifest


@dataclass(frozen=True)
class Bundle:
    corpus_id: str
    description: str
    decisions: dict[str, DecisionRecord]
    rights: dict[str, SourceRights]
    titles: dict[str, str]
    excluded: tuple[Excluded, ...]

    @property
    def paragraphs(self) -> dict[str, tuple[tuple[int, str], ...]]:
        return {
            k: tuple((p.number, p.text) for p in d.paragraphs) for k, d in self.decisions.items()
        }


def _exclusion(manifest: CorpusManifest, d: DecisionRecord) -> str | None:
    """Why a rights-checked decision may still not be bundled."""
    src = next(s for s in manifest.sources if s.source_id == d.source_id)
    if src.rights.stored_form != "full_text":
        return "stored_form_not_full_text"
    if d.license_id not in COMPATIBLE_LICENSES:
        return "incompatible_license"
    return None


def _reason(code: str) -> str:
    return {
        "source not in manifest": "source_not_in_manifest",
        "source rights not verified": "rights_not_verified",
    }.get(code, code.replace(" ", "_"))


def build_bundle(corpus_dir: Path) -> Bundle:
    """Load the shared reference corpus (kind "precedents") and keep only decisions whose source
    has verified rights to the full text under a compatible licence. Raises CorpusError."""
    corpus = load_corpus(corpus_dir, KIND)
    m = corpus.manifest
    cite = {s.source_id: s.citation for s in m.sources}
    kept: dict[str, DecisionRecord] = {}
    excluded = [
        Excluded(rid, cite.get(rid, rid), _reason(why)) for rid, why in corpus.rejected.items()
    ]
    for raw in corpus.records:
        try:
            d = DecisionRecord.model_validate(raw)
        except ValueError:
            excluded.append(Excluded(str(raw.get("record_id", "?")), "?", "record_invalid"))
            continue
        why = _exclusion(m, d)
        if why is None and d.record_id != d.source_id:
            why = "record_invalid"
        if why is None:
            kept[d.record_id] = d
        else:
            excluded.append(Excluded(d.record_id, d.citation, why))
    return Bundle(
        m.corpus_id,
        f"{m.corpus_id} version {m.version}" + (" (synthetic)" if m.synthetic else ""),
        kept,
        {s.source_id: s.rights for s in m.sources if s.source_id in kept},
        {s.source_id: s.title for s in m.sources if s.source_id in kept},
        tuple(excluded),
    )


# ------------------------------------------------------------------------------- the index


def _snippet(text: str, spans: list[tuple[int, int]]) -> str:
    """The text around the first match, with every match in the window marked. Spans come
    from the RP04 verifier, so what is marked is what the grammar matched."""
    lo = max(0, spans[0][0] - SNIPPET_CONTEXT)
    hi = min(len(text), spans[0][1] + SNIPPET_CONTEXT)
    out, pos = [], lo
    for s, e in spans:
        if s < lo or e > hi:
            continue
        out += [text[pos:s], HL_OPEN, text[s:e], HL_CLOSE]
        pos = e
    out.append(text[pos:hi])
    return ("…" if lo else "") + "".join(out) + ("…" if hi < len(text) else "")


class Library:
    """A bundle plus its in-memory index, built the way the RP04 case index is: contentless FTS5
    tables `w` (words) and `g` (trigrams) next to a `docs` table, queried with the RP04 grammar
    (`textstyle_core.search`) whose matches the verifier then confirms. One lock: sqlite
    connections are not shared between threads."""

    def __init__(self, bundle: Bundle) -> None:
        self.bundle = bundle
        self._paras = {k: dict(v) for k, v in bundle.paragraphs.items()}
        self._lock = threading.Lock()
        db = sqlite3.connect(":memory:", check_same_thread=False)
        db.execute(
            "CREATE VIRTUAL TABLE w USING fts5(body, content='', "
            "tokenize='unicode61 remove_diacritics 0')"
        )
        db.execute("CREATE VIRTUAL TABLE g USING fts5(body, content='', tokenize='trigram')")
        db.execute(
            "CREATE TABLE docs (rowid INTEGER PRIMARY KEY, field TEXT NOT NULL, "
            "decision_id TEXT NOT NULL, number INTEGER NOT NULL, jurisdiction TEXT NOT NULL, "
            "decided_on TEXT NOT NULL)"
        )
        for did, d in bundle.decisions.items():
            for n, text in self._paras[did].items():
                c = db.execute(
                    "INSERT INTO docs (field, decision_id, number, jurisdiction, decided_on) "
                    "VALUES ('text', ?, ?, ?, ?)",
                    (did, n, d.jurisdiction, d.decided_on.isoformat()),
                )
                db.execute("INSERT INTO w (rowid, body) VALUES (?, ?)", (c.lastrowid, text))
                db.execute("INSERT INTO g (rowid, body) VALUES (?, ?)", (c.lastrowid, text))
        self._db = db

    def search(
        self, query: str, jurisdiction: str | None, start: date | None, end: date | None
    ) -> list[tuple[str, int, str]]:
        try:
            node = parse_query(query, frozenset({"text"}))
        except QueryError as e:
            raise ApiError(
                400, e.kind, f"The query was refused at character {e.position + 1} ({e.reason})."
            ) from None
        sql, params = compile_sql(node)
        where, args = [f"rowid IN ({sql})"], list(params)
        for clause, value in (
            ("jurisdiction = ?", jurisdiction),
            ("decided_on >= ?", start.isoformat() if start else None),
            ("decided_on <= ?", end.isoformat() if end else None),
        ):
            if value:
                where.append(clause)
                args.append(value)
        with self._lock:
            rows = self._db.execute(
                "SELECT decision_id, number FROM docs WHERE " + " AND ".join(where) + " "
                "ORDER BY decided_on DESC, decision_id, number",
                args,
            ).fetchall()
        out = []
        for did, n in rows:
            text = self._paras[did][n]
            spans = evaluate(node, "text", tokenize(text))
            if spans:  # the verifier is the authority; the index only narrows
                out.append((str(did), int(n), _snippet(text, spans)))
        return out


class _Cache:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._key: tuple[str, int, int] | None = None
        self._lib: Library | None = None

    def get(self, corpus_dir: Path) -> Library:
        mp = corpus_dir / "manifest.json"
        try:
            st = mp.stat()
        except OSError as exc:
            raise ApiError(
                404, "precedents_unavailable", "No precedent corpus is available."
            ) from exc
        key = (str(corpus_dir), st.st_mtime_ns, st.st_size)
        with self._lock:
            if self._key != key or self._lib is None:
                try:
                    self._lib = Library(build_bundle(corpus_dir))
                except CorpusError as exc:
                    raise ApiError(
                        422, "unusable_content", "The precedent corpus manifest is not valid."
                    ) from exc
                self._key = key
            return self._lib


_CACHE = _Cache()


def default_precedents_dir() -> Path | None:
    import os

    env = os.environ.get(PRECEDENTS_DIR_ENV)
    return Path(env) if env else None


def _library(request: Request) -> Library:
    d: Path | None = request.app.state.precedents_dir
    if d is None:
        raise ApiError(404, "precedents_unavailable", "No precedent corpus is available.")
    return _CACHE.get(d)


# ------------------------------------------------------------------------------- the API


class PrecedentSourceOut(BaseModel):
    description: str
    uri: str | None
    retrieved_on: date
    local_pointer: str  # corpus-relative path of the stored decision file


class PrecedentLicenseOut(BaseModel):
    license_id: str
    rights_status: str
    stored_form: str
    terms: str


class PrecedentDecisionMeta(BaseModel):
    decision_id: str
    case_name: str
    citation: str
    court: str
    jurisdiction: str
    decided_on: date


class PrecedentExcludedOut(BaseModel):
    decision_id: str
    citation: str
    reason: str


class PrecedentCollectionResponse(BaseModel):
    corpus_id: str
    description: str
    notice: str
    n_bundled: int
    n_excluded: int
    jurisdictions: list[str]
    decisions: list[PrecedentDecisionMeta]
    excluded: list[PrecedentExcludedOut]


class PrecedentSearchRequest(BaseModel):
    query: Annotated[str, Field(min_length=1, max_length=MAX_QUERY_CHARS)]
    jurisdiction: Annotated[str, Field(min_length=1, max_length=400)] | None = None
    decided_from: date | None = None
    decided_to: date | None = None


class PrecedentHit(BaseModel):
    paragraph: int
    pinpoint: str  # e.g. "[2024] FHC 31 at [3]"
    snippet: str  # match marked with U+27E6 / U+27E7


class PrecedentDecisionHits(PrecedentDecisionMeta):
    hits: list[PrecedentHit]
    n_hits: int


class PrecedentSearchResponse(BaseModel):
    notice: str
    n_decisions: int
    n_paragraphs: int
    results: list[PrecedentDecisionHits]


class PrecedentParagraphOut(BaseModel):
    number: int
    pinpoint: str
    text: str


class PrecedentDecisionResponse(PrecedentDecisionMeta):
    notice: str
    source: PrecedentSourceOut
    license: PrecedentLicenseOut
    paragraphs: list[PrecedentParagraphOut]


def _meta(d: DecisionRecord) -> PrecedentDecisionMeta:
    return PrecedentDecisionMeta(
        decision_id=d.record_id,
        case_name=d.case_name,
        citation=d.citation,
        court=d.court,
        jurisdiction=d.jurisdiction,
        decided_on=d.decided_on,
    )


precedents_router = APIRouter(prefix="/v1/research/precedents", tags=["research"])


@precedents_router.get(
    "/collection", response_model=PrecedentCollectionResponse, responses=error_responses(404, 422)
)
def collection(request: Request) -> PrecedentCollectionResponse:
    b = _library(request).bundle
    metas = sorted(
        (_meta(d) for d in b.decisions.values()), key=lambda m: (m.decided_on, m.decision_id)
    )
    return PrecedentCollectionResponse(
        corpus_id=b.corpus_id,
        description=b.description,
        notice=NOT_ADVICE,
        n_bundled=len(metas),
        n_excluded=len(b.excluded),
        jurisdictions=sorted({m.jurisdiction for m in metas}),
        decisions=metas,
        excluded=[
            PrecedentExcludedOut(decision_id=e.decision_id, citation=e.citation, reason=e.reason)
            for e in b.excluded
        ],
    )


@precedents_router.post(
    "/search", response_model=PrecedentSearchResponse, responses=error_responses(400, 404, 422)
)
def search(body: PrecedentSearchRequest, request: Request) -> PrecedentSearchResponse:
    if body.decided_from and body.decided_to and body.decided_from > body.decided_to:
        raise ApiError(400, "malformed_request", "The start date is after the end date.")
    lib = _library(request)
    rows = lib.search(body.query, body.jurisdiction, body.decided_from, body.decided_to)
    grouped: dict[str, list[tuple[int, str]]] = {}
    for did, n, snip in rows:
        grouped.setdefault(did, []).append((n, snip))
    results = []
    for did, hits in grouped.items():  # rows are ordered by date, newest first
        d = lib.bundle.decisions[did]
        results.append(
            PrecedentDecisionHits(
                **_meta(d).model_dump(),
                n_hits=len(hits),
                hits=[
                    PrecedentHit(paragraph=n, pinpoint=f"{d.citation} at [{n}]", snippet=s)
                    for n, s in hits[:MAX_HITS_PER_DECISION]
                ],
            )
        )
    return PrecedentSearchResponse(
        notice=NOT_ADVICE, n_decisions=len(results), n_paragraphs=len(rows), results=results
    )


@precedents_router.get(
    "/decisions/{decision_id}",
    response_model=PrecedentDecisionResponse,
    responses=error_responses(404, 422),
)
def decision(decision_id: str, request: Request) -> PrecedentDecisionResponse:
    b = _library(request).bundle
    d = b.decisions.get(decision_id)  # an excluded or unknown id is the same 404
    if d is None:
        raise ApiError(404, "not_found", "Resource not found.")
    return PrecedentDecisionResponse(
        **_meta(d).model_dump(),
        notice=NOT_ADVICE,
        source=PrecedentSourceOut(
            description=b.titles[decision_id],
            uri=d.source_uri,
            retrieved_on=d.retrieved_on,
            local_pointer=d.source_pointer,
        ),
        license=PrecedentLicenseOut(
            license_id=d.license_id,
            rights_status=b.rights[decision_id].status,
            stored_form=b.rights[decision_id].stored_form,
            terms=b.rights[decision_id].basis,
        ),
        paragraphs=[
            PrecedentParagraphOut(
                number=p.number, pinpoint=f"{d.citation} at [{p.number}]", text=p.text
            )
            for p in d.paragraphs
        ],
    )
