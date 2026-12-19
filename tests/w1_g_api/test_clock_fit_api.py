"""BT01 follow-ups through the API: drift fits, saved clock declarations, and their use under an
explicit policy (experimental).

Fixtures: tests/fixtures/synthetic_only/clocks_drift (scripts/make_clocks_drift.py) and
clocks_harbour. The examiner-facing calls use the CSVs and `declarations.json` only;
`truth.json` is read here to check results, never by the API.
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

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only"
DRIFT = FIX / "clocks_drift"
HARBOUR = FIX / "clocks_harbour"
DECL: dict[str, Any] = json.loads((DRIFT / "declarations.json").read_text())
TRUTH: dict[str, Any] = json.loads((DRIFT / "truth.json").read_text())
HDECL: dict[str, Any] = json.loads((HARBOUR / "declarations.json").read_text())


@pytest.fixture
def audit(clock: FakeClock) -> AuditLog:
    return AuditLog(clock)


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, audit: AuditLog) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=audit)


def _case(c: TestClient, fixture: Path, decl: dict[str, Any]) -> str:
    r = c.post("/v1/cases", json={"name": "Clock follow-ups"})
    assert r.status_code == 201, r.text
    case_id: str = r.json()["case_id"]
    for fid, x in decl["logs"].items():
        raw = (fixture / x["filename"]).read_bytes()
        r = c.post(
            f"/v1/cases/{case_id}/device-logs",
            files={"file": (x["filename"], raw, "text/csv")},
            data={"file_id": fid, "declaration": json.dumps(x["declaration"])},
        )
        assert r.status_code == 201, r.text
    return case_id


def _page(c: TestClient, case_id: str) -> dict[str, Any]:
    r = c.get(f"/v1/cases/{case_id}/device-records", params={"limit": 500})
    assert r.status_code == 200, r.text
    page: dict[str, Any] = r.json()
    return page


def _settings(
    page: dict[str, Any], decl: dict[str, Any], key: str = "anchors", **extra: Any
) -> dict[str, Any]:
    refs: dict[tuple[str, int], dict[str, Any]] = {
        (r["ref"]["file_id"], r["ref"]["source_row"]): r["ref"] for r in page["records"]
    }

    def ref(x: dict[str, Any]) -> dict[str, Any]:
        return refs[(x["file_id"], x["source_row"])]

    return {
        "reference_file_id": decl["reference_file_id"],
        "anchors": [
            {
                "anchor_id": a["anchor_id"],
                "role": a["role"],
                "uncertainty_s": decl["anchor_uncertainty_s"],
                "records": [ref(r) for r in a["records"]],
            }
            for a in decl[key]
        ],
        "resets": decl.get("resets", []),
        "targets": [ref(t) for t in decl["targets"]],
        **extra,
    }


def _drift(page: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return _settings(
        page,
        DECL,
        **{
            "model": "drift",
            "drift_ppm_max": DECL["drift_ppm_max"],
            "minimum_span_s": DECL["minimum_span_s"],
            **extra,
        },
    )


def _fit(c: TestClient, case_id: str, body: dict[str, Any]) -> Any:
    return c.post(f"/v1/cases/{case_id}/clocks/fit", json=body)


def _truth(page: dict[str, Any], ref: dict[str, Any]) -> float:
    door = next(r for r in page["records"] if r["ref"]["file_id"] == "E1")
    t0 = next(r["t"] for r in TRUTH["records"] if r["file_id"] == "E1" and r["source_row"] == 2)
    t = next(
        r["t"]
        for r in TRUTH["records"]
        if (r["file_id"], r["source_row"]) == (ref["file_id"], ref["source_row"])
    )
    return float(door["native_seconds"] + (t - int(t0)))


def test_drift_fit_places_targets_with_truth_inside(cc: TestClient) -> None:
    case_id = _case(cc, DRIFT, DECL)
    page = _page(cc, case_id)
    r = _fit(cc, case_id, {"snapshot_id": page["snapshot"]["snapshot_id"], **_drift(page)})
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    res = r.json()["result"]
    assert (res["feature"], res["feature_revision"]) == ("clock_reconciliation", "2")
    assert res["observation_class"] == "derived_measurement"
    assert res["status"] == "ready", res["reasons"]
    p = res["payload"]
    assert (p["schema_version"], p["status"], p["model"]) == ("clocks-v2", "experimental", "drift")
    (d,) = p["drift"]
    assert d["status"] == "estimated" and d["anchor_ids"] == ["A1", "A2", "A3"]
    lo, hi = d["rate_ppm_range"]
    assert lo <= TRUTH["rate_ppm"] <= hi and lo <= d["rate_ppm"] <= hi
    for x in p["placements"]:
        iv = x["interval"]
        assert x["status"] == "bounded"
        assert iv["lower_s"] <= _truth(page, x["ref"]) <= iv["upper_s"]
    assert [c["status"] for c in p["held_out_checks"]] == ["consistent"]
    assert [o["relation"] for o in p["order"]] == ["before"]
    # No label (event column) in the result.
    assert "PERSON_DETECTED" not in r.text and "MOTION_START" not in r.text


def test_offset_fit_reports_the_contradiction_and_the_rate(cc: TestClient) -> None:
    case_id = _case(cc, DRIFT, DECL)
    page = _page(cc, case_id)
    r = _fit(cc, case_id, _settings(page, DECL))
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    assert res["status"] == "insufficient"
    assert "inconsistent_anchors" in res["reasons"]
    (d,) = res["payload"]["drift"]
    assert d["status"] == "estimated" and d["rate_ppm_range"][0] > 0


def test_drift_is_withheld_with_insufficient_anchors(cc: TestClient) -> None:
    case_id = _case(cc, DRIFT, DECL)
    page = _page(cc, case_id)
    r = _fit(cc, case_id, _settings(page, DECL, "short_anchors", model="drift", drift_ppm_max=300))
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    assert res["status"] == "insufficient"
    assert {"drift_inconclusive", "insufficient_anchors"} <= set(res["reasons"])
    (d,) = res["payload"]["drift"]
    assert d["status"] == "inconclusive" and d["reason"] == "anchor_span_too_short"
    assert d["rate_ppm"] is None and d["rate_ppm_range"] is None
    assert all(x["interval"] is None for x in res["payload"]["placements"])


def test_fit_request_validation(cc: TestClient) -> None:
    case_id = _case(cc, DRIFT, DECL)
    page = _page(cc, case_id)
    for bad in (
        _settings(page, DECL, model="drift"),  # no bound
        _settings(page, DECL, drift_ppm_max=100),  # bound without the drift model
        _drift(page, drift_ppm_max=20_000),
        _drift(page, minimum_span_s=0),
        _drift(page, model="quadratic"),
    ):
        r = _fit(cc, case_id, bad)
        assert (r.status_code, r.json()["code"]) == (400, "malformed_request"), r.text
    stale = {"snapshot_id": "0" * 32, **_drift(page)}
    assert _fit(cc, case_id, stale).status_code == 409


def test_offset_fit_matches_the_v1_reconcile_route(cc: TestClient) -> None:
    case_id = _case(cc, HARBOUR, HDECL)
    page = _page(cc, case_id)
    body = _settings(page, HDECL)
    v1 = cc.post(f"/v1/cases/{case_id}/clocks/reconcile", json=body)
    v2 = _fit(cc, case_id, body)
    assert v1.status_code == v2.status_code == 200, v2.text
    a, b = v1.json()["result"], v2.json()["result"]
    assert (a["status"], a["reasons"]) == (b["status"], b["reasons"])
    for key in ("segments", "placements", "held_out_checks", "order", "limits"):
        assert a["payload"][key] == b["payload"][key], key
    assert b["payload"]["model"] == "offset" and b["payload"]["drift_ppm_max"] is None


def _save(c: TestClient, case_id: str, body: dict[str, Any], snap: str | None = None) -> Any:
    return c.post(
        f"/v1/cases/{case_id}/clock-declarations",
        json={"snapshot_id": snap, "declaration": body},
    )


def test_saved_declarations_are_versioned_and_used_only_under_the_policy(
    cc: TestClient, audit: AuditLog
) -> None:
    case_id = _case(cc, DRIFT, DECL)
    page = _page(cc, case_id)
    snap = page["snapshot"]["snapshot_id"]
    body = {"device_file_id": "E2", **_drift(page)}
    assert cc.get(f"/v1/cases/{case_id}/clock-declarations").json() == {"declarations": []}

    r = _save(cc, case_id, body, snap)
    assert r.status_code == 201, r.text
    v1 = r.json()
    assert v1["created"] is True and v1["declaration"]["version"] == 1
    assert len(v1["declaration"]["declaration_sha256"]) == 64
    same = _save(cc, case_id, body)
    assert same.status_code == 200 and same.json() == {**v1, "created": False}
    v2 = _save(cc, case_id, {**body, "drift_ppm_max": 250.0}).json()
    assert v2["created"] is True and v2["declaration"]["version"] == 2
    listed = cc.get(f"/v1/cases/{case_id}/clock-declarations")
    assert listed.headers["cache-control"] == "no-store"
    assert [d["version"] for d in listed.json()["declarations"]] == [2, 1]
    assert listed.json()["declarations"][1] == v1["declaration"]  # never edited

    # The policy is required; with it, the latest version of each device is fitted.
    assert cc.get(f"/v1/cases/{case_id}/clocks/declared").status_code == 400
    assert cc.get(f"/v1/cases/{case_id}/clocks/declared?policy=all").status_code == 400
    r = cc.get(f"/v1/cases/{case_id}/clocks/declared?policy=latest_saved&snapshot_id={snap}")
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    out = r.json()
    assert out["policy"] == "latest_saved"
    (item,) = out["items"]
    assert item["status"] == "applied" and item["declaration"]["version"] == 2
    res = item["result"]
    assert res["payload"]["drift_ppm_max"] == 250.0 and res["status"] == "ready"
    for x in res["payload"]["placements"]:
        assert x["interval"]["lower_s"] <= _truth(page, x["ref"]) <= x["interval"]["upper_s"]

    # The audit names the device, version and hash, never a native time or a label.
    trail = [e for e in audit.entries() if e.get("event") == "case_clock_declaration_saved"]
    assert [(e["file_id"], e["declaration_version"]) for e in trail] == [("E2", 1), ("E2", 2)]
    hist = cc.get(f"/v1/cases/{case_id}/history").json()
    shown = [e for e in hist["events"] if e["event"] == "case_clock_declaration_saved"]
    assert [e["declaration_version"] for e in shown] == [1, 2]
    text = json.dumps(trail)
    assert "2026-03-20" not in text and "20/03/2026" not in text and "MOTION" not in text

    # Removing the device log leaves the versions, and the policy reports them unavailable.
    assert cc.delete(f"/v1/cases/{case_id}/files/E2").status_code == 204
    after = cc.get(f"/v1/cases/{case_id}/clocks/declared?policy=latest_saved").json()
    assert [(i["status"], i["reason"]) for i in after["items"]] == [("unavailable", "unknown_file")]
    assert after["items"][0]["result"] is None
    assert len(cc.get(f"/v1/cases/{case_id}/clock-declarations").json()["declarations"]) == 2


def test_saving_refuses_declarations_that_do_not_resolve(cc: TestClient) -> None:
    case_id = _case(cc, DRIFT, DECL)
    page = _page(cc, case_id)
    body = {"device_file_id": "E2", **_drift(page)}
    cases = [
        ({**body, "device_file_id": "E1"}, 400, None),  # the reference is not a device
        ({**body, "device_file_id": "E5"}, 400, None),  # targets not on the device
        (
            {**body, "targets": [{**body["targets"][0], "native_time": "2026-03-20 22:59:16.0"}]},
            409,
            "revision_incompatible",
        ),
        (
            {
                **body,
                "anchors": [
                    {**a, "records": [r for r in a["records"] if r["file_id"] == "E2"] * 2}
                    for a in body["anchors"]
                ],
            },
            422,
            "duplicate_anchor_record",
        ),
    ]
    for bad, status, code in cases:
        r = _save(cc, case_id, bad)
        assert r.status_code == status, r.text
        if code:
            assert r.json()["code"] == code
        assert "22:59" not in r.text
    assert _save(cc, case_id, body, "0" * 32).status_code == 409
    assert cc.get(f"/v1/cases/{case_id}/clock-declarations").json() == {"declarations": []}
    r = cc.get(f"/v1/cases/{case_id}/clocks/declared?policy=latest_saved")
    assert r.status_code == 200 and r.json()["items"] == []
