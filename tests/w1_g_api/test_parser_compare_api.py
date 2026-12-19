"""BT07 parser-comparison route: read-only, snapshot-bound, metadata only.

Fixture: tests/fixtures/synthetic_only/sms_backup (hand-seeded; see its expected.json).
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

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "sms_backup"
EXP: dict[str, Any] = json.loads((FIX / "expected.json").read_text(encoding="utf-8"))


@pytest.fixture
def store_dir(tmp_path: Path) -> Path:
    return tmp_path / "store"


@pytest.fixture
def audit_path(tmp_path: Path) -> Path:
    return tmp_path / "audit.jsonl"


@pytest.fixture
def cc(
    make_client: Callable[..., TestClient], store_dir: Path, audit_path: Path, clock: FakeClock
) -> TestClient:
    return make_client(settings=Settings(cases_dir=store_dir), audit=AuditLog(clock, audit_path))


def _case(c: TestClient) -> str:
    r = c.post("/v1/cases", json={"name": "BT07 (synthetic)"})
    assert r.status_code == 201
    cid: str = r.json()["case_id"]
    return cid


def _add(c: TestClient, cid: str, case: str, file_id: str = "E1") -> None:
    name = EXP["files"][case]["filename"]
    r = c.post(
        f"/v1/cases/{cid}/exhibits",
        files={"file": (name, (FIX / name).read_bytes(), "application/xml")},
        data={"file_id": file_id},
    )
    assert r.status_code == 201
    assert r.json()["state"] == "unsupported"


def _compare(
    c: TestClient, cid: str, file_id: str = "E1", body: dict[str, Any] | None = None
) -> Any:
    return c.post(f"/v1/cases/{cid}/exhibits/{file_id}/parser-compare", json=body or {})


def test_compare_returns_a_bound_experimental_result(cc: TestClient) -> None:
    cid = _case(cc)
    _add(cc, cid, "planted")
    r = _compare(cc, cid)
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    out = r.json()
    res = out["result"]
    assert res["feature"] == "parser_comparison"
    assert res["observation_class"] == "derived_measurement"
    assert res["snapshot_id"] == out["snapshot"]["snapshot_id"]
    assert res["status"] == "partial"
    assert {"unreadable_row", "unparsed_remainder"} <= set(res["reasons"])
    p = res["payload"]
    assert p["status"] == "experimental"
    assert "does not show the export is complete" in p["notice"]
    assert [s["records_read"] for s in p["parsers"]] == [11, 7]
    # Same bytes, same result.
    assert _compare(cc, cid).json()["result"]["result_id"] == res["result_id"]


def test_clean_export_is_ready_with_no_findings(cc: TestClient) -> None:
    cid = _case(cc)
    _add(cc, cid, "clean")
    res = _compare(cc, cid).json()["result"]
    assert res["status"] == "ready" and res["payload"]["n_findings"] == 0


def test_the_exhibit_bytes_are_not_changed(cc: TestClient, store_dir: Path) -> None:
    cid = _case(cc)
    _add(cc, cid, "planted")
    before = sorted(p.read_bytes() for p in store_dir.rglob("*.bin"))
    assert _compare(cc, cid).status_code == 200
    assert sorted(p.read_bytes() for p in store_dir.rglob("*.bin")) == before


def test_refusals_use_fixed_codes(cc: TestClient) -> None:
    cid = _case(cc)
    r = cc.post(
        f"/v1/cases/{cid}/exhibits",
        files={"file": ("other.xml", b"<?xml version='1.0'?><other/>", "application/xml")},
        data={"file_id": "E1"},
    )
    assert r.status_code == 201
    assert _compare(cc, cid).json()["code"] == "not_this_format"
    assert _compare(cc, cid, "E9").status_code == 404
    _add(cc, cid, "clean", "E2")
    stale = _compare(cc, cid, "E2", {"snapshot_id": "0" * 32})
    assert stale.status_code == 409 and stale.json()["code"] == "snapshot_changed"
    other = _case(cc)
    assert _compare(cc, other, "E2").status_code == 404


def test_no_message_text_reaches_the_response_or_the_audit_trail(
    cc: TestClient, audit_path: Path
) -> None:
    cid = _case(cc)
    _add(cc, cid, "planted")
    raw = _compare(cc, cid).text
    audit = audit_path.read_text(encoding="utf-8") if audit_path.exists() else ""
    for rec in EXP["files"]["planted"]["records"]:
        for text in (rec["body"], rec["address"], rec["native_id"]):
            assert text not in raw or len(text) <= 5
            assert text not in audit or len(text) <= 5
    assert "Synthetic" not in raw
