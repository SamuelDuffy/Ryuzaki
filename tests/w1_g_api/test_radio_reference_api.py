"""Gap 10 tower and BSSID reference lookup API: the oracle through the routes.

Fixtures: tests/fixtures/synthetic_only/radio_reference (reference, E3 Wi-Fi scan log) and the
BT05 carrier records (sectors_harbour E1). `expected.json` is read here to check the result,
never by the API.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.settings import Settings

from .conftest import FakeClock

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only"
RADIO = FIX / "radio_reference"
REF = RADIO / "reference" / "harbour-synthetic-v1"
DECL: dict[str, Any] = json.loads((RADIO / "declarations.json").read_text())
EXPECTED: dict[str, Any] = json.loads((RADIO / "expected.json").read_text())
SECTORS: dict[str, Any] = json.loads((FIX / "sectors_harbour" / "declarations.json").read_text())
LOOKUPS = [DECL["lookups"]["cell"], DECL["lookups"]["bssid"]]


@pytest.fixture
def audit(clock: FakeClock) -> AuditLog:
    return AuditLog(clock)


def _client(
    make_client: Callable[..., TestClient], tmp_path: Path, audit: AuditLog, ref: Path
) -> TestClient:
    return make_client(
        settings=Settings(cases_dir=tmp_path / "store", radio_reference_dir=ref), audit=audit
    )


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, audit: AuditLog) -> TestClient:
    return _client(make_client, tmp_path, audit, REF)


def _upload(c: TestClient, case_id: str, fid: str, path: Path, decl: dict[str, Any]) -> None:
    r = c.post(
        f"/v1/cases/{case_id}/exhibits",
        files={"file": (path.name, path.read_bytes(), "text/csv")},
        data={"file_id": fid, "reader": "device_log_csv", "declaration": json.dumps(decl)},
    )
    assert r.status_code == 201, r.text


def _case(c: TestClient) -> str:
    r = c.post("/v1/cases", json={"name": "Harbour Dispatch reference lookup"})
    assert r.status_code == 201, r.text
    case_id: str = r.json()["case_id"]
    e1 = SECTORS["exhibits"]["E1"]
    _upload(c, case_id, "E1", FIX / "sectors_harbour" / e1["filename"], e1["declaration"])
    e3 = DECL["exhibits"]["E3"]
    _upload(c, case_id, "E3", RADIO / e3["filename"], e3["declaration"])
    return case_id


def _lookup(c: TestClient, case_id: str, **over: Any) -> Any:
    return c.post(f"/v1/cases/{case_id}/radio-reference/lookup", json={"sources": LOOKUPS, **over})


def test_reference_status(cc: TestClient) -> None:
    r = cc.get("/v1/radio-reference")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    out = r.json()
    assert out["status"] == "available"
    p = out["reference"]
    assert (p["reference_id"], p["revision"], p["snapshot_date"]) == (
        "harbour-synthetic",
        "v1",
        "2026-06-30",
    )
    assert p["synthetic"] is True
    assert p["data_sha256"] == hashlib.sha256((REF / "reference.csv").read_bytes()).hexdigest()


def test_oracle_through_the_route(cc: TestClient) -> None:
    case_id = _case(cc)
    r = _lookup(cc, case_id)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    out = r.json()
    res = out["result"]
    assert res["feature"] == "radio_reference_lookup"
    assert res["observation_class"] == "observed_fact"
    assert res["status"] == "partial"
    assert res["scope"]["file_ids"] == ["E1", "E3"]
    pl = res["payload"]
    assert pl["status"] == "experimental"
    assert pl["scope"] == "reference_location_of_transmitter"
    assert set(pl["excludes"]) == {"device_position", "person_attribution"}
    assert "not where any device was" in pl["statement"]
    assert pl["reference"]["revision"] == "v1"
    got = {(r["source"], r["ref"]["locator"]["native_record_id"]): r for r in pl["rows"]}
    for i, kind in enumerate(("cell", "bssid")):
        for rid, want in EXPECTED[kind].items():
            assert got[(i, rid)]["state"] == want["state"], rid
    # Every row opens its input record: a record locator on the exhibit's revision.
    w01 = got[(1, "W01")]
    assert w01["ref"]["file_id"] == "E3" and w01["ref"]["locator"]["kind"] == "record"
    assert w01["ref"]["locator"]["source_line"] == 2
    # Every link names a reference record by its line; the precision travels with it.
    rec = pl["records"][w01["links"][0]["record_index"]]
    assert (rec["record_id"], rec["line"], rec["precision_m"]) == ("R-W01", 12, 60.0)
    cov = {c["name"]: c for c in res["coverage"]}
    n = len(EXPECTED["cell"]) + len(EXPECTED["bssid"])
    assert sum(c["count"] for c in cov.values()) == n
    for state in ("known", "conflicting", "stale", "absent", "key_missing", "key_invalid"):
        want = sum(w["state"] == state for k in ("cell", "bssid") for w in EXPECTED[k].values())
        assert cov[f"{state}_keys"]["count"] == want, state
        assert cov[f"{state}_keys"]["denominator"] == n
    assert [s["status"] for s in out["sources"]] == ["available", "available"]


def test_coordinate_link_replays_to_the_reference_record(cc: TestClient) -> None:
    case_id = _case(cc)
    pl = _lookup(cc, case_id).json()["result"]["payload"]
    prov = pl["reference"]
    for rec in pl["records"]:
        r = cc.get(
            f"/v1/radio-reference/records/{rec['line']}",
            params={"revision": prov["revision"], "data_sha256": prov["data_sha256"]},
        )
        assert r.status_code == 200, r.text
        replay = r.json()
        assert replay["record"] == rec
        assert replay["reference"] == prov
        assert replay["written"].startswith(rec["record_id"] + ",")
    gone = cc.get("/v1/radio-reference/records/99", params={"revision": "v1"})
    assert gone.status_code == 404 and gone.json()["code"] == "unknown_record"
    other = cc.get("/v1/radio-reference/records/2", params={"revision": "v0"})
    assert other.status_code == 409 and other.json()["code"] == "reference_changed"


def test_same_input_same_result_and_pins(cc: TestClient) -> None:
    case_id = _case(cc)
    a, b = _lookup(cc, case_id).json(), _lookup(cc, case_id).json()
    assert a["result"]["result_id"] == b["result"]["result_id"]
    ok = _lookup(cc, case_id, snapshot_id=a["snapshot"]["snapshot_id"], reference_revision="v1")
    assert ok.status_code == 200
    snap = _lookup(cc, case_id, snapshot_id="0" * 32)
    assert snap.status_code == 409 and snap.json()["code"] == "snapshot_changed"
    rev = _lookup(cc, case_id, reference_revision="v0")
    assert rev.status_code == 409 and rev.json()["code"] == "reference_changed"


def test_a_changed_reference_changes_the_result_and_breaks_old_replays(
    make_client: Callable[..., TestClient], tmp_path: Path, audit: AuditLog
) -> None:
    folder = tmp_path / "ref"
    shutil.copytree(REF, folder)
    c = _client(make_client, tmp_path, audit, folder)
    case_id = _case(c)
    before = _lookup(c, case_id).json()["result"]
    data = (folder / "reference.csv").read_text() + (
        "R-W06,bssid,02:00:00:00:00:99,41.51,-71.09,30,2025-01-01,2026-06-01,synthetic-x\n"
    )
    (folder / "reference.csv").write_text(data, newline="")
    m = json.loads((folder / "reference.json").read_text())
    m |= {"revision": "v2", "data_sha256": hashlib.sha256(data.encode()).hexdigest()}
    (folder / "reference.json").write_text(json.dumps(m, indent=1))
    after = _lookup(c, case_id).json()["result"]
    assert after["result_id"] != before["result_id"]
    w05 = next(
        r for r in after["payload"]["rows"] if r["ref"]["locator"]["native_record_id"] == "W05"
    )
    assert w05["state"] == "known"
    old = c.get("/v1/radio-reference/records/2", params={"revision": "v1"})
    assert old.status_code == 409 and old.json()["code"] == "reference_changed"


def test_unusable_reference_is_unavailable(
    make_client: Callable[..., TestClient], tmp_path: Path, audit: AuditLog
) -> None:
    folder = tmp_path / "ref"
    shutil.copytree(REF, folder)
    with (folder / "reference.csv").open("a") as f:
        f.write("R-X,cell,1/1,95,-71,50,2025-01-01,2026-01-01,s\n")
    c = _client(make_client, tmp_path, audit, folder)
    st = c.get("/v1/radio-reference").json()
    assert st["status"] == "unavailable" and st["reason"] == "data_changed"
    case_id = _case(c)
    r = _lookup(c, case_id)
    assert r.status_code == 409 and r.json()["code"] == "reference_unavailable"
    missing = _client(make_client, tmp_path, audit, tmp_path / "nothing")
    assert missing.get("/v1/radio-reference").json()["reason"] == "reference_missing"


def test_fixed_errors_and_nothing_echoed(cc: TestClient, audit: AuditLog) -> None:
    case_id = _case(cc)
    bad_col = _lookup(cc, case_id, sources=[{**LOOKUPS[1], "key_columns": ["SECRET-COL"]}])
    assert bad_col.status_code == 422 and bad_col.json()["code"] == "declaration_mismatch"
    assert "SECRET-COL" not in bad_col.text
    not_rec = _lookup(cc, case_id, sources=[{**LOOKUPS[1], "file_id": "E9"}])
    assert not_rec.status_code == 422 and not_rec.json()["code"] == "unknown_file"
    dup = _lookup(cc, case_id, sources=[LOOKUPS[1], LOOKUPS[1]])
    assert dup.status_code == 422 and dup.json()["code"] == "duplicate_source"
    zone = _lookup(cc, case_id, sources=[{**LOOKUPS[1], "time_zone": "Mars/Base"}])
    assert zone.status_code == 422 and zone.json()["code"] == "invalid_time_zone"
    two = _lookup(cc, case_id, sources=[{**LOOKUPS[1], "key_columns": ["bssid", "scan_id"]}])
    assert two.status_code == 400
    # Keys are record metadata (BT05 rule): no content-view audit event, nothing logged.
    _lookup(cc, case_id)
    trail = json.dumps(audit.entries())
    assert "02:11:22:33:44:55" not in trail and "1001/1" not in trail
