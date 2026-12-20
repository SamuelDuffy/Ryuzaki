"""Phase 08: conversation reconstruction routes, decisions and export.

The case holds the synthetic reconstruction fixture (E1-E3: two overlapping exports of one
Discord channel and a decoy channel). Expected values come from the fixture's expected.json,
which the simulator derived from its truth, never from the API. Synthetic only.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api import dependencies
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.settings import Settings

from .conftest import FakeClock

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "synthetic_only" / "reconstruction"
EXP: dict[str, Any] = json.loads((FIX / "expected.json").read_text(encoding="utf-8"))


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock) -> TestClient:
    return make_client(
        settings=Settings(cases_dir=tmp_path / "store"),
        audit=AuditLog(clock, tmp_path / "audit.jsonl"),
    )


def _add(c: TestClient, case_id: str, file_id: str, raw: bytes) -> None:
    files = {"file": (f"{file_id}.json", raw, "application/json")}
    r = c.post(f"/v1/cases/{case_id}/files", files=files, data={"file_id": file_id})
    assert r.status_code == 201, r.text


@pytest.fixture
def case_id(cc: TestClient, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(dependencies, "stored_derivatives", lambda _s, _c: [])
    r = cc.post("/v1/cases", json={"name": "Reconstruction (synthetic)"})
    cid: str = r.json()["case_id"]
    for fid, name in EXP["files"].items():
        _add(cc, cid, fid, (FIX / name).read_bytes())
    return cid


def _get(c: TestClient, case_id: str, **params: Any) -> dict[str, Any]:
    r = c.get(f"/v1/cases/{case_id}/reconstruction", params=params)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    out: dict[str, Any] = r.json()
    return out


def test_reconciles_the_fixture(cc: TestClient, case_id: str) -> None:
    body = _get(cc, case_id)
    res = body["result"]
    assert (res["feature"], res["status"]) == ("conversation_reconstruction", "ready")
    assert res["observation_class"] == "derived_measurement"
    p = res["payload"]
    c = p["counts"]
    assert c["n_observations"] == EXP["n_observations"]
    assert c["n_records"] == EXP["n_records"]
    assert c["n_conflict"] == EXP["n_conflicts"]
    assert c["n_combined"] == EXP["n_shared_clean"]
    assert c["n_replies_missing"] == EXP["n_reply_targets_absent"]
    assert c["n_possible_duplicates"] >= 1
    ex = {e["file_id"]: e for e in p["exhibits"]}
    assert {e["state"] for e in ex.values()} == {"grounded"}
    assert ex["E1"]["namespace"] == ex["E2"]["namespace"] != ex["E3"]["namespace"]
    # Every observation appears once; the reconstruction invents nothing.
    refs = [
        (o["ref"]["file_id"], o["ref"]["row_index"]) for r in p["records"] for o in r["occurrences"]
    ]
    assert len(refs) == len(set(refs)) == c["n_observations"]
    for r in p["records"]:
        if r["kind"] == "combined":
            assert r["observation_class"] == "derived_measurement"
            assert {x["name"]: x["result"] for x in r["checks"]}["native_id"] == "agree"
        if r["kind"] == "conflict":
            assert any(x["result"] == "differ" for x in r["checks"])
        if r["reply"] and r["reply"]["status"] == "target_missing":
            assert r["reply"]["target_record_id"] is None and r["reply"]["cited"]
    assert _get(cc, case_id)["result"]["result_id"] == res["result_id"]


def test_one_export_is_inconclusive(cc: TestClient, case_id: str) -> None:
    res = _get(cc, case_id, file_id=["E1"])["result"]
    assert (res["status"], res["reasons"]) == ("insufficient", ["no_overlapping_exports"])
    assert res["payload"]["counts"]["n_combined"] == 0
    res = _get(cc, case_id, file_id=["E1", "E3"])["result"]
    assert res["status"] == "insufficient"


def test_duplicate_export_counts_one_source(cc: TestClient, case_id: str) -> None:
    _add(cc, case_id, "E4", (FIX / EXP["files"]["E2"]).read_bytes())
    p = _get(cc, case_id)["result"]["payload"]
    both = [r for r in p["records"] if {"E2", "E4"} <= set(r["exhibits"])]
    assert both
    for r in both:
        assert "E4" not in r["sources"] and "E2" in r["sources"]
        if r["kind"] != "conflict":
            # E2 and E4 hold identical rows; any conflict comes from E1.
            assert r["kind"] in ("combined",)


def test_decisions_join_withdraw_and_go_stale(
    cc: TestClient, case_id: str, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    p = _get(cc, case_id)["result"]["payload"]
    dup = next(d for d in p["possible_duplicates"] if d["status"] == "unresolved")
    url = f"/v1/cases/{case_id}/reconstruction/decisions"
    body = {"kind": "same_record", "refs": dup["refs"], "basis": "examiner_knowledge"}
    r = cc.post(url, json=body)
    assert r.status_code == 201, r.text
    decision = r.json()
    assert decision["state"] == "active"
    assert cc.post(url, json=body).status_code == 409
    p2 = _get(cc, case_id)["result"]["payload"]
    joined = [r for r in p2["records"] if r["kind"] == "examiner_combined"]
    assert len(joined) == 1 and joined[0]["observation_class"] == "examiner_assertion"
    assert joined[0]["decision_ids"] == [decision["decision_id"]]
    assert not any(d["group_id"] == dup["group_id"] for d in p2["possible_duplicates"])
    trail = (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    assert "reconstruction_decided" in trail
    events = [e["event"] for e in cc.get(f"/v1/cases/{case_id}/history").json()["events"]]
    assert "reconstruction_decided" in events
    # No text or account label leaves the request.
    texts = [
        m["content"]
        for f in EXP["files"].values()
        for m in json.loads((FIX / f).read_text())["messages"]
    ]
    names = {
        m["author"]["name"]
        for f in EXP["files"].values()
        for m in json.loads((FIX / f).read_text())["messages"]
    }
    out = json.dumps(p2)
    for s in [*texts, *names]:
        assert s not in out and s not in trail and s not in caplog.text

    assert cc.delete(f"{url}/{decision['decision_id']}").status_code == 204
    assert cc.delete(f"{url}/{decision['decision_id']}").status_code == 404
    p3 = _get(cc, case_id)["result"]["payload"]
    assert not any(r["kind"].startswith("examiner") for r in p3["records"])

    assert cc.post(url, json=body).status_code == 201
    assert cc.delete(f"/v1/cases/{case_id}/files/E3").status_code in (200, 204)
    p4 = _get(cc, case_id)["result"]["payload"]
    (d,) = p4["decisions"]
    assert (d["state"], d["stale_reason"]) == ("stale", "source_deleted")


def test_decision_refs_are_checked(cc: TestClient, case_id: str) -> None:
    p = _get(cc, case_id)["result"]["payload"]
    refs = [o["ref"] for o in p["records"][0]["occurrences"][:1]] + [
        p["records"][1]["occurrences"][0]["ref"]
    ]
    url = f"/v1/cases/{case_id}/reconstruction/decisions"
    other = {**refs[1], "case_id": "f" * 32}
    r = cc.post(url, json={"kind": "same_record", "refs": [refs[0], other], "basis": "other"})
    assert (r.status_code, r.json()["code"]) == (422, "ref_other_case")
    stale = {**refs[1], "parse_revision": "0" * 32}
    r = cc.post(url, json={"kind": "same_record", "refs": [refs[0], stale], "basis": "other"})
    assert (r.status_code, r.json()["code"]) == (409, "revision_incompatible")
    r = cc.post(url, json={"kind": "same_record", "refs": [refs[0], refs[0]], "basis": "other"})
    assert (r.status_code, r.json()["code"]) == (422, "duplicate_refs")


def test_snapshot_and_scope_errors(cc: TestClient, case_id: str) -> None:
    r = cc.get(f"/v1/cases/{case_id}/reconstruction", params={"snapshot_id": "0" * 32})
    assert (r.status_code, r.json()["code"]) == (409, "snapshot_changed")
    r = cc.get(f"/v1/cases/{case_id}/reconstruction", params={"file_id": ["E9"]})
    assert (r.status_code, r.json()["code"]) == (422, "unknown_file")


def test_export_is_deterministic(cc: TestClient, case_id: str) -> None:
    body = _get(cc, case_id, file_id=["E1", "E2"])
    rid = body["result"]["result_id"]
    req = {
        "snapshot_id": body["snapshot"]["snapshot_id"],
        "items": [{"kind": "reconstruction", "file_ids": ["E2", "E1"], "result_id": rid}],
    }
    r1 = cc.post(f"/v1/cases/{case_id}/exports", json=req)
    r2 = cc.post(f"/v1/cases/{case_id}/exports", json=req)
    assert r1.status_code == 200, r1.text
    d1, d2 = r1.json()["document"], r2.json()["document"]
    assert d1 == d2
    (item,) = d1["items"]
    assert (item["kind"], item["status"]) == ("reconstruction", "available")
    assert item["selection"]["file_ids"] == ["E1", "E2"]
    assert item["result"]["result_id"] == rid
    assert item["result"]["payload"]["records"]
    r = cc.post(
        f"/v1/cases/{case_id}/exports",
        json={"items": [{"kind": "reconstruction", "result_id": "0" * 32}]},
    )
    (item,) = r.json()["document"]["items"]
    assert (item["status"], item["reason"]) == ("unavailable", "result_changed")
