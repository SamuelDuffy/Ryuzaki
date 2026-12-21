"""SR02: typed text chunks with coverage, and the explicit Hybrid development mode.

Development smoke only (SR01 v1.0, Claude handoff step 2): the Harbour Dispatch demo plus
harbour_mixed, as RP04's exact-search tests seed it, and the deterministic `synthetic-hash-v1`
embedding (a lexical stand-in). These tests check contracts, positions, incremental builds,
policy canaries and Exact parity; they supply no retrieval effectiveness evidence. Synthetic only.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, ClassVar

import numpy as np
import numpy.typing as npt
import pytest
from fastapi.testclient import TestClient
from ryuzaki_api import semantic_search
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.settings import Settings
from ryuzaki_api.transport_semantic import HYBRID_GATE
from ryuzaki_core.schemas.text_chunks import TextChunk
from ryuzaki_core.search.chunks import SyntheticHashEmbedder

from .conftest import FakeClock
from .test_case_search import (
    OCR_TEXT,
    PLANTED,
    QUERIES,
    SEED,
    SX,
    _approve,
    _rows,
    _search,
    _upload_ocr,
)

OCR = SX["derivative_text"]["match_source"]
OCR_FILE = SX["derivative_text"]["file_id"]
SEMANTIC_QUERY = OCR_TEXT.lower()
"""All words of the approved OCR derivative, unquoted: routed to Hybrid, not Exact."""


class CountingEmbedder(SyntheticHashEmbedder):
    calls: ClassVar[list[int]] = []

    def embed(self, texts: Sequence[str]) -> npt.NDArray[np.float32]:
        CountingEmbedder.calls.append(len(texts))
        return super().embed(texts)


@pytest.fixture(autouse=True)
def counting(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    CountingEmbedder.calls = []
    monkeypatch.setitem(semantic_search.EMBEDDERS, "synthetic-hash-v1", CountingEmbedder)
    return CountingEmbedder.calls


@pytest.fixture
def audit_path(tmp_path: Path) -> Path:
    return tmp_path / "audit.jsonl"


@pytest.fixture
def store_dir(tmp_path: Path) -> Path:
    return tmp_path / "store"


def _client(
    make_client: Callable[..., TestClient],
    store_dir: Path,
    audit_path: Path,
    clock: FakeClock,
    **settings: Any,
) -> TestClient:
    return make_client(
        settings=Settings(cases_dir=store_dir, **settings), audit=AuditLog(clock, audit_path)
    )


@pytest.fixture
def cc(
    make_client: Callable[..., TestClient], store_dir: Path, audit_path: Path, clock: FakeClock
) -> TestClient:
    return _client(
        make_client,
        store_dir,
        audit_path,
        clock,
        chunk_embedder="synthetic-hash-v1",
        hybrid_development=True,
    )


@pytest.fixture
def case_id(cc: TestClient) -> str:
    cid: str = SEED.seed_case(cc)
    SEED.seed_mixed(cc, cid)
    return cid


def _build(cc: TestClient, case_id: str) -> dict[str, Any]:
    r = cc.post(f"/v1/cases/{case_id}/search/chunks/jobs")
    assert r.status_code == 201, r.text
    body: dict[str, Any] = r.json()
    return body


def _coverage(cc: TestClient, case_id: str) -> dict[str, Any]:
    r = cc.get(f"/v1/cases/{case_id}/search/chunks/coverage")
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def _hybrid(cc: TestClient, case_id: str, query: str, **extra: Any) -> dict[str, Any]:
    r = cc.post(
        f"/v1/cases/{case_id}/search/hybrid", json={"mode": "hybrid", "query": query, **extra}
    )
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def _chunks(store_dir: Path, case_id: str) -> list[TextChunk]:
    db = sqlite3.connect(store_dir / case_id / "index" / "chunks.sqlite")
    try:
        return [
            TextChunk.model_validate_json(r[0]) for r in db.execute("SELECT record FROM chunks")
        ]
    finally:
        db.close()


def _by_type(cov: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for row in cov["rows"]:
        assert row["language"] == "unknown"  # no language is recorded: never guessed
        out[row["source_type"]] = row
    return out


# -- chunks and coverage ----------------------------------------------------------------------


def test_chunks_are_typed_positions_on_the_evidence_refs(
    cc: TestClient, case_id: str, store_dir: Path
) -> None:
    _approve(cc, case_id)
    job = _build(cc, case_id)
    assert job["record_version"] == "text-chunk-v1"
    assert job["embedder"]["synthetic"] is True
    assert job["n_failed"] == 0 and job["n_reused"] == 0 and job["n_removed"] == 0
    chunks = _chunks(store_dir, case_id)
    assert chunks
    rows = {r["artifact_id"]: r for r in _rows(cc, case_id, "")}
    for c in chunks:
        # The ref is the Evidence row's own: the citation opens the intended original.
        assert c.ref.model_dump(mode="json") == rows[c.artifact_id]["ref"]
        assert c.ref.case_id == case_id
        assert (c.source_type == "ocr") == (c.derivative_id is not None)
        assert c.extraction == ("ocr" if c.derivative_id else "original")
        assert c.language is None and c.extraction_confidence is None
        if c.source_type == "ocr":
            assert c.regions and c.match_source == OCR and c.ref.file_id == OCR_FILE
    types = {c.source_type for c in chunks}
    assert types == {"message", "record", "ocr"}
    # The same unit hash exact search reports: offsets are valid against the same text.
    got = _search(cc, case_id, QUERIES["S1-literal"]["query"])
    views = {(h["artifact_id"], h["field"]): h["view_sha256"] for h in got["hits"]}
    for c in chunks:
        if (c.artifact_id, c.field) in views:
            assert c.view_sha256 == views[(c.artifact_id, c.field)]
    # Neighbouring context stays inside one source and field.
    by_id = {(c.artifact_id, c.field): c for c in chunks}
    for c in chunks:
        if c.next_artifact_id is not None:
            nxt = by_id.get((c.next_artifact_id, c.field))
            assert nxt is None or nxt.ref.file_id == c.ref.file_id

    cov = _by_type(_coverage(cc, case_id))
    assert set(cov) >= {"message", "record", "ocr", "image"}
    assert cov["image"]["sources_unsupported"] == cov["image"]["sources_available"] == 1
    for t in ("message", "record", "ocr"):
        assert cov[t]["sources_indexed"] == cov[t]["sources_available"]
        assert cov[t]["sources_pending"] == cov[t]["sources_failed"] == 0
        assert cov[t]["n_chunks"] >= cov[t]["units_indexed"] > 0
    assert sum(r["n_chunks"] for r in cov.values()) == len(chunks)


def test_builds_are_incremental(cc: TestClient, case_id: str, counting: list[int]) -> None:
    first = _build(cc, case_id)
    assert first["n_built"] > 0 and counting
    assert _coverage(cc, case_id)["n_sources_pending"] == 0
    counting.clear()
    again = _build(cc, case_id)
    assert again["n_built"] == again["n_rebuilt"] == 0
    assert again["n_reused"] == len(first["sources"])
    assert counting == []  # nothing embedded again
    # An approved derivative is the only new source: pending until built, then built alone.
    _approve(cc, case_id)
    cov = _coverage(cc, case_id)
    assert cov["n_sources_pending"] == 1 and _by_type(cov)["ocr"]["sources_pending"] == 1
    third = _build(cc, case_id)
    built = [s for s in third["sources"] if s["action"] == "built"]
    assert [(s["file_id"], s["source_type"]) for s in built] == [(OCR_FILE, "ocr")]
    assert third["n_reused"] == len(first["sources"])
    jobs = cc.get(f"/v1/cases/{case_id}/search/chunks/jobs").json()["jobs"]
    assert [j["job_id"] for j in jobs] == [third["job_id"], again["job_id"], first["job_id"]]


def test_without_an_embedding_chunks_have_no_vectors(
    make_client: Callable[..., TestClient], store_dir: Path, audit_path: Path, clock: FakeClock
) -> None:
    cc = _client(make_client, store_dir, audit_path, clock, hybrid_development=True)
    cid: str = SEED.seed_case(cc)
    job = _build(cc, cid)
    assert job["embedder"] is None and job["n_built"] > 0
    db = sqlite3.connect(store_dir / cid / "index" / "chunks.sqlite")
    assert db.execute("SELECT COUNT(*) FROM chunks WHERE vector IS NOT NULL").fetchone() == (0,)
    got = _hybrid(cc, cid, "harbour dispatch")
    sem = got["channels"][1]
    assert sem["state"] == "unavailable" and "No embedding model" in sem["reason"]
    assert sem["shortfall"] == sem["depth"] == 100


# -- hybrid -----------------------------------------------------------------------------------


def test_hybrid_is_off_unless_development_is_switched_on(
    make_client: Callable[..., TestClient], store_dir: Path, audit_path: Path, clock: FakeClock
) -> None:
    cc = _client(make_client, store_dir, audit_path, clock, chunk_embedder="synthetic-hash-v1")
    cid: str = SEED.seed_case(cc)
    r = cc.post(f"/v1/cases/{cid}/search/hybrid", json={"mode": "hybrid", "query": "harbour"})
    assert r.status_code == 409 and r.json()["code"] == "hybrid_disabled"
    assert "SR01" in r.json()["message"]
    bad = cc.post(f"/v1/cases/{cid}/search/hybrid", json={"query": "harbour"})
    assert bad.status_code in (400, 422)  # the mode is explicit


@pytest.mark.parametrize("name", ["S2-phrase"])
def test_literal_identifier_queries_route_to_exact_with_parity(
    cc: TestClient, case_id: str, name: str
) -> None:
    _approve(cc, case_id)
    _build(cc, case_id)
    q = QUERIES[name]["query"]
    exact = _search(cc, case_id, q)
    got = _hybrid(cc, case_id, q)
    assert got["route"] == "exact"
    assert got["channels"][1]["state"] == "not_run"
    assert [r["artifact_id"] for r in got["results"]] == list(
        dict.fromkeys(h["artifact_id"] for h in exact["hits"])
    )
    assert all(r["semantic_rank"] is None for r in got["results"])


def test_hybrid_results_cite_original_positions(
    cc: TestClient, case_id: str, store_dir: Path
) -> None:
    _approve(cc, case_id)
    _build(cc, case_id)
    got = _hybrid(cc, case_id, SEMANTIC_QUERY)
    assert got["route"] == "hybrid" and got["validation"] == "unvalidated"
    assert got["versions"]["protocol"] == "SR01 v1.0" and got["versions"]["rrf_k"] == 60
    assert got["versions"]["branch_depth"] == got["versions"]["final_cap"] == 100
    assert len(got["results"]) <= got["versions"]["reviewer_depth"] == 25
    lex, sem = got["channels"]
    assert lex["state"] == "used" and sem["state"] == "used"
    assert sem["shortfall"] == 100 - sem["n_candidates"]
    assert got["n_unverified"] == 0 and got["n_sources_pending"] == 0
    assert got["n_citations_unavailable"] == 0
    rows = {r["artifact_id"]: r for r in _rows(cc, case_id, "")}
    chunks = {c.chunk_id: c for c in _chunks(store_dir, case_id)}
    assert [r["rank"] for r in got["results"]] == list(range(1, len(got["results"]) + 1))
    scores = [r["rrf_score"] for r in got["results"]]
    assert scores == sorted(scores, reverse=True)
    ocr_semantic = False
    for r in got["results"]:
        assert r["ref"] == rows[r["artifact_id"]]["ref"]
        assert r["citations"]
        for c in r["citations"]:
            assert c["ref"] == r["ref"] and 0 <= c["start"] < c["end"]
            assert c["opens_with"]  # resolved by the shared citation resolver
            if c["channel"] == "semantic":
                ch = chunks[c["chunk_id"]]
                assert (c["start"], c["end"], c["view_sha256"]) == (
                    ch.start,
                    ch.end,
                    ch.view_sha256,
                )
                assert r["semantic_similarity"] is not None and r["n_windows_matched"] >= 1
                if c["match_source"] == OCR:
                    ocr_semantic = True
                    assert c["regions"] and c["derivative"]["approved_seq"] > 0
    assert ocr_semantic
    # Same inputs, same id and the same list (deterministic tiebreak).
    again = _hybrid(cc, case_id, SEMANTIC_QUERY)
    assert again["hybrid_id"] == got["hybrid_id"] and again["results"] == got["results"]


def test_stale_snapshot_and_changed_case(cc: TestClient, case_id: str, store_dir: Path) -> None:
    _build(cc, case_id)
    old = _hybrid(cc, case_id, SEMANTIC_QUERY)
    stale = cc.post(
        f"/v1/cases/{case_id}/search/hybrid",
        json={"mode": "hybrid", "query": SEMANTIC_QUERY, "snapshot_id": "0" * 32},
    )
    assert stale.status_code == 409
    # An exhibit leaves the case: its chunks go at once and no result cites it.
    gone = "E10"
    assert any(c.ref.file_id == gone for c in _chunks(store_dir, case_id))
    assert cc.delete(f"/v1/cases/{case_id}/files/{gone}").status_code in (200, 204)
    assert not any(c.ref.file_id == gone for c in _chunks(store_dir, case_id))
    now = _hybrid(cc, case_id, SEMANTIC_QUERY)
    assert now["snapshot"]["snapshot_id"] != old["snapshot"]["snapshot_id"]
    assert now["hybrid_id"] != old["hybrid_id"]
    assert all(c["ref"]["file_id"] != gone for r in now["results"] for c in r["citations"])
    stale_old = cc.post(
        f"/v1/cases/{case_id}/search/hybrid",
        json={
            "mode": "hybrid",
            "query": SEMANTIC_QUERY,
            "snapshot_id": old["snapshot"]["snapshot_id"],
        },
    )
    assert stale_old.status_code == 409


def test_revoked_and_unapproved_derivatives_never_reach_hybrid(
    cc: TestClient, case_id: str, store_dir: Path
) -> None:
    pending = _upload_ocr(cc, case_id)  # the restricted canary: uploaded, never approved
    _build(cc, case_id)
    assert not any(c.derivative_id for c in _chunks(store_dir, case_id))
    got = _hybrid(cc, case_id, SEMANTIC_QUERY)
    assert all(c["match_source"] != OCR for r in got["results"] for c in r["citations"])
    ok = cc.post(f"/v1/cases/{case_id}/artifacts/derivatives/{pending['derivative_id']}/approve")
    assert ok.status_code == 200
    _build(cc, case_id)
    assert any(c.derivative_id for c in _chunks(store_dir, case_id))
    r = cc.post(f"/v1/cases/{case_id}/artifacts/derivatives/{pending['derivative_id']}/revoke")
    assert r.status_code == 200
    # Gone from the chunk store at once, before any build.
    db = sqlite3.connect(store_dir / case_id / "index" / "chunks.sqlite")
    assert db.execute("SELECT COUNT(*) FROM chunks WHERE derivative_id != ''").fetchone() == (0,)
    assert db.execute("SELECT COUNT(*) FROM sources WHERE derivative_id != ''").fetchone() == (0,)
    after = _hybrid(cc, case_id, SEMANTIC_QUERY)
    assert all(c["match_source"] != OCR for r in after["results"] for c in r["citations"])
    assert "ocr" not in _by_type(_coverage(cc, case_id))


def test_other_cases_chunks_never_cross(cc: TestClient, case_id: str, store_dir: Path) -> None:
    _approve(cc, case_id)
    _build(cc, case_id)
    other: str = SEED.seed_case(cc, name="Other synthetic case")
    _build(cc, other)
    got = _hybrid(cc, other, SEMANTIC_QUERY)
    assert all(c["ref"]["case_id"] == other for r in got["results"] for c in r["citations"])
    assert all(c.ref.case_id == other for c in _chunks(store_dir, other))
    assert not any(c.derivative_id for c in _chunks(store_dir, other))


def test_no_planted_term_in_logs_audit_store_or_responses(
    cc: TestClient,
    case_id: str,
    audit_path: Path,
    store_dir: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    _approve(cc, case_id)
    bodies = [json.dumps(_build(cc, case_id)), json.dumps(_coverage(cc, case_id))]
    bodies.append(cc.get(f"/v1/cases/{case_id}/search/chunks/jobs").text)
    for q in [SEMANTIC_QUERY, *(x["query"] for x in QUERIES.values())]:
        bodies.append(json.dumps(_hybrid(cc, case_id, q)))
    events = [e for e in cc.get(f"/v1/cases/{case_id}/history").json()["events"]]
    assert any(e["event"] == "chunk_index_built" for e in events)
    assert any(e["event"] == "hybrid_search_run" for e in events)
    logs = "\n".join(r.getMessage() for r in caplog.records).lower()
    trail = audit_path.read_text(encoding="utf-8").lower()
    db = sqlite3.connect(store_dir / case_id / "index" / "chunks.sqlite")
    records = "\n".join(r[0] for r in db.execute("SELECT record FROM chunks")).lower()
    for w in PLANTED:
        assert w not in logs, "a planted term reached the logs"
        assert w not in trail, "a planted term reached the audit trail"
        assert w not in records, "a planted term reached the chunk store"
        for b in bodies:
            # The fixed `gate` key and sentence are this route's own words, not case text.
            fixed = b.replace(json.dumps(HYBRID_GATE)[1:-1], "").replace('"gate"', "")
            assert w not in fixed.lower(), "a planted term reached a response"
