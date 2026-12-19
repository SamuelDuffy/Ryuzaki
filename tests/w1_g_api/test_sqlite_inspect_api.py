"""LOWLEVEL SQLite inspection routes: read-only, snapshot-bound, metadata only; the page view
is audited before bytes are returned. Fixture: tests/fixtures/synthetic_only/sqlite_inspect."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.settings import Settings

from .conftest import FakeClock

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "sqlite_inspect"
EXP: dict[str, Any] = json.loads((FIX / "expected.json").read_text(encoding="utf-8"))
DB = (FIX / EXP["db"]).read_bytes()
WAL = (FIX / EXP["wal_file"]).read_bytes()


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock) -> TestClient:
    return make_client(
        settings=Settings(cases_dir=tmp_path / "store"),
        audit=AuditLog(clock, tmp_path / "audit.jsonl"),
    )


def _seed(c: TestClient) -> str:
    r = c.post("/v1/cases", json={"name": "SQLite (synthetic)"})
    assert r.status_code == 201
    cid: str = r.json()["case_id"]
    for fid, name, data in (("E1", EXP["db"], DB), ("E2", EXP["wal_file"], WAL)):
        r = c.post(
            f"/v1/cases/{cid}/exhibits",
            files={"file": (name, data, "application/octet-stream")},
            data={"file_id": fid},
        )
        assert r.status_code == 201, r.text
        assert r.json()["artifact_kind"] == "unsupported"
    return cid


def _inspect(c: TestClient, cid: str, body: dict[str, Any] | None = None, fid: str = "E1") -> Any:
    return c.post(f"/v1/cases/{cid}/exhibits/{fid}/sqlite-inspect", json=body or {})


def _page(c: TestClient, cid: str, body: dict[str, Any]) -> Any:
    return c.post(f"/v1/cases/{cid}/exhibits/E1/sqlite-page", json=body)


def test_inspect_without_wal(cc: TestClient) -> None:
    cid = _seed(cc)
    r = _inspect(cc, cid)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    res = r.json()["result"]
    assert res["feature"] == "sqlite_inspection"
    assert res["observation_class"] == "observed_fact"
    assert res["status"] == "ready"
    p = res["payload"]
    assert p["status"] == "experimental" and p["sql_executed"] is False
    assert p["file_sha256"] == EXP["sha256"][EXP["db"]]
    assert p["wal"] is None
    rows = {r["rowid"]: r for r in p["rows"] if r["table"] == "messages"}
    assert sorted(rows) == [1, 2, 4]
    assert rows[4]["main"]["file_offset"] == EXP["messages"]["4"]["file_offset"]
    fb = [f for f in p["free_space"] if f["kind"] == "freeblock"]
    assert [(f["page"], f["offset"], f["status"]) for f in fb] == [
        (2, 402, "unallocated_status_unknown")
    ]
    assert [(f["page"], f["status"]) for f in p["freelist"]] == [
        (3, "possible_remnants"),
        (4, "possible_remnants"),
    ]
    # Metadata only: no row text in the result.
    assert "Synthetic" not in r.text


def test_inspect_with_wal(cc: TestClient) -> None:
    cid = _seed(cc)
    r = _inspect(cc, cid, {"wal_file_id": "E2"})
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    assert res["scope"]["file_ids"] == ["E1", "E2"]
    p = res["payload"]
    assert p["wal"]["file_sha256"] == EXP["sha256"][EXP["wal_file"]]
    frames = {f["frame"]: f for f in p["wal"]["frames"]}
    assert {n: f["state"] for n, f in frames.items()} == {
        1: "committed",
        2: "committed",
        3: "after_last_commit",
        4: "salt_mismatch",
    }
    assert frames[2]["page_offset"] == EXP["wal"]["frames"][1]["page_offset"]
    states = {r["rowid"]: r["state"] for r in p["rows"] if r["table"] == "messages"}
    assert states == {
        1: "allocated",
        2: "changed_in_wal",
        4: "absent_after_commit",
        5: "added_in_wal",
    }
    assert "Synthetic" not in r.text


def test_snapshot_and_format_errors(cc: TestClient) -> None:
    cid = _seed(cc)
    assert _inspect(cc, cid, {"snapshot_id": "0" * 32}).status_code == 409
    r = _inspect(cc, cid, fid="E2")
    assert (r.status_code, r.json()["code"]) == (422, "not_sqlite")
    r = _inspect(cc, cid, {"wal_file_id": "E1"})
    assert r.json()["code"] == "wal_is_database"
    assert _inspect(cc, cid, fid="E9").status_code == 404
    r = _inspect(cc, cid, {"wal_file_id": "E9"})
    assert r.status_code == 404


def test_bad_wal_is_reported_not_used(cc: TestClient) -> None:
    cid = _seed(cc)
    r = cc.post(
        f"/v1/cases/{cid}/exhibits",
        files={"file": ("junk-wal", b"\x00" * 64, "application/octet-stream")},
        data={"file_id": "E3"},
    )
    assert r.status_code == 201
    res = _inspect(cc, cid, {"wal_file_id": "E3"}).json()["result"]
    assert res["status"] == "partial" and "wal_unusable" in res["reasons"]
    assert res["payload"]["wal"]["usable"] is False
    assert res["payload"]["wal"]["unusable_reason"] == "not_a_wal"


def test_page_view_is_audited_and_maps_regions(
    cc: TestClient, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    cid = _seed(cc)
    caplog.set_level(logging.DEBUG)
    r = _page(cc, cid, {"source": "db", "page": 2})
    assert r.status_code == 200, r.text
    v = r.json()
    assert (v["page"], v["file_offset"], v["page_size"], v["role"]) == (2, 512, 512, "table")
    raw = bytes.fromhex(v["bytes_hex"])
    assert raw == DB[512:1024]
    cells = {x["rowid"]: x["offset"] for x in v["regions"] if x["kind"] == "cell"}
    assert cells == {int(k): w["cell_offset"] for k, w in EXP["messages"].items()}
    assert any(x["kind"] == "freeblock" and x["offset"] == 402 for x in v["regions"])

    r = _page(cc, cid, {"source": "wal", "frame": 2, "wal_file_id": "E2"})
    assert r.status_code == 200, r.text
    w = r.json()
    f2 = EXP["wal"]["frames"][1]
    assert (w["file_id"], w["frame"], w["page"], w["file_offset"]) == (
        "E2",
        2,
        2,
        f2["page_offset"],
    )
    assert bytes.fromhex(w["bytes_hex"]) == WAL[f2["page_offset"] : f2["page_offset"] + 512]

    audit = [json.loads(x) for x in (tmp_path / "audit.jsonl").read_text().splitlines()]
    viewed = [e for e in audit if e["event"] == "content_viewed" and e.get("kind") == "sqlite_page"]
    assert [(e["file_id"], e["page"], e["frame"]) for e in viewed] == [
        ("E1", 2, None),
        ("E2", 2, 2),
    ]
    text = (tmp_path / "audit.jsonl").read_text() + caplog.text
    assert "Synthetic" not in text


def test_page_view_errors(cc: TestClient) -> None:
    cid = _seed(cc)
    assert _page(cc, cid, {"source": "db"}).json()["code"] == "page_required"
    assert _page(cc, cid, {"source": "db", "page": 99}).status_code == 404
    assert _page(cc, cid, {"source": "wal", "frame": 1}).json()["code"] == "wal_required"
    r = _page(cc, cid, {"source": "wal", "frame": 9, "wal_file_id": "E2"})
    assert r.json()["code"] == "frame_not_found"
