"""RP12 mixed-evidence workflow smoke: intake -> table -> search -> review -> export.

Fast (no model, no network) and synthetic only. Two cases:

- the Harbour Dispatch fixture (harbour_demo E1-E6 + harbour_mixed E7-E10), whose expected counts
  come from the fixtures' expected.json files, never from the API;
- a small seeded workload from `scripts/make_harbour_mixed_workload.py`, whose planted phrase and
  planted contact value are counted by the generator, not by the API.

The search (RP04) and review (RP05) steps run only when their routes exist in this commit's
OpenAPI; otherwise they are skipped with that reason, so the gate starts checking them as soon as
the routes land (extend those two tests with the route's contract then).
"""

from __future__ import annotations

import importlib.util
import json
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.settings import Settings

ROOT = Path(__file__).resolve().parents[2]
MIXED = ROOT / "tests" / "fixtures" / "synthetic_only" / "harbour_mixed"
MX: dict[str, Any] = json.loads((MIXED / "expected.json").read_text(encoding="utf-8"))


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
def cc(make_client: Callable[..., TestClient], tmp_path: Path) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store", max_file_bytes=4_000_000))


@pytest.fixture
def fixture_case(cc: TestClient) -> str:
    cid: str = SEED.seed_case(cc)
    SEED.seed_mixed(cc, cid)
    return cid


def _paths(cc: TestClient) -> set[str]:
    return set(cc.get("/openapi.json").json()["paths"])


def _pages(cc: TestClient, case_id: str, limit: int, **params: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        q = {**params, "limit": limit} | ({"cursor": cursor} if cursor else {})
        r = cc.get(f"/v1/cases/{case_id}/artifacts", params=q)
        assert r.status_code == 200, r.text
        body = r.json()
        rows += body["rows"]
        cursor = body["next_cursor"]
        if cursor is None:
            assert body["n_in_scope"] == len(rows)
            return rows


def test_intake_keeps_good_exhibits_when_one_item_is_malformed(
    cc: TestClient, fixture_case: str
) -> None:
    manifest = cc.get(f"/v1/cases/{fixture_case}/manifest").json()
    before = {e["source"]["file_id"] for e in manifest["exhibits"]}
    assert {"E7", "E8", "E9", "E10"} <= before
    bad = cc.post(
        f"/v1/cases/{fixture_case}/files",
        files={"file": ("broken.json", b'{"messages": [ {"id": 1, ', "application/json")},
        data={"file_id": "E11"},
    )
    assert bad.status_code == 422
    after = {
        e["source"]["file_id"]
        for e in cc.get(f"/v1/cases/{fixture_case}/manifest").json()["exhibits"]
    }
    assert after == before
    assert cc.get(f"/v1/cases/{fixture_case}/artifacts").status_code == 200


def test_table_totals_and_stable_paging_match_the_fixture(
    cc: TestClient, fixture_case: str
) -> None:
    rows = _pages(cc, fixture_case, 50)
    again = _pages(cc, fixture_case, 200)
    ids = [json.dumps(r["ref"], sort_keys=True) for r in rows]
    assert len(set(ids)) == len(ids)  # no row twice across pages
    assert ids == [json.dumps(r["ref"], sort_keys=True) for r in again]  # same order either way
    facets = cc.get(f"/v1/cases/{fixture_case}/artifacts", params={"limit": 1}).json()["facets"]
    kinds = {k["kind"]: k["n_rows"] for k in facets["kinds"]}
    assert kinds["image"] == 1 and kinds["unsupported"] == 1
    assert kinds["record"] == MX["exhibits"]["E8"]["n_records"]
    assert sum(kinds.values()) == facets["n_rows"] == len(rows)
    only = _pages(cc, fixture_case, 50, kind="record")
    assert len(only) == MX["exhibits"]["E8"]["n_records"]


def test_search_finds_exactly_the_planted_phrase(cc: TestClient) -> None:
    if "/v1/cases/{case_id}/search" not in _paths(cc):
        pytest.skip("RP04 search route is not in this commit")
    w = WL.build(3000)
    case_id = cc.post("/v1/cases", json={"name": "mixed search"}).json()["case_id"]
    WL.import_workload(cc, case_id, w)
    r = cc.post(f"/v1/cases/{case_id}/search", json={"query": f'"{WL.PLANT_PHRASE}"'})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["n_hits"] == sum(w.expected["planted_phrase_rows"].values())
    assert WL.PLANT_PHRASE not in r.text and WL.SECRET not in r.text  # spans, never snippets


def test_review_state(cc: TestClient, fixture_case: str) -> None:
    if "/v1/cases/{case_id}/review" not in _paths(cc):
        pytest.skip("RP05 review route is not in this commit")


def test_workload_is_deterministic_and_its_ground_truth_is_independent() -> None:
    a, b = WL.build(3000), WL.build(3000)
    assert [e.data for e in a.exhibits] == [e.data for e in b.exhibits]
    assert a.expected == b.expected
    assert [e.data for e in WL.build(3000, seed=13).exhibits] != [e.data for e in a.exhibits]
    # Recount the planted values straight from the bytes.
    phrase = secret = 0
    for e in a.exhibits:
        if e.kind in ("message", "record"):
            lines = e.data.decode().splitlines()[1:]
            phrase += sum(WL.PLANT_PHRASE in ln for ln in lines)
            secret += sum(WL.SECRET in ln for ln in lines)
    assert phrase == sum(a.expected["planted_phrase_rows"].values())
    assert secret == a.expected["secret_value_rows"] > 0


def test_workload_import_table_and_export_hold_no_planted_text(cc: TestClient) -> None:
    w = WL.build(3000)
    case_id = cc.post("/v1/cases", json={"name": "mixed smoke"}).json()["case_id"]
    intake = WL.import_workload(cc, case_id, w)
    assert [r["status"] for r in intake if r["kind"] == "malformed"] == [422]
    assert all(r["status"] == 201 for r in intake if r["kind"] != "malformed")
    first = cc.get(f"/v1/cases/{case_id}/artifacts", params={"limit": 100}).json()
    assert first["n_in_scope"] == w.expected["n_rows"]
    kinds = {k["kind"]: k["n_rows"] for k in first["facets"]["kinds"]}
    assert kinds == w.expected["by_kind"]

    snap = cc.get(f"/v1/cases/{case_id}/timeline", params={"granularity": "day"}).json()["result"][
        "snapshot_id"
    ]
    items = [{"kind": "timeline", "granularity": "day", "scope": {"file_ids": ["E1"]}}]
    r = cc.post(f"/v1/cases/{case_id}/exports", json={"snapshot_id": snap, "items": items})
    assert r.status_code == 200, r.text
    assert r.json()["document"]["contains_message_text"] is False
    # The planted contact value and phrase must not reach the export, the table page or history.
    blob = r.text + json.dumps(first) + cc.get(f"/v1/cases/{case_id}/history").text
    assert WL.SECRET not in blob and WL.PLANT_PHRASE not in blob
