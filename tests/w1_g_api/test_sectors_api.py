"""BT05 sector check API: the oracle through the route on record exhibits (RP01).

Fixture: tests/fixtures/synthetic_only/sectors_harbour (scripts/make_sectors_harbour.py). The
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

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "sectors_harbour"
DECL: dict[str, Any] = json.loads((FIX / "declarations.json").read_text())
TRUTH: dict[str, Any] = json.loads((FIX / "truth.json").read_text())["rows"]


@pytest.fixture
def audit(clock: FakeClock) -> AuditLog:
    return AuditLog(clock)


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, audit: AuditLog) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=audit)


def _case(c: TestClient) -> str:
    r = c.post("/v1/cases", json={"name": "Harbour Dispatch sectors"})
    assert r.status_code == 201, r.text
    case_id: str = r.json()["case_id"]
    for fid, x in DECL["exhibits"].items():
        r = c.post(
            f"/v1/cases/{case_id}/exhibits",
            files={"file": (x["filename"], (FIX / x["filename"]).read_bytes(), "text/csv")},
            data={
                "file_id": fid,
                "reader": "device_log_csv",
                "declaration": json.dumps(x["declaration"]),
            },
        )
        assert r.status_code == 201, r.text
    return case_id


def _check(c: TestClient, case_id: str, **over: Any) -> Any:
    body = {"events": DECL["events"], "inventory": DECL["inventory"], **over}
    return c.post(f"/v1/cases/{case_id}/sectors/check", json=body)


def test_oracle_through_the_route(cc: TestClient) -> None:
    case_id = _case(cc)
    r = _check(cc, case_id)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    out = r.json()
    res = out["result"]
    assert res["feature"] == "sector_record_consistency"
    assert res["observation_class"] == "derived_measurement"
    assert res["status"] == "partial"
    assert res["snapshot_id"] == out["snapshot"]["snapshot_id"]
    assert res["scope"]["file_ids"] == ["E1", "E2"]
    pl = res["payload"]
    assert pl["status"] == "experimental" and pl["scope"] == "sector_records_only"
    assert set(pl["excludes"]) == {"handset_location", "person_attribution"}
    got = {x["ref"]["native_record_id"]: x for x in pl["rows"]}
    assert set(got) == set(TRUTH)
    for rec_id, want in TRUTH.items():
        assert (got[rec_id]["verdict"], got[rec_id]["reasons"]) == (
            want["verdict"],
            want["reasons"],
        ), rec_id
    cov = {c["name"]: c for c in res["coverage"]}
    definite = sum(w["verdict"] in ("agrees", "disagrees") for w in TRUTH.values())
    assert cov["records_with_a_verdict"]["count"] == definite
    assert cov["records_with_a_verdict"]["denominator"] == len(TRUTH)
    assert cov["unresolved_inventory_rows"]["count"] == 2
    # Source records carry record locators (exhibit, revision, source line).
    first = pl["inventory"][0]["ref"]
    assert first["file_id"] == "E2" and first["source_row"] == 2
    assert [s["status"] for s in out["sources"]] == ["available", "available"]


def test_same_input_same_result_and_snapshot_pin(cc: TestClient) -> None:
    case_id = _case(cc)
    a, b = _check(cc, case_id).json(), _check(cc, case_id).json()
    assert a["result"]["result_id"] == b["result"]["result_id"]
    pinned = _check(cc, case_id, snapshot_id=a["snapshot"]["snapshot_id"])
    assert pinned.status_code == 200
    stale = _check(cc, case_id, snapshot_id="0" * 32)
    assert stale.status_code == 409 and stale.json()["code"] == "snapshot_changed"


def test_undeclared_zone_makes_every_decided_record_abstain(cc: TestClient) -> None:
    case_id = _case(cc)
    r = _check(cc, case_id, events={**DECL["events"], "time_zone": None})
    res = r.json()["result"]
    assert r.status_code == 200
    assert "time_zone_undeclared" in res["reasons"]
    assert not any(
        x["verdict"] in ("agrees", "disagrees")
        for x in res["payload"]["rows"]
        if x["reasons"] != ["identifier_missing"]
    )


def test_all_abstained_is_insufficient(cc: TestClient) -> None:
    case_id = _case(cc)
    r = _check(
        cc,
        case_id,
        events={**DECL["events"], "time_zone": None},
        inventory={**DECL["inventory"], "time_zone": None},
    )
    assert r.json()["result"]["status"] == "insufficient"


def test_errors_are_fixed_codes_and_echo_nothing(cc: TestClient) -> None:
    case_id = _case(cc)
    bad_col = _check(cc, case_id, events={**DECL["events"], "site_column": "secret_col"})
    assert bad_col.status_code == 422 and bad_col.json()["code"] == "declaration_mismatch"
    assert "secret_col" not in bad_col.text
    zone = _check(cc, case_id, events={**DECL["events"], "time_zone": "Mars/Olympus"})
    assert zone.status_code == 422 and zone.json()["code"] == "invalid_time_zone"
    same = _check(cc, case_id, inventory={**DECL["inventory"], "file_id": "E1"})
    assert same.status_code == 422 and same.json()["code"] == "same_exhibit"
    missing = _check(cc, case_id, inventory={**DECL["inventory"], "file_id": "E9"})
    assert missing.status_code == 422 and missing.json()["code"] == "unknown_file"
    no_case = cc.post(
        "/v1/cases/" + "0" * 32 + "/sectors/check",
        json={"events": DECL["events"], "inventory": DECL["inventory"]},
    )
    assert no_case.status_code == 404


def test_no_cell_values_in_the_audit_trail(cc: TestClient, audit: AuditLog) -> None:
    case_id = _case(cc)
    assert _check(cc, case_id).status_code == 200
    trail = json.dumps(audit.entries(), default=str)
    for cell in ("WO-101", "TWR-A", "1001"):
        assert cell not in trail
