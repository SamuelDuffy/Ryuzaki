"""Carrier CDR exhibits through the API (gap 5): upload with a profile, normalized rows and
exclusions with their source rows, overlap across uploads, Timeline placement through the
artifact table, the record view, the audit, and fixed error codes.

Fixture: tests/fixtures/synthetic_only/cdr_carrier (scripts/make_cdr_fixtures.py). The API sees
the CSVs and the declarations only; `expected.json` is read here to check results.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.settings import Settings

from .conftest import FakeClock

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "cdr_carrier"
EXP: dict[str, Any] = json.loads((FIX / "expected.json").read_text())
TAG = {"E1": "A", "E2": "B"}


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=AuditLog(clock))


def _upload(c: TestClient, case_id: str, fid: str, name: str, decl: Any) -> Any:
    return c.post(
        f"/v1/cases/{case_id}/exhibits",
        files={"file": (name, (FIX / name).read_bytes(), "text/csv")},
        data={"file_id": fid, "reader": "carrier_cdr_csv", "declaration": json.dumps(decl)},
    )


@pytest.fixture
def case_id(cc: TestClient) -> str:
    r = cc.post("/v1/cases", json={"name": "CDR (synthetic)"})
    assert r.status_code == 201, r.text
    cid: str = r.json()["case_id"]
    for fid, name in (("E1", "profile-a.csv"), ("E2", "profile-b.csv")):
        r = _upload(cc, cid, fid, name, EXP["profiles"][name])
        assert r.status_code == 201, r.text
        assert r.json()["state"] == "readable"
    return cid


def _events(cc: TestClient, case_id: str, **body: Any) -> Any:
    r = cc.post(f"/v1/cases/{case_id}/cdr/events", json=body)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    return r.json()


def test_rows_exclusions_and_overlap_through_the_route(cc: TestClient, case_id: str) -> None:
    out = _events(cc, case_id)
    pl = out["payload"]
    assert pl["normalizer"] == "cdr-v1" and "not_a_handset_location" in pl["limits"]
    assert pl["n_rows"] == len(EXP["rows"]["profile-a.csv"]) + len(EXP["rows"]["profile-b.csv"])
    assert pl["n_normalized"] == EXP["case"]["n_normalized_kept"]
    for row in pl["rows"]:
        name = "profile-a.csv" if row["file_id"] == "E1" else "profile-b.csv"
        want = EXP["rows"][name][row["record"]["record_index"]]
        loc = row["ref"]["locator"]
        assert loc["record_index"] == row["record"]["record_index"]
        assert loc["source_line"] == row["record"]["source_line"]
        if want["status"] == "excluded":
            assert row["status"] == "excluded" and row["reasons"] == want["reasons"]

    def at(ref: Any) -> str:
        return f"{TAG[ref['file_id']]}:{ref['locator']['record_index']}"

    dups = [
        {"row": at(r["ref"]), "reason": r["reasons"][0], "of": at(r["duplicate_of"])}
        for r in pl["rows"]
        if r["duplicate_of"]
    ]
    assert dups == EXP["case"]["duplicates"]
    (ov,) = pl["overlaps"]
    assert ov["n_duplicates"] == EXP["case"]["overlap"]["n_duplicates"]
    assert [x["file_id"] for x in pl["exhibits"]] == ["E1", "E2"]
    assert pl["exhibits"][1]["time_zone"] == "Europe/London"
    assert len(pl["connections"]) == len(EXP["case"]["connections"])
    # Each row's ref resolves and opens its source record.
    excluded = next(r for r in pl["rows"] if r["reasons"] == ["direction_unknown"])
    view = cc.post(f"/v1/cases/{case_id}/artifacts/view", json={"ref": excluded["ref"]})
    assert view.status_code == 200, view.text
    cells = {c["column"]: c["value"] for c in view.json()["record"]["cells"]}
    assert cells["direction"] == "FWD"


def test_scope_and_snapshot_pin(cc: TestClient, case_id: str) -> None:
    one = _events(cc, case_id, file_ids=["E2"])["payload"]
    assert {r["file_id"] for r in one["rows"]} == {"E2"} and one["overlaps"] == []
    assert not any(r["duplicate_of"] for r in one["rows"])  # nothing to duplicate alone
    snap = _events(cc, case_id)["snapshot_id"]
    assert _events(cc, case_id, snapshot_id=snap)["snapshot_id"] == snap
    r = cc.post(f"/v1/cases/{case_id}/cdr/events", json={"snapshot_id": "0" * 32})
    assert r.status_code == 409 and r.json()["code"] == "snapshot_changed"


def test_rows_are_placed_on_the_timeline_by_their_normalized_time(
    cc: TestClient, case_id: str
) -> None:
    rows = cc.get(f"/v1/cases/{case_id}/artifacts?file_id=E1&file_id=E2&limit=200").json()["rows"]
    by = {(r["ref"]["file_id"], r["ref"]["locator"]["record_index"]): r for r in rows}
    for fid, name in (("E1", "profile-a.csv"), ("E2", "profile-b.csv")):
        for w in EXP["rows"][name]:
            row = by[(fid, w["index"])]
            want = w.get("timeline", "explicit")
            assert row["time_status"] == want, (fid, w["index"])
            if w["status"] == "normalized":
                k = next(k for k in EXP["known_events"] if k["id"] == w["known"])
                assert row["timestamp"]["utc"].replace("+00:00", "Z") == k["utc"]
    q = "file_id=E2&tz=UTC&granularity=day&include_assumed=false"
    sc = cc.get(f"/v1/cases/{case_id}/timeline/mixed?{q}").json()["result"]["payload"][
        "status_counts"
    ]
    assert sc["n_native_only"] == 2  # the skipped and the repeated local hour
    assert sc["n_counted"] == 7


def test_viewing_is_audited_with_ids_and_counts_only(cc: TestClient, case_id: str) -> None:
    _events(cc, case_id)
    ev = [
        e
        for e in cc.get(f"/v1/cases/{case_id}/history").json()["events"]
        if e.get("kind") == "artifact_cdr"
    ]
    assert sorted((e["file_id"], e["n_shown"]) for e in ev) == [("E1", 13), ("E2", 9)]
    blob = json.dumps(ev)
    assert "7700900" not in blob and "FWD" not in blob


def test_audit_failure_returns_no_rows(
    cc: TestClient, case_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ryuzaki_api.cases import CaseStore

    def boom(*a: Any, **k: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(CaseStore, "record", boom)
    r = cc.post(f"/v1/cases/{case_id}/cdr/events", json={})
    assert r.status_code == 500 and "7700900" not in r.text


def test_profiles_and_refusals_use_fixed_codes(cc: TestClient, case_id: str) -> None:
    p = cc.get(f"/v1/cases/{case_id}/cdr/profiles").json()
    assert [x["name"] for x in p["profiles"]] == ["cdr_profile_a_v1", "cdr_profile_b_v1"]
    for fid, name, decl, code in (
        ("E9", "profile-b.csv", {"profile": "cdr_profile_b_v1"}, None),
        (
            "E10",
            "profile-a.csv",
            {"profile": "cdr_profile_a_v1", "time_zone": "Europe/London"},
            "time_zone_not_applicable",
        ),
        (
            "E10",
            "profile-b.csv",
            {"profile": "cdr_profile_b_v1", "time_zone": "Mars/Base"},
            "invalid_time_zone",
        ),
        ("E10", "profile-b.csv", {"profile": "cdr_profile_a_v1"}, "profile_mismatch"),
    ):
        r = _upload(cc, case_id, fid, name, decl)
        if code is None:
            assert r.status_code == 201, r.text  # no zone: kept, its rows are excluded
            rows = _events(cc, case_id, file_ids=["E9"])["payload"]["rows"]
            assert all("time_zone_undeclared" in x["reasons"] for x in rows)
            continue
        assert r.status_code == 422 and r.json()["code"] == code
        assert "Mars" not in r.text
