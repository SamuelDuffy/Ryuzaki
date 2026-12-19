"""BT01 clocks API: device-log ingestion, records with locators, and reconciliation.

Fixture: tests/fixtures/synthetic_only/clocks_harbour (scripts/make_clocks_harbour.py). The
examiner-facing calls use the CSVs and `declarations.json` only; `truth.json` is read here to
check the result, never by the API.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings

from .conftest import FakeClock

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "clocks_harbour"
DEMO = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "harbour_dispatch"
DECL: dict[str, Any] = json.loads((FIX / "declarations.json").read_text())
TRUTH: dict[str, Any] = json.loads((FIX / "truth.json").read_text())


@pytest.fixture
def audit(clock: FakeClock) -> AuditLog:
    return AuditLog(clock)


@pytest.fixture
def store_dir(tmp_path: Path) -> Path:
    return tmp_path / "store"


@pytest.fixture
def cc(make_client: Callable[..., TestClient], store_dir: Path, audit: AuditLog) -> TestClient:
    return make_client(settings=Settings(cases_dir=store_dir), audit=audit)


def _add_log(c: TestClient, case_id: str, fid: str) -> Any:
    x = DECL["logs"][fid]
    raw = (FIX / x["filename"]).read_bytes()
    return c.post(
        f"/v1/cases/{case_id}/device-logs",
        files={"file": (x["filename"], raw, "text/csv")},
        data={"file_id": fid, "declaration": json.dumps(x["declaration"])},
    )


def _case(c: TestClient) -> str:
    r = c.post("/v1/cases", json={"name": "Harbour Dispatch clocks"})
    assert r.status_code == 201, r.text
    case_id: str = r.json()["case_id"]
    for fid in DECL["logs"]:
        r = _add_log(c, case_id, fid)
        assert r.status_code == 201, r.text
    return case_id


def _records(c: TestClient, case_id: str) -> dict[str, Any]:
    r = c.get(f"/v1/cases/{case_id}/device-records", params={"limit": 500})
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    page: dict[str, Any] = r.json()
    return page


def _ref_map(page: dict[str, Any]) -> dict[tuple[str, int], dict[str, Any]]:
    return {(r["ref"]["file_id"], r["ref"]["source_row"]): r["ref"] for r in page["records"]}


def _body(page: dict[str, Any], anchors: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    refs = _ref_map(page)

    def ref(x: dict[str, Any]) -> dict[str, Any]:
        return refs[(x["file_id"], x["source_row"])]

    return {
        "snapshot_id": page["snapshot"]["snapshot_id"],
        "reference_file_id": DECL["reference_file_id"],
        "anchors": [
            {
                "anchor_id": a["anchor_id"],
                "role": a["role"],
                "uncertainty_s": DECL["anchor_uncertainty_s"],
                "records": [ref(r) for r in a["records"]],
            }
            for a in (DECL["anchors"] if anchors is None else anchors)
        ],
        "resets": DECL["resets"],
        "targets": [ref(t) for t in DECL["targets"]],
    }


def _reconcile(c: TestClient, case_id: str, body: dict[str, Any]) -> Any:
    return c.post(f"/v1/cases/{case_id}/clocks/reconcile", json=body)


def _truth(ref: dict[str, Any]) -> float:
    for e in TRUTH["events"].values():
        loc = e["records"].get(ref["file_id"])
        if loc and loc["source_row"] == ref["source_row"]:
            return float(e["reference_native_s"])
    raise AssertionError("not staged")


def test_ingestion_is_read_only_and_keeps_locators(cc: TestClient, store_dir: Path) -> None:
    case_id = _case(cc)
    page = _records(cc, case_id)
    assert [s["status"] for s in page["sources"]] == ["available"] * 3
    assert {s["importer"] for s in page["snapshot"]["sources"]} == {"device_log_csv"}
    logs = {log["file_id"]: log for log in page["logs"]}
    for fid, x in DECL["logs"].items():
        raw = (FIX / x["filename"]).read_bytes()
        kept = (store_dir / case_id / "files" / f"{fid}.bin").read_bytes()
        assert kept == raw
        lines = raw.decode().splitlines()
        assert logs[fid]["n_records"] == len(lines) - 1
        assert logs[fid]["declaration"] == x["declaration"]
        for r in (r for r in page["records"] if r["ref"]["file_id"] == fid):
            cells = lines[r["ref"]["source_row"] - 1].split(",")
            assert r["ref"]["native_time"] == cells[-1]
            assert r["ref"]["native_record_id"] == cells[0]
            assert r["label"] == cells[2]
    assert logs["E8"]["n_time_absent"] == 1 and logs["E9"]["n_time_unreadable"] == 1
    # Reconciling reads but never rewrites the kept bytes.
    assert _reconcile(cc, case_id, _body(page)).status_code == 200
    for fid, x in DECL["logs"].items():
        kept = (store_dir / case_id / "files" / f"{fid}.bin").read_bytes()
        assert kept == (FIX / x["filename"]).read_bytes()


def test_reconcile_oracle(cc: TestClient) -> None:
    case_id = _case(cc)
    page = _records(cc, case_id)
    r = _reconcile(cc, case_id, _body(page))
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    res = r.json()["result"]
    assert res["feature"] == "clock_reconciliation"
    assert res["observation_class"] == "derived_measurement"
    assert res["snapshot_id"] == page["snapshot"]["snapshot_id"]
    assert res["status"] == "partial" and res["reasons"] == ["insufficient_anchors"]
    p = res["payload"]
    assert p["status"] == "experimental" and p["model"] == "offset"
    anchor_ids = {a["anchor_id"] for a in p["anchors"]}
    for pl in p["placements"]:
        assert set(pl["anchor_ids"]) <= anchor_ids
        if pl["interval"] is not None:
            assert pl["interval"]["lower_s"] <= _truth(pl["ref"]) <= pl["interval"]["upper_s"]
            assert "H1" not in pl["anchor_ids"]
    rel = {(o["left"]["file_id"], o["right"]["file_id"]): o["relation"] for o in p["order"]}
    assert rel[("E7", "E8")] == "ambiguous"
    assert rel[("E7", "E9")] == rel[("E8", "E9")] == "before"
    assert [c["status"] for c in p["held_out_checks"]] == ["consistent", "consistent"]
    seg = {(s["file_id"], s["segment"]): s["status"] for s in p["segments"]}
    assert seg[("E7", 1)] == "insufficient_anchors"
    cov = {c["name"]: (c["count"], c["denominator"]) for c in res["coverage"]}
    assert cov["targets_placed"] == (3, 4)
    labels = {r["label"] for r in page["records"]}
    assert not any(f'"{label}"' in r.text for label in labels)


def test_duplicate_ids_ambiguous_match_and_contradiction(cc: TestClient) -> None:
    case_id = _case(cc)
    page = _records(cc, case_id)
    a1 = DECL["anchors"][0]
    dup = _reconcile(cc, case_id, _body(page, [*DECL["anchors"], {**a1, "role": "fit"}])).json()
    assert dup["result"]["status"] == "partial"
    seg = {(s["file_id"], s["segment"]): s["status"] for s in dup["result"]["payload"]["segments"]}
    assert seg[("E7", 0)] == seg[("E8", 0)] == "ambiguous_anchors"
    assert {o["relation"] for o in dup["result"]["payload"]["order"]} == {"unavailable"}

    echo = DECL["ambiguous_match"]["extra_record"]
    two = [{**a1, "records": [*a1["records"], echo]}, *DECL["anchors"][1:]]
    amb = _reconcile(cc, case_id, _body(page, two)).json()["result"]["payload"]
    seg = {(s["file_id"], s["segment"]): s["status"] for s in amb["segments"]}
    assert seg[("E7", 0)] == "ambiguous_anchors" and seg[("E8", 0)] == "bounded"

    h1_cctv = next(r for r in DECL["anchors"][2]["records"] if r["file_id"] == "E7")
    a2 = DECL["anchors"][1]
    bad = [a1, {**a2, "records": [h1_cctv if r["file_id"] == "E7" else r for r in a2["records"]]}]
    res = _reconcile(cc, case_id, _body(page, bad)).json()["result"]
    seg = {(s["file_id"], s["segment"]): s["status"] for s in res["payload"]["segments"]}
    assert seg[("E7", 0)] == "inconsistent_anchors"
    assert "inconsistent_anchors" in res["reasons"]


def test_reconcile_refuses_bad_refs(cc: TestClient) -> None:
    case_id = _case(cc)
    page = _records(cc, case_id)
    body = _body(page)

    def call(change: Callable[[dict[str, Any]], None]) -> Any:
        b = json.loads(json.dumps(body))
        change(b)
        return _reconcile(cc, case_id, b)

    def code(resp: Any) -> tuple[int, str]:
        return resp.status_code, resp.json()["code"]

    def other_case(b: dict[str, Any]) -> None:
        b["targets"][0]["case_id"] = "f" * 32

    def tampered(b: dict[str, Any]) -> None:
        b["targets"][0]["native_time"] = "2026-03-14 21:03:22.5"

    def missing_row(b: dict[str, Any]) -> None:
        b["targets"][0]["source_row"] = 999

    def no_reference(b: dict[str, Any]) -> None:
        b["anchors"][0]["records"] = b["anchors"][0]["records"][1:]

    def stale(b: dict[str, Any]) -> None:
        b["snapshot_id"] = "0" * 32

    def unknown_ref_log(b: dict[str, Any]) -> None:
        b["reference_file_id"] = "E1"

    def unreadable_anchor(b: dict[str, Any]) -> None:
        bad = next(r for r in page["records"] if r["native_time_status"] == "unreadable")
        b["anchors"][0]["records"][0] = bad["ref"]

    assert code(call(other_case)) == (422, "ref_other_case")
    assert code(call(tampered)) == (409, "revision_incompatible")
    assert code(call(missing_row)) == (404, "ref_not_found")
    assert code(call(no_reference)) == (422, "anchor_reference")
    assert code(call(stale)) == (409, "snapshot_changed")
    assert code(call(unknown_ref_log)) == (422, "unknown_file")
    assert code(call(unreadable_anchor)) == (422, "anchor_time_unreadable")
    assert call(lambda b: b.update(model="drift")).status_code == 400


def test_changed_bytes_and_bad_declarations(cc: TestClient, store_dir: Path) -> None:
    case_id = _case(cc)
    page = _records(cc, case_id)
    x = DECL["logs"]["E9"]
    raw = (FIX / x["filename"]).read_bytes()
    bad = {**x["declaration"], "time_column": "When"}
    r = cc.post(
        f"/v1/cases/{case_id}/device-logs",
        files={"file": (x["filename"], raw, "text/csv")},
        data={"declaration": json.dumps(bad)},
    )
    assert r.status_code == 422 and r.json()["code"] == "declaration_mismatch"
    assert "When" not in r.text
    r = cc.post(
        f"/v1/cases/{case_id}/device-logs",
        files={"file": (x["filename"], raw, "text/csv")},
        data={"declaration": "{}"},
    )
    assert r.status_code == 400
    assert _add_log(cc, case_id, "E9").status_code == 409  # label taken
    path = store_dir / case_id / "files" / "E9.bin"
    path.write_bytes(raw + b"AC-9999,Staff door,DOOR_CLOSED,14/03/2026 21:09:00\n")
    after = _records(cc, case_id)
    assert {s["file_id"]: s["reason"] for s in after["sources"]}["E9"] == "source_changed"
    r = _reconcile(cc, case_id, _body(page))
    assert r.status_code == 409 and r.json()["code"] == "source_unavailable"


def test_device_logs_stay_out_of_message_features(cc: TestClient, audit: AuditLog) -> None:
    case_id = _case(cc)
    raw = (DEMO / "E1-dispatch-discord.json").read_bytes()
    r = cc.post(
        f"/v1/cases/{case_id}/files",
        files={"file": ("E1-dispatch-discord.json", raw, "application/json")},
    )
    assert r.status_code == 201, r.text
    assert r.json()["file_id"] == "E10"  # shares the label space with the device logs
    ev = cc.get(f"/v1/cases/{case_id}/evidence/events")
    assert ev.status_code == 200
    # One case snapshot (RP01) lists every exhibit; the events come from E10 alone.
    assert [s["file_id"] for s in ev.json()["snapshot"]["sources"]] == ["E7", "E8", "E9", "E10"]
    assert [s["file_id"] for s in ev.json()["sources"]] == ["E10"]
    tl = cc.get(f"/v1/cases/{case_id}/timeline")
    assert tl.status_code == 200 and tl.json()["result"]["status"] == "ready"
    # The audit names the declaration's columns and the hash, never a cell value.
    trail = json.dumps([e for e in audit.entries() if e.get("event") == "case_device_log_added"])
    assert "dvr_time" in trail and "DOOR_FORCED" not in trail and "21:02:43" not in trail
    # Deleting a device log removes it from the device snapshot.
    assert cc.delete(f"/v1/cases/{case_id}/files/E8").status_code == 204
    assert [log["file_id"] for log in _records(cc, case_id)["logs"]] == ["E7", "E9"]
