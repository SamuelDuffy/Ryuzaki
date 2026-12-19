"""RP04: indexed case search, the derivative store and their audit.

The case is the Harbour Dispatch demo (E1-E6) plus harbour_mixed (E7 PNG, E8 door-controller
log, E9 unsupported, E10 chat), seeded by `scripts/seed_demo_case.py --mixed`, with the E7 OCR
sidecar uploaded and approved through the derivative store. The oracle is the fixture's
`search_expected.json`: queries, terms, result sets and spans are read from it, never written
here. Synthetic only.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import sqlite3
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings
from textstyle_core.search import tokenize

from .conftest import FakeClock

ROOT = Path(__file__).resolve().parents[2]
MIXED = ROOT / "tests" / "fixtures" / "synthetic_only" / "harbour_mixed"
SX: dict[str, Any] = json.loads((MIXED / "search_expected.json").read_text(encoding="utf-8"))
QUERIES: dict[str, dict[str, Any]] = SX["queries"]
OCR_BYTES = (MIXED / "E7-ocr.json").read_bytes()
OCR_TEXT: str = SX["derivative_text"]["text"]
PLANTED = sorted(
    {
        w.text
        for q in QUERIES.values()
        for w in tokenize(q["query"])
        if len(w.text) > 2 and w.text.upper() not in ("AND", "OR", "NOT")
    }
    | {w.text for w in tokenize(OCR_TEXT)}
    | {h["matched"].lower() for q in QUERIES.values() for h in q["hits"]}
)
"""Every planted word (and matched string), lower case, read from the fixture."""


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SEED = _script("seed_demo_case")


@pytest.fixture
def audit_path(tmp_path: Path) -> Path:
    return tmp_path / "audit.jsonl"


@pytest.fixture
def store_dir(tmp_path: Path) -> Path:
    return tmp_path / "store"


@pytest.fixture
def cc(
    make_client: Callable[..., TestClient], store_dir: Path, audit_path: Path, clock: FakeClock
) -> TestClient:
    return make_client(settings=Settings(cases_dir=store_dir), audit=AuditLog(clock, audit_path))


@pytest.fixture
def case_id(cc: TestClient) -> str:
    cid: str = SEED.seed_case(cc)
    SEED.seed_mixed(cc, cid)
    return cid


def _rows(cc: TestClient, case_id: str, query: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    cursor = None
    while True:
        q = f"{query}&limit=200" + (f"&cursor={cursor}" if cursor else "")
        r = cc.get(f"/v1/cases/{case_id}/artifacts?{q}")
        assert r.status_code == 200, r.text
        out += r.json()["rows"]
        cursor = r.json()["next_cursor"]
        if cursor is None:
            return out


def _image_ref(cc: TestClient, case_id: str) -> dict[str, Any]:
    file_id = SX["derivative_text"]["file_id"]
    ref: dict[str, Any] = _rows(cc, case_id, f"file_id={file_id}")[0]["ref"]
    return ref


def _upload_ocr(cc: TestClient, case_id: str, data: bytes = OCR_BYTES) -> dict[str, Any]:
    r = cc.post(
        f"/v1/cases/{case_id}/artifacts/derivatives",
        files={"file": ("sidecar.json", data, "application/json")},
        data={"ref": json.dumps(_image_ref(cc, case_id))},
    )
    assert r.status_code == 201, r.text
    body: dict[str, Any] = r.json()
    return body


def _approve(cc: TestClient, case_id: str) -> dict[str, Any]:
    d = _upload_ocr(cc, case_id)
    r = cc.post(f"/v1/cases/{case_id}/artifacts/derivatives/{d['derivative_id']}/approve")
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def _search(cc: TestClient, case_id: str, query: str, **extra: Any) -> dict[str, Any]:
    r = cc.post(f"/v1/cases/{case_id}/search", json={"query": query, **extra})
    assert r.status_code == 200, r.status_code
    body: dict[str, Any] = r.json()
    return body


def _history(cc: TestClient, case_id: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = cc.get(f"/v1/cases/{case_id}/history").json()["events"]
    return events


def _locator_matches(expected: dict[str, Any], hit: dict[str, Any], row: dict[str, Any]) -> bool:
    loc = hit["ref"]["locator"]
    if "row_index" in expected:
        return bool(
            loc["kind"] == "message"
            and loc["row_index"] == expected["row_index"]
            and row["native_id"] == expected["native_id"]
        )
    if "record_index" in expected:
        return all(loc.get(k) == v for k, v in expected.items())
    return bool(loc["kind"] == expected["kind"])


def _polygon(points: list[dict[str, int]]) -> list[tuple[int, int]]:
    return [(p["x"], p["y"]) for p in points]


# -- exact result sets and spans ----------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(QUERIES))
def test_exact_result_sets_and_spans(cc: TestClient, case_id: str, name: str) -> None:
    exp = QUERIES[name]
    _approve(cc, case_id)
    got = _search(cc, case_id, exp["query"])
    assert got["n_hits"] == exp["n_hits"]
    assert got["n_artifacts_hit"] == exp["n_artifacts_hit"]
    by_source: dict[str, int] = {}
    for c in got["facets"]["by_source"]:
        by_source[c["match_source"]] = by_source.get(c["match_source"], 0) + c["n_hits"]
    assert by_source == exp["hits_by_match_source"]

    # The Evidence table filtered to the run lists exactly the expected artifacts.
    listed = _rows(cc, case_id, f"search_id={got['search_id']}")
    rows = {r["artifact_id"]: r for r in listed}
    assert len(listed) == len(exp["artifacts"])
    for a in exp["artifacts"]:
        assert any(
            r["ref"]["file_id"] == a["file_id"] and _locator_matches(a["locator"], r, r)
            for r in listed
        ), a
    hit_ids = {h["artifact_id"] for h in got["hits"]}
    assert hit_ids == set(rows)

    # Every expected span, exactly (offsets, words, polygons), and nothing else.
    assert len(got["hits"]) == len(exp["hits"])
    for e in exp["hits"]:
        match = [
            h
            for h in got["hits"]
            if h["ref"]["file_id"] == e["file_id"]
            and h["match_source"] == e["match_source"]
            and _locator_matches(e["locator"], h, rows[h["artifact_id"]])
            and (h["start"], h["end"]) == (e["char_start"], e["char_end"])
        ]
        assert len(match) == 1, e["match_source"]
        h = match[0]
        if e["match_source"] == SX["derivative_text"]["match_source"]:
            assert h["word_indexes"] == e["word_indexes"]
            assert [_polygon(r["region"]["points"]) for r in h["regions"]] == [
                _polygon(p) for p in e["regions"]
            ]
            assert h["derivative"]["engine"] and h["derivative"]["approved_seq"] > 0
        else:
            assert h["regions"] is None and h["derivative"] is None

    # NOT: a unit that matched every positive term but a negated one is not listed.
    for x in exp["excluded_by_not"]:
        assert not any(
            h["ref"]["file_id"] == x["file_id"]
            and _locator_matches(x["locator"], h, rows[h["artifact_id"]])
            for h in got["hits"]
        )


def test_context_spans_cover_the_matched_text(cc: TestClient, case_id: str) -> None:
    """The audited context gives the unit's text; every span cuts out the matched string."""
    _approve(cc, case_id)
    for exp in QUERIES.values():
        got = _search(cc, case_id, exp["query"])
        for aid in {h["artifact_id"] for h in got["hits"]}:
            r = cc.post(
                f"/v1/cases/{case_id}/search/context",
                json={"search_id": got["search_id"], "artifact_id": aid},
            )
            assert r.status_code == 200, r.text
            for unit in r.json()["units"]:
                for s in unit["spans"]:
                    cut = unit["text"][s["start"] : s["end"]].lower()
                    assert cut in {h["matched"].lower() for h in exp["hits"]}
    views = [e for e in _history(cc, case_id) if e.get("kind") == "search_context"]
    assert views and all(e["artifact_id"] and e["search_id"] and e["n_shown"] for e in views)


def test_ocr_is_searched_only_once_approved(cc: TestClient, case_id: str) -> None:
    exp = QUERIES[sorted(QUERIES)[0]]
    ocr = SX["derivative_text"]["match_source"]
    before = _search(cc, case_id, exp["query"])
    assert all(h["match_source"] != ocr for h in before["hits"])
    d = _upload_ocr(cc, case_id)
    assert d["status"] == "pending"
    pending = _search(cc, case_id, exp["query"])
    assert all(h["match_source"] != ocr for h in pending["hits"])
    cc.post(f"/v1/cases/{case_id}/artifacts/derivatives/{d['derivative_id']}/approve")
    after = _search(cc, case_id, exp["query"])
    assert any(h["match_source"] == ocr for h in after["hits"])
    assert after["search_id"] != pending["search_id"]  # the derivative set is in the id


def test_revoked_derivative_leaves_the_index(cc: TestClient, case_id: str, store_dir: Path) -> None:
    ocr = SX["derivative_text"]["match_source"]
    d = _approve(cc, case_id)
    queries = [q["query"] for q in QUERIES.values()]
    runs = [_search(cc, case_id, q) for q in queries]
    assert all(any(h["match_source"] == ocr for h in r["hits"]) for r in runs)
    r = cc.post(f"/v1/cases/{case_id}/artifacts/derivatives/{d['derivative_id']}/revoke")
    assert r.status_code == 200 and r.json()["status"] == "revoked"
    # Gone from the index at once, before any search re-syncs it.
    db = sqlite3.connect(store_dir / case_id / "index" / "search.sqlite")
    assert db.execute("SELECT COUNT(*) FROM docs WHERE derivative_id != ''").fetchone() == (0,)
    assert db.execute("SELECT COUNT(*) FROM sources WHERE derivative_id != ''").fetchone() == (0,)
    for w in tokenize(OCR_TEXT):
        orphan = (
            "SELECT COUNT(*) FROM {t} WHERE {t} MATCH ? AND rowid NOT IN (SELECT rowid FROM docs)"
        )
        assert db.execute(orphan.format(t="w"), (f'"{w.text}"',)).fetchone() == (0,)
        assert db.execute(orphan.format(t="g"), (f'"{w.text}"',)).fetchone() == (0,)
    db.close()
    for q in queries:
        assert all(h["match_source"] != ocr for h in _search(cc, case_id, q)["hits"])
    # Its runs are stale now, and the hits of the old run can't be listed or viewed.
    old = runs[0]["search_id"]
    assert cc.get(f"/v1/cases/{case_id}/search/runs/{old}").json()["status"] == "stale"
    assert cc.get(f"/v1/cases/{case_id}/artifacts?search_id={old}").status_code == 409
    again = cc.post(f"/v1/cases/{case_id}/search/runs/{old}/rerun", json={})
    assert again.status_code == 200 and all(h["match_source"] != ocr for h in again.json()["hits"])
    twice = cc.post(f"/v1/cases/{case_id}/artifacts/derivatives/{d['derivative_id']}/revoke")
    assert twice.status_code == 409
    names = [e["event"] for e in _history(cc, case_id) if e.get("derivative_id")]
    assert names == ["derivative_added", "derivative_approved", "derivative_revoked"]


def test_derivative_checks(cc: TestClient, case_id: str) -> None:
    ref = _image_ref(cc, case_id)
    url = f"/v1/cases/{case_id}/artifacts/derivatives"
    side = json.loads(OCR_BYTES)

    def post(data: bytes, r: dict[str, Any] = ref) -> int:
        code: int = cc.post(
            url, files={"file": ("s.json", data, "application/json")}, data={"ref": json.dumps(r)}
        ).status_code
        return code

    other = dict(side, source=dict(side["source"], file_sha256="0" * 64))
    assert post(json.dumps(other).encode()) == 422
    outside = json.loads(OCR_BYTES)
    outside["words"][0]["polygon"][1]["x"] = side["source"]["width"] + 1
    assert post(json.dumps(outside).encode()) == 422
    assert post(b"not json") == 422
    record = _rows(cc, case_id, "kind=record")[0]["ref"]
    assert post(OCR_BYTES, record) == 422
    assert post(OCR_BYTES) == 201
    assert post(OCR_BYTES) == 409
    listed = cc.get(url).json()["derivatives"]
    assert [d["status"] for d in listed] == ["pending"]
    assert not any(w in json.dumps(listed).lower() for w in PLANTED)


# -- grammar refusals -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "code", "reason"),
    [
        ("~*a*b*c*d*e", "pattern_refused", "glob_too_many_wildcards"),
        ("~ab*", "pattern_refused", "glob_too_short"),
        ("~(a|b)+", "pattern_refused", "glob_invalid_character"),
        ("/(a+)+$/", "pattern_refused", "regex_not_supported"),
        ("abc*", "pattern_refused", "wildcard_needs_tilde"),
        ("~" + "?" * 4 + "x" * 200, "pattern_refused", "glob_too_long"),
        ("NOT alpha", "invalid_query", "only_negative"),
        ("alpha OR NOT beta", "invalid_query", "only_negative"),
        ("((((( alpha )))))", "invalid_query", "too_deep"),
        (" ".join(f"w{i}" for i in range(33)), "invalid_query", "too_many_terms"),
        ('"' + " ".join(f"w{i}" for i in range(13)) + '"', "invalid_query", "phrase_too_long"),
        ("x" * 501, "invalid_query", "query_too_long"),
        ('"alpha', "invalid_query", "unterminated_phrase"),
        ("alpha AND", "invalid_query", "expected_term"),
        ("nosuchfield:alpha", "invalid_query", "unknown_field"),
        ("(alpha", "invalid_query", "unbalanced_parenthesis"),
        ("---", "invalid_query", "empty_term"),
    ],
)
def test_pathological_queries_are_refused_with_a_position(
    cc: TestClient, case_id: str, query: str, code: str, reason: str
) -> None:
    r = cc.post(f"/v1/cases/{case_id}/search", json={"query": query})
    assert r.status_code == 400
    body = r.json()
    assert body["code"] == code
    (detail,) = body["details"]
    assert detail["type"] == reason and detail["loc"][0] == "query"
    assert 0 <= detail["loc"][1] <= len(query)
    assert query not in r.text
    assert not any(e["event"] == "search_run" for e in _history(cc, case_id))


def test_fts_syntax_in_user_text_is_only_ever_a_literal(cc: TestClient, case_id: str) -> None:
    """FTS5 operators and quotes typed by the user are words or separators, never syntax."""
    for q in ["NEAR(alpha beta)", 'alpha "" beta', "title:alpha", "{alpha} ^beta", 'a"b"c']:
        r = cc.post(f"/v1/cases/{case_id}/search", json={"query": q})
        assert r.status_code in (200, 400), q
        if r.status_code == 400:
            assert r.json()["code"] == "invalid_query"


# -- runs, breadcrumbs, saved queries ---------------------------------------------------------


def test_runs_breadcrumbs_and_saved_queries(cc: TestClient, case_id: str) -> None:
    _approve(cc, case_id)
    exp = QUERIES[sorted(QUERIES)[1]]
    got = _search(cc, case_id, exp["query"], scope={"undated": "include"})
    again = _search(cc, case_id, exp["query"], scope={"undated": "include"})
    assert again["search_id"] == got["search_id"]  # same inputs, same id
    run = cc.get(f"/v1/cases/{case_id}/search/runs/{got['search_id']}").json()
    assert run["status"] == "current" and run["n_hits"] == exp["n_hits"]
    crumb = run["breadcrumb"]
    assert crumb["query"] == exp["query"] and crumb["snapshot_id"] == got["snapshot"]["snapshot_id"]
    first = got["hits"][0]["artifact_id"]
    one = cc.get(
        f"/v1/cases/{case_id}/search/runs/{got['search_id']}/breadcrumb?artifact_id={first}"
    ).json()
    assert one["rank"] == 1 and one["artifact_id"] == first
    saved = cc.post(f"/v1/cases/{case_id}/search/saved", json={"search_id": got["search_id"]})
    assert saved.status_code == 201
    sid = saved.json()["saved_id"]
    assert cc.get(f"/v1/cases/{case_id}/search/saved").json()["saved"][0]["saved_id"] == sid
    assert cc.get(f"/v1/cases/{case_id}/search/saved/{sid}").json()["query"] == exp["query"]
    ev = [e for e in _history(cc, case_id) if e["event"] in ("search_run", "search_saved")]
    assert [e["event"] for e in ev] == ["search_run", "search_run", "search_saved"]
    for e in ev:
        assert e["search_id"] == got["search_id"]
        assert e["query_length"] == len(exp["query"]) and len(e["query_sha256"]) == 64
    assert ev[0]["n_hits"] == exp["n_hits"]


def test_facet_filters_keep_the_facets(cc: TestClient, case_id: str) -> None:
    _approve(cc, case_id)
    exp = QUERIES[sorted(QUERIES)[0]]
    ocr = SX["derivative_text"]["match_source"]
    full = _search(cc, case_id, exp["query"])
    only = _search(cc, case_id, exp["query"], filters={"match_sources": [ocr]})
    assert only["facets"] == full["facets"]
    assert only["n_hits"] == exp["hits_by_match_source"][ocr]
    assert all(h["match_source"] == ocr for h in only["hits"])
    assert only["search_id"] != full["search_id"]


def test_scope_applies(cc: TestClient, case_id: str) -> None:
    _approve(cc, case_id)
    exp = QUERIES[sorted(QUERIES)[0]]
    record_only = _search(cc, case_id, exp["query"], scope={"kinds": ["record"]})
    assert {h["kind"] for h in record_only["hits"]} == {"record"}
    one = exp["hits"][0]["file_id"]
    exhibit = _search(cc, case_id, exp["query"], scope={"file_ids": [one]})
    assert {h["ref"]["file_id"] for h in exhibit["hits"]} == {one}


def test_index_revision_checks(cc: TestClient, case_id: str, store_dir: Path) -> None:
    first = _search(cc, case_id, QUERIES[sorted(QUERIES)[0]]["query"])
    assert {s["status"] for s in first["sources"]} == {"indexed"}
    # An exhibit removed and added again under its label, read another way: reindexed.
    path = store_dir / case_id / "files"
    e8 = next(s for s in first["sources"] if s["n_units"] and s["file_id"] == "E8")
    raw = (path / "E8.bin").read_bytes()
    assert cc.delete(f"/v1/cases/{case_id}/files/E8").status_code == 204
    db = sqlite3.connect(store_dir / case_id / "index" / "search.sqlite")
    assert db.execute("SELECT COUNT(*) FROM docs WHERE file_id='E8'").fetchone() == (0,)
    db.close()
    mixed = json.loads((MIXED / "expected.json").read_text(encoding="utf-8"))["exhibits"]["E8"]
    decl = dict(mixed["declaration"], label_column=None)
    r = cc.post(
        f"/v1/cases/{case_id}/exhibits",
        files={"file": (mixed["filename"], raw, mixed["media_type"])},
        data={"file_id": "E8", "reader": mixed["reader"], "declaration": json.dumps(decl)},
    )
    assert r.status_code == 201, r.text
    second = _search(cc, case_id, QUERIES[sorted(QUERIES)[0]]["query"])
    status = {s["file_id"]: s for s in second["sources"]}
    assert status["E8"]["status"] == "indexed" and status["E8"]["n_units"] == e8["n_units"]
    assert status["E1"]["status"] == "indexed"
    # A changed index revision rebuilds everything.
    db = sqlite3.connect(store_dir / case_id / "index" / "search.sqlite")
    db.execute("UPDATE sources SET parse_revision = 'x' WHERE file_id = 'E1'")
    db.commit()
    db.close()
    third = _search(cc, case_id, QUERIES[sorted(QUERIES)[0]]["query"])
    assert {s["file_id"]: s["status"] for s in third["sources"]}["E1"] == "reindexed"
    # A stale run: the exhibits changed since.
    stale = cc.get(f"/v1/cases/{case_id}/artifacts?search_id={first['search_id']}")
    assert stale.status_code == 409 and stale.json()["code"] == "search_stale"


# -- case boundaries and retention ------------------------------------------------------------


def test_cross_case_search_ids_are_refused(cc: TestClient, case_id: str) -> None:
    other: str = SEED.seed_case(cc)
    theirs = _search(cc, other, QUERIES[sorted(QUERIES)[0]]["query"])["search_id"]
    assert cc.get(f"/v1/cases/{case_id}/search/runs/{theirs}").json()["code"] == "search_other_case"
    for r in (
        cc.get(f"/v1/cases/{case_id}/search/runs/{theirs}"),
        cc.get(f"/v1/cases/{case_id}/artifacts?search_id={theirs}"),
        cc.post(f"/v1/cases/{case_id}/search/runs/{theirs}/rerun", json={}),
        cc.post(f"/v1/cases/{case_id}/search/saved", json={"search_id": theirs}),
        cc.post(
            f"/v1/cases/{case_id}/search/context",
            json={"search_id": theirs, "artifact_id": "0" * 32},
        ),
    ):
        assert r.status_code == 422 and r.json()["code"] == "search_other_case"
    missing = cc.get(f"/v1/cases/{case_id}/search/runs/{'f' * 32}")
    assert missing.status_code == 404 and missing.json()["code"] == "search_not_found"


def test_index_is_deleted_with_the_case(cc: TestClient, case_id: str, store_dir: Path) -> None:
    _approve(cc, case_id)
    _search(cc, case_id, QUERIES[sorted(QUERIES)[0]]["query"])
    index = store_dir / case_id / "index" / "search.sqlite"
    assert index.exists()
    assert index.stat().st_mode & 0o077 == 0 and index.parent.stat().st_mode & 0o077 == 0
    assert cc.delete(f"/v1/cases/{case_id}").status_code == 204
    assert not index.exists() and not (store_dir / case_id).exists()
    r = cc.post(f"/v1/cases/{case_id}/search", json={"query": "alpha"})
    assert r.status_code == 404


def test_index_is_deleted_on_expiry(
    cc: TestClient, case_id: str, store_dir: Path, clock: FakeClock
) -> None:
    _search(cc, case_id, QUERIES[sorted(QUERIES)[0]]["query"])
    index = store_dir / case_id / "index" / "search.sqlite"
    assert index.exists()
    clock.advance(timedelta(days=400))
    r = cc.post(f"/v1/cases/{case_id}/search", json={"query": "alpha"})
    assert r.status_code == 404
    assert not index.exists()


# -- no planted term outside the audited views ------------------------------------------------


def test_no_planted_term_in_logs_audit_or_responses(
    cc: TestClient, case_id: str, audit_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    bodies: list[str] = []
    d = _approve(cc, case_id)
    bodies.append(json.dumps(d))
    for exp in QUERIES.values():
        r = cc.post(f"/v1/cases/{case_id}/search", json={"query": exp["query"]})
        bodies.append(r.text)
        sid = r.json()["search_id"]
        page = cc.get(f"/v1/cases/{case_id}/artifacts?search_id={sid}&limit=200").json()
        bodies.append(json.dumps(page["search"]))  # rows: metadata the table shows anyway
        bodies.append(cc.post(f"/v1/cases/{case_id}/search/runs/{sid}/rerun", json={}).text)
    bad = cc.post(f"/v1/cases/{case_id}/search", json={"query": f"~{PLANTED[0][:2]}*"})
    bodies.append(bad.text)
    # The saved query's own answer gives the examiner's text back by design: nothing else does.
    saved_answer = cc.post(f"/v1/cases/{case_id}/search/saved", json={"search_id": sid}).text
    assert any(w in saved_answer.lower() for w in PLANTED)
    bodies.append(cc.get(f"/v1/cases/{case_id}/artifacts/derivatives").text)
    revoked = cc.post(f"/v1/cases/{case_id}/artifacts/derivatives/{d['derivative_id']}/revoke")
    bodies.append(revoked.text)
    bodies.append(cc.get(f"/v1/cases/{case_id}/history").text)
    logs = "\n".join(r.getMessage() for r in caplog.records).lower()
    trail = audit_path.read_text(encoding="utf-8").lower()
    for w in PLANTED:
        assert w not in logs, "a planted term reached the logs"
        assert w not in trail, "a planted term reached the audit trail"
        for b in bodies:
            assert w not in b.lower(), "a planted term reached a response"
