"""Published judicial precedent explorer (review roadmap ER01): a local reference library.

Research and citation only. It is not case evidence (nothing here is added to a case) and it
makes no admissibility or outcome prediction. Decisions come from a corpus directory whose
manifest records each decision's source and redistribution terms (schemas/precedents.py).

Bundle rule: only a decision whose redistribution is "permitted" with a compatible licence id,
whose file matches the manifest's sha256 and which parses, is bundled. Every other decision is
listed as excluded with a reason, and its text is never read, indexed or served.

Search is a small private FTS5 index over the bundled paragraphs (in memory, rebuilt when the
manifest changes). Follow-up: when the RP04 search grammar and index land on main, replace this
index and the tiny query parser below with that implementation. Search is POST so the query is
never in a URL or an access log.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
import threading
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from textstyle_core.schemas.precedents import (
    COMPATIBLE_LICENSES,
    CorpusManifest,
    DecisionFile,
    ManifestDecision,
)

from .errors import ApiError, error_responses

PRECEDENTS_DIR_ENV = "TEXTSTYLE_PRECEDENTS_DIR"
MAX_TERMS = 12
MAX_QUERY_CHARS = 300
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
    reason: str  # redistribution_not_permitted | redistribution_unknown | incompatible_license
    #            | file_missing | hash_mismatch | file_invalid


@dataclass(frozen=True)
class Bundle:
    corpus_id: str
    description: str
    decisions: dict[str, ManifestDecision]
    paragraphs: dict[str, tuple[tuple[int, str], ...]]
    excluded: tuple[Excluded, ...]


def _license_reason(d: ManifestDecision) -> str | None:
    lic = d.license
    if lic.redistribution == "not_permitted":
        return "redistribution_not_permitted"
    if lic.redistribution != "permitted":
        return "redistribution_unknown"
    if lic.license_id not in COMPATIBLE_LICENSES:
        return "incompatible_license"
    return None


def build_bundle(corpus_dir: Path) -> Bundle:
    """Read the manifest and keep only decisions that may be redistributed. Raises ValueError."""
    root = corpus_dir.resolve()
    mpath = root / "manifest.json"
    try:
        manifest = CorpusManifest.model_validate_json(mpath.read_bytes())
    except (OSError, ValueError) as exc:
        raise ValueError("manifest_invalid") from exc
    kept: dict[str, ManifestDecision] = {}
    paras: dict[str, tuple[tuple[int, str], ...]] = {}
    excluded: list[Excluded] = []
    for d in manifest.decisions:
        reason = _license_reason(d)
        if reason is None:
            path = (root / d.file).resolve()
            if root not in path.parents or path.is_symlink() or not path.is_file():
                reason = "file_missing"
            else:
                raw = path.read_bytes()
                if hashlib.sha256(raw).hexdigest() != d.file_sha256:
                    reason = "hash_mismatch"
                else:
                    try:
                        df = DecisionFile.model_validate_json(raw)
                    except ValueError:
                        df = None
                    if df is None or df.decision_id != d.decision_id:
                        reason = "file_invalid"
                    else:
                        kept[d.decision_id] = d
                        paras[d.decision_id] = tuple((p.number, p.text) for p in df.paragraphs)
        if reason is not None:
            excluded.append(Excluded(d.decision_id, d.citation, reason))
    return Bundle(manifest.corpus_id, manifest.description, kept, paras, tuple(excluded))


# ------------------------------------------------------------------------------- the index


def fts_query(text: str) -> str | None:
    """Terms and "quoted phrases", all required. Operators and punctuation are never passed on."""
    terms: list[str] = []
    for m in re.finditer(r'"([^"]*)"|(\S+)', text[:MAX_QUERY_CHARS]):
        words = re.findall(r"\w+", m.group(1) if m.group(1) is not None else m.group(2))
        if words:
            terms.append('"' + " ".join(words) + '"')
    if not terms or len(terms) > MAX_TERMS:
        return None
    return " ".join(terms)


class Library:
    """A bundle plus its in-memory FTS5 index. One lock: sqlite connections are not shared."""

    def __init__(self, bundle: Bundle) -> None:
        self.bundle = bundle
        self._lock = threading.Lock()
        self._db = sqlite3.connect(":memory:", check_same_thread=False)
        self._db.execute(
            "CREATE TABLE d(decision_id TEXT PRIMARY KEY, jurisdiction TEXT, decided_on TEXT)"
        )
        self._db.execute(
            "CREATE VIRTUAL TABLE p USING fts5(decision_id UNINDEXED, number UNINDEXED, text, "
            "tokenize='unicode61 remove_diacritics 2')"
        )
        for did, d in bundle.decisions.items():
            self._db.execute(
                "INSERT INTO d VALUES (?,?,?)", (did, d.jurisdiction, d.decided_on.isoformat())
            )
            self._db.executemany(
                "INSERT INTO p(decision_id, number, text) VALUES (?,?,?)",
                [(did, n, t) for n, t in bundle.paragraphs[did]],
            )

    def search(
        self, query: str, jurisdiction: str | None, start: date | None, end: date | None
    ) -> list[tuple[str, int, str]]:
        match = fts_query(query)
        if match is None:
            raise ApiError(400, "malformed_request", "Enter between 1 and 12 search terms.")
        sql = (
            f"SELECT p.decision_id, p.number, snippet(p, 2, '{HL_OPEN}', '{HL_CLOSE}', '…', 40) "
            "FROM p JOIN d ON d.decision_id = p.decision_id WHERE p MATCH ?"
        )
        args: list[Any] = [match]
        if jurisdiction:
            sql += " AND d.jurisdiction = ?"
            args.append(jurisdiction)
        if start:
            sql += " AND d.decided_on >= ?"
            args.append(start.isoformat())
        if end:
            sql += " AND d.decided_on <= ?"
            args.append(end.isoformat())
        sql += " ORDER BY d.decided_on DESC, p.decision_id, CAST(p.number AS INTEGER)"
        with self._lock:
            rows = self._db.execute(sql, args).fetchall()
        return [(str(a), int(b), str(c)) for a, b, c in rows]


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
                except ValueError as exc:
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


class SourceOut(BaseModel):
    kind: str
    description: str
    uri: str | None
    retrieved_on: date
    local_pointer: str  # corpus-relative path of the stored decision file


class LicenseOut(BaseModel):
    license_id: str
    redistribution: str
    terms: str


class DecisionMeta(BaseModel):
    decision_id: str
    case_name: str
    citation: str
    court: str
    jurisdiction: str
    decided_on: date


class ExcludedOut(BaseModel):
    decision_id: str
    citation: str
    reason: str


class CollectionResponse(BaseModel):
    corpus_id: str
    description: str
    notice: str
    n_bundled: int
    n_excluded: int
    jurisdictions: list[str]
    decisions: list[DecisionMeta]
    excluded: list[ExcludedOut]


class SearchRequest(BaseModel):
    query: Annotated[str, Field(min_length=1, max_length=MAX_QUERY_CHARS)]
    jurisdiction: Annotated[str, Field(min_length=1, max_length=400)] | None = None
    decided_from: date | None = None
    decided_to: date | None = None


class Hit(BaseModel):
    paragraph: int
    pinpoint: str  # e.g. "[2024] FHC 31 at [3]"
    snippet: str  # match marked with U+27E6 / U+27E7


class DecisionHits(DecisionMeta):
    hits: list[Hit]
    n_hits: int


class SearchResponse(BaseModel):
    notice: str
    n_decisions: int
    n_paragraphs: int
    results: list[DecisionHits]


class ParagraphOut(BaseModel):
    number: int
    pinpoint: str
    text: str


class DecisionResponse(DecisionMeta):
    notice: str
    source: SourceOut
    license: LicenseOut
    paragraphs: list[ParagraphOut]


def _meta(d: ManifestDecision) -> DecisionMeta:
    return DecisionMeta(
        decision_id=d.decision_id,
        case_name=d.case_name,
        citation=d.citation,
        court=d.court,
        jurisdiction=d.jurisdiction,
        decided_on=d.decided_on,
    )


precedents_router = APIRouter(prefix="/v1/research/precedents", tags=["research"])


@precedents_router.get(
    "/collection", response_model=CollectionResponse, responses=error_responses(404, 422)
)
def collection(request: Request) -> CollectionResponse:
    b = _library(request).bundle
    metas = sorted(
        (_meta(d) for d in b.decisions.values()), key=lambda m: (m.decided_on, m.decision_id)
    )
    return CollectionResponse(
        corpus_id=b.corpus_id,
        description=b.description,
        notice=NOT_ADVICE,
        n_bundled=len(metas),
        n_excluded=len(b.excluded),
        jurisdictions=sorted({m.jurisdiction for m in metas}),
        decisions=metas,
        excluded=[
            ExcludedOut(decision_id=e.decision_id, citation=e.citation, reason=e.reason)
            for e in b.excluded
        ],
    )


@precedents_router.post(
    "/search", response_model=SearchResponse, responses=error_responses(400, 404, 422)
)
def search(body: SearchRequest, request: Request) -> SearchResponse:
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
            DecisionHits(
                **_meta(d).model_dump(),
                n_hits=len(hits),
                hits=[
                    Hit(paragraph=n, pinpoint=f"{d.citation} at [{n}]", snippet=s)
                    for n, s in hits[:MAX_HITS_PER_DECISION]
                ],
            )
        )
    return SearchResponse(
        notice=NOT_ADVICE, n_decisions=len(results), n_paragraphs=len(rows), results=results
    )


@precedents_router.get(
    "/decisions/{decision_id}", response_model=DecisionResponse, responses=error_responses(404, 422)
)
def decision(decision_id: str, request: Request) -> DecisionResponse:
    b = _library(request).bundle
    d = b.decisions.get(decision_id)  # an excluded or unknown id is the same 404
    if d is None:
        raise ApiError(404, "not_found", "Resource not found.")
    return DecisionResponse(
        **_meta(d).model_dump(),
        notice=NOT_ADVICE,
        source=SourceOut(**d.source.model_dump(), local_pointer=d.file),
        license=LicenseOut(**d.license.model_dump()),
        paragraphs=[
            ParagraphOut(number=n, pinpoint=f"{d.citation} at [{n}]", text=t)
            for n, t in b.paragraphs[decision_id]
        ],
    )
