"""ER05: search a local reference corpus of documented method failures and null results.

Read-only, metadata about published literature (never message text). The corpus directory comes
from `app.state.failure_corpus_dir` or TEXTSTYLE_FAILURE_CORPUS_DIR; with neither set, or with a
corpus that fails its manifest checks, every route answers status "unavailable" with a reason.
A record is served only when its source has verified rights (textstyle_core.reference_corpus).

Search: free text and `method` narrow by words; each `condition` (factor:value) must be stated by
the record with that exact value. A record that states a different value is counted as a
condition mismatch, one that does not state the factor as unstated; both are filtered out and the
counts are reported. `independence` keeps only the listed labels. No ranking beyond record id.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel
from textstyle_core.reference_corpus import CorpusError, LoadedCorpus, load_corpus
from textstyle_core.schemas.reference_corpus import (
    FailureSearchResponse,
    FailureSearchResult,
    MethodFailure,
)

from .errors import error_responses, not_found

CORPUS_DIR_ENV = "TEXTSTYLE_FAILURE_CORPUS_DIR"
KIND = "method_failures"

failures_router = APIRouter(prefix="/v1/research/failures", tags=["research"])


class FailureCorpusInfo(BaseModel):
    status: str  # "ok" | "unavailable"
    reason: str | None = None
    corpus_id: str | None = None
    corpus_version: str | None = None
    synthetic: bool = False
    n_records: int = 0
    n_rejected: int = 0  # records withheld because their source rights are not verified
    conditions: dict[str, list[str]] = {}  # factor -> values the corpus uses
    independence_labels: list[str] = []


def _corpus_dir(request: Request) -> Path | None:
    d = getattr(request.app.state, "failure_corpus_dir", None)
    if d is None and (env := os.environ.get(CORPUS_DIR_ENV)):
        d = Path(env)
    return Path(d) if d else None


def _load(request: Request) -> tuple[LoadedCorpus | None, list[MethodFailure], str | None]:
    d = _corpus_dir(request)
    if d is None:
        return None, [], "no failure corpus is configured"
    try:
        corpus = load_corpus(d, KIND)
    except CorpusError as exc:
        return None, [], str(exc)
    records: list[MethodFailure] = []
    for raw in corpus.records:
        try:
            rec = MethodFailure.model_validate(raw)
        except ValueError:
            corpus.rejected[str(raw.get("record_id", "?"))] = "record is invalid"
            continue
        if rec.passages:  # a result must resolve to a source passage
            records.append(rec)
        else:
            corpus.rejected[rec.record_id] = "record has no source passage"
    return corpus, sorted(records, key=lambda r: r.record_id), None


def _result(corpus: LoadedCorpus, rec: MethodFailure) -> FailureSearchResult:
    src = next(s for s in corpus.manifest.sources if s.source_id == rec.source_id)
    return FailureSearchResult(
        record=rec,
        source_title=src.title,
        source_citation=src.citation,
        rights_stored_form=src.rights.stored_form,
    )


def _words(*texts: str) -> str:
    return " ".join(texts).lower()


@failures_router.get("/corpus", response_model=FailureCorpusInfo)
def corpus_info(request: Request) -> FailureCorpusInfo:
    corpus, records, reason = _load(request)
    if corpus is None:
        return FailureCorpusInfo(status="unavailable", reason=reason)
    conds: dict[str, set[str]] = {}
    for r in records:
        for c in r.conditions:
            conds.setdefault(c.factor, set()).add(c.value)
    return FailureCorpusInfo(
        status="ok",
        corpus_id=corpus.manifest.corpus_id,
        corpus_version=corpus.manifest.version,
        synthetic=corpus.manifest.synthetic,
        n_records=len(records),
        n_rejected=len(corpus.rejected),
        conditions={k: sorted(v) for k, v in sorted(conds.items())},
        independence_labels=sorted({r.independence.label for r in records}),
    )


@failures_router.get(
    "/search", response_model=FailureSearchResponse, responses=error_responses(400)
)
def search(
    request: Request,
    q: Annotated[str, Query(max_length=200)] = "",
    method: Annotated[str, Query(max_length=200)] = "",
    condition: Annotated[list[str] | None, Query(max_length=10)] = None,
    independence: Annotated[list[str] | None, Query(max_length=6)] = None,
) -> FailureSearchResponse:
    corpus, records, reason = _load(request)
    if corpus is None:
        return FailureSearchResponse(
            corpus_id=None,
            corpus_version=None,
            synthetic=False,
            status="unavailable",
            reason=reason,
            searched=0,
            excluded_condition_mismatch=0,
            excluded_condition_unstated=0,
            results=[],
        )
    wanted: list[tuple[str, str]] = []
    for c in condition or []:
        factor, sep, value = c.partition(":")
        if sep and factor.strip() and value.strip():
            wanted.append((factor.strip().lower(), value.strip().lower()))
    tokens = q.lower().split()
    mfilter = method.strip().lower()
    labels = set(independence or [])
    mismatch = unstated = 0
    out: list[FailureSearchResult] = []
    for r in records:
        if mfilter and mfilter not in r.method.lower():
            continue
        hay = _words(r.method, r.claim, r.outcome, *(p.text for p in r.passages))
        if any(t not in hay for t in tokens):
            continue
        if labels and r.independence.label not in labels:
            continue
        states = {c.factor.lower(): c.value.lower() for c in r.conditions}
        bad = [(f, v) for f, v in wanted if f in states and states[f] != v]
        missing = [(f, v) for f, v in wanted if f not in states]
        if bad:
            mismatch += 1
            continue
        if missing:
            unstated += 1
            continue
        out.append(_result(corpus, r))
    return FailureSearchResponse(
        corpus_id=corpus.manifest.corpus_id,
        corpus_version=corpus.manifest.version,
        synthetic=corpus.manifest.synthetic,
        status="ok",
        searched=len(records),
        excluded_condition_mismatch=mismatch,
        excluded_condition_unstated=unstated,
        results=out,
    )


@failures_router.get(
    "/records/{record_id}", response_model=FailureSearchResult, responses=error_responses(404)
)
def get_record(record_id: str, request: Request) -> FailureSearchResult:
    """One record with its source and passages: where a search result resolves to."""
    corpus, records, _ = _load(request)
    if corpus is not None:
        for r in records:
            if r.record_id == record_id:
                return _result(corpus, r)
    raise not_found()
