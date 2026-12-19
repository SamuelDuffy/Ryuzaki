"""perf-artifacts-search: the manifest, artifact table and search answer byte for byte the same
from warm caches as from a cold app, and the caches never serve a changed source or hold text.

"Cold" is a freshly created app on the same stored case for every request (empty caches: the
uncached code path, which is the code before the caches); "warm" is one app that has already
answered every request at least once, in another order. Synthetic data only: the Harbour
Dispatch fixture (harbour_demo + harbour_mixed) and a seeded mixed workload whose planted phrase
and contact value are known.
"""

from __future__ import annotations

import gc
import importlib.util
import json
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from types import FunctionType, ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api import artifact_cache
from textstyle_api.settings import Settings

ROOT = Path(__file__).resolve().parents[2]

Request = tuple[str, str, dict[str, Any], dict[str, Any] | None]


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses resolve annotations through sys.modules
    spec.loader.exec_module(mod)
    return mod


SEED = _script("seed_demo_case")
WL = _script("make_harbour_mixed_workload")


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(cases_dir=tmp_path / "store", max_file_bytes=4_000_000)


@pytest.fixture
def new_client(
    make_client: Callable[..., TestClient], settings: Settings
) -> Callable[[], TestClient]:
    return lambda: make_client(settings=settings)


def _review(cc: TestClient, case_id: str) -> None:
    rows = cc.get(f"/v1/cases/{case_id}/artifacts", params={"limit": 30}).json()["rows"]
    for i, action in enumerate(("reviewed", "needs_follow_up", "bookmark", "not_relevant")):
        items = [{"ref": r["ref"], "expected_rev": 0} for r in rows[i * 5 : (i + 1) * 5]]
        r = cc.post(f"/v1/cases/{case_id}/review/bulk", json={"action": action, "items": items})
        assert r.status_code == 200, r.text
    items = [{"ref": r["ref"], "expected_rev": 1} for r in rows[:3]]
    r = cc.post(
        f"/v1/cases/{case_id}/review/bulk", json={"action": "tag", "tag": "Berth", "items": items}
    )
    assert r.status_code == 200, r.text


@pytest.fixture
def cases(new_client: Callable[[], TestClient]) -> list[str]:
    cc = new_client()
    harbour: str = SEED.seed_case(cc)
    SEED.seed_mixed(cc, harbour)
    mixed = cc.post("/v1/cases", json={"name": "mixed"}).json()["case_id"]
    WL.import_workload(cc, mixed, WL.build(2000))
    for case_id in (harbour, mixed):
        _review(cc, case_id)
    return [harbour, mixed]


def _requests(cc: TestClient, case_id: str) -> list[Request]:
    """Every read the brief covers, with cursors and a search run taken from a first pass."""
    base = f"/v1/cases/{case_id}"
    first = cc.get(f"{base}/artifacts", params={"limit": 7}).json()
    files = [s["file_id"] for s in first["sources"]]
    accounts = sorted({r["account"]["account_ref"] for r in first["rows"] if r.get("account")})
    tag_id = first["review"]["tags"][0]["tag_id"]
    table: list[dict[str, Any]] = [
        {"limit": 7},
        {"limit": 200},
        {"limit": 25, "snapshot_id": first["snapshot"]["snapshot_id"]},
        {"limit": 25, "kind": "record"},
        {"limit": 25, "kind": ["message", "image"]},
        {"limit": 25, "has": "time"},
        {"limit": 25, "lacks": "account"},
        {"limit": 25, "undated": "only"},
        {"limit": 25, "undated": "exclude"},
        {"limit": 25, "start": "2020-01-01T00:00:00Z", "end": "2031-01-01T00:00:00Z"},
        {"limit": 25, "file_id": files[:1]},
        {"limit": 25, "file_id": files[-2:]},
        {"limit": 25, "account_ref": accounts[:1]},
        {"limit": 25, "account_ref": ["a" * 16]},  # 422 unknown_account_ref
        {"limit": 25, "review_state": "reviewed"},
        {"limit": 25, "review_state": ["unreviewed", "not_relevant"]},
        {"limit": 25, "bookmarked": "true"},
        {"limit": 25, "tag_id": tag_id},
    ]
    out: list[Request] = [("GET", f"{base}/manifest", {}, None)]
    for q in table:
        cursor: str | None = None
        for _ in range(3):  # a few pages by cursor
            params = q | ({"cursor": cursor} if cursor else {})
            out.append(("GET", f"{base}/artifacts", params, None))
            r = cc.get(f"{base}/artifacts", params=params)
            cursor = r.json().get("next_cursor") if r.status_code == 200 else None
            if not cursor:
                break
    for query in (f'"{WL.PLANT_PHRASE}"', "berth", "harbour OR dispatch", "zzqqxx"):
        for scope in ({}, {"kinds": ["record"]}, {"file_ids": files[:2]}):
            body = {"query": query, "scope": scope}
            out.append(("POST", f"{base}/search", {}, body))
        run = cc.post(f"{base}/search", json={"query": query}).json()
        cursor = None
        for _ in range(3):
            params = {"limit": 10, "search_id": run["search_id"]} | (
                {"cursor": cursor} if cursor else {}
            )
            out.append(("GET", f"{base}/artifacts", params, None))
            cursor = cc.get(f"{base}/artifacts", params=params).json()["next_cursor"]
            if not cursor:
                break
    out.append(("GET", f"{base}/timeline", {"granularity": "day"}, None))
    return out


def _answer(cc: TestClient, req: Request) -> tuple[int, bytes]:
    method, url, params, body = req
    r = cc.request(method, url, params=params, json=body)
    if r.status_code != 200:  # error envelopes carry a fresh request id
        return r.status_code, json.dumps({**r.json(), "request_id": None}).encode()
    return r.status_code, r.content


def test_warm_answers_are_byte_identical_to_cold(
    cases: list[str], new_client: Callable[[], TestClient]
) -> None:
    reqs = [q for case_id in cases for q in _requests(new_client(), case_id)]
    assert len(reqs) > 100
    cold = [_answer(new_client(), q) for q in reqs]
    assert sum(1 for s, _ in cold if s == 200) == len(reqs) - 2  # the two unknown accounts
    warm = new_client()
    for q in reversed(reqs):  # fill the caches in another order first
        _answer(warm, q)
    assert [_answer(warm, q) for q in reqs] == cold
    assert [_answer(warm, q) for q in reqs] == cold  # and again, all hits


def _file(settings: Settings, case_id: str, file_id: str) -> Path:
    return settings.cases_dir / case_id / "files" / f"{file_id}.bin"


def _table_and_manifest(cc: TestClient, case_id: str) -> list[tuple[int, bytes]]:
    base = f"/v1/cases/{case_id}"
    return [
        _answer(cc, ("GET", f"{base}/manifest", {}, None)),
        _answer(cc, ("GET", f"{base}/artifacts", {"limit": 50}, None)),
        _answer(cc, ("GET", f"{base}/artifacts", {"limit": 50, "kind": "record"}, None)),
        _answer(cc, ("POST", f"{base}/search", {}, {"query": f'"{WL.PLANT_PHRASE}"'})),
    ]


@pytest.mark.parametrize(
    ("file_id", "change", "reason"),
    [
        ("E1", "rewrite", "source_changed"),  # a message exhibit
        ("E2", "rewrite", "source_changed"),  # a device log
        ("E3", "delete", "source_missing"),  # an image
    ],
)
def test_a_changed_source_is_never_served_from_memory(
    cases: list[str],
    new_client: Callable[[], TestClient],
    settings: Settings,
    file_id: str,
    change: str,
    reason: str,
) -> None:
    case_id = cases[1]
    warm = new_client()
    before = _table_and_manifest(warm, case_id)
    page = warm.get(f"/v1/cases/{case_id}/artifacts", params={"limit": 5}).json()
    path = _file(settings, case_id, file_id)
    if change == "delete":
        path.unlink()
    else:
        path.write_bytes(path.read_bytes() + b"\n")
    after = _table_and_manifest(warm, case_id)
    assert after != before
    assert after == _table_and_manifest(new_client(), case_id)
    body = warm.get(f"/v1/cases/{case_id}/artifacts", params={"limit": 5}).json()
    src = next(s for s in body["sources"] if s["file_id"] == file_id)
    assert (src["status"], src["reason"]) == ("unavailable", reason)
    manifest = warm.get(f"/v1/cases/{case_id}/manifest").json()
    ex = next(e for e in manifest["exhibits"] if e["source"]["file_id"] == file_id)
    assert ex["state"] == reason
    # A cursor issued while the source was readable never continues (availability changed).
    r = warm.get(
        f"/v1/cases/{case_id}/artifacts", params={"limit": 5, "cursor": page["next_cursor"]}
    )
    assert r.status_code == 409 and r.json()["code"] == "snapshot_changed"


def test_review_changes_show_on_a_warm_table(
    cases: list[str], new_client: Callable[[], TestClient]
) -> None:
    case_id = cases[0]
    warm = new_client()
    base = f"/v1/cases/{case_id}"
    reqs: list[Request] = [
        ("GET", f"{base}/artifacts", {"limit": 40}, None),
        ("GET", f"{base}/artifacts", {"limit": 40, "review_state": "reviewed"}, None),
    ]
    before = [_answer(warm, q) for q in reqs]
    rows = warm.get(f"{base}/artifacts", params={"limit": 40}).json()["rows"]
    items = [{"ref": r["ref"], "expected_rev": 0} for r in rows[30:35]]
    r = warm.post(f"{base}/review/bulk", json={"action": "reviewed", "items": items})
    assert r.status_code == 200, r.text
    after = [_answer(warm, q) for q in reqs]
    assert after != before
    assert after == [_answer(new_client(), q) for q in reqs]


def _strings(roots: list[object]) -> Iterator[str]:
    """Every str reachable from `roots` through containers and instances (not through types,
    modules or functions)."""
    seen: set[int] = set()
    stack = list(roots)
    while stack:
        o = stack.pop()
        if id(o) in seen or isinstance(o, type | ModuleType | FunctionType):
            continue
        seen.add(id(o))
        if isinstance(o, str):
            yield o
            continue
        if isinstance(o, bytes):
            yield o.decode("utf-8", "replace")
            continue
        stack.extend(gc.get_referents(o))


def test_the_caches_hold_no_text(new_client: Callable[[], TestClient]) -> None:
    cc = new_client()
    case_id = cc.post("/v1/cases", json={"name": "mixed"}).json()["case_id"]
    w = WL.build(3000)
    WL.import_workload(cc, case_id, w)
    base = f"/v1/cases/{case_id}"
    assert cc.get(f"{base}/manifest").status_code == 200
    for kind in (None, "record", "message"):
        params = {"limit": 50} | ({"kind": kind} if kind else {})
        assert cc.get(f"{base}/artifacts", params=params).status_code == 200
    r = cc.post(f"{base}/search", json={"query": f'"{WL.PLANT_PHRASE}"'})
    assert r.json()["n_hits"] == sum(w.expected["planted_phrase_rows"].values())
    store = cc.app.state.cases  # type: ignore[attr-defined]
    roots: list[object] = [artifact_cache.exhibit_cache(store), artifact_cache.scope_cache(store)]
    texts = list(_strings(roots))
    assert len(texts) > 1000  # the walk does reach the cached rows
    assert not any(WL.PLANT_PHRASE in t or WL.SECRET in t for t in texts)
