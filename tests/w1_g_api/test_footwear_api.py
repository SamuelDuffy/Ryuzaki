"""BT06 footwear review API on the synthetic tread fixtures (synthetic_only/footwear).

Declarations (roles, lineage, format copies through ER09), quality states, a comparison's
alignment against the fixture's known transform, the gallery note, and the absence of any
retrieval, ranking or candidate route or field. Labels and notes carry sentinels that must not
reach the audit trail or the logs.
"""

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

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "footwear"
EXP: dict[str, Any] = json.loads((FIX / "expected.json").read_text())
SHOE = "SENTINEL-SHOE-4d1"
NOTE = "SENTINEL-NOTE-b72 heel edge"
MISSING = "SENTINEL-DESIGN-9e0"


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock) -> TestClient:
    return make_client(
        settings=Settings(cases_dir=tmp_path / "store"), audit=AuditLog(clock, tmp_path / "a.jsonl")
    )


def _case(c: TestClient) -> tuple[str, dict[str, dict[str, Any]]]:
    case_id: str = c.post("/v1/cases", json={"name": "Footwear (synthetic)"}).json()["case_id"]
    for name, meta in EXP["files"].items():
        r = c.post(
            f"/v1/cases/{case_id}/exhibits",
            files={"file": (name, (FIX / name).read_bytes(), "image/png")},
            data={"file_id": meta["file_id"]},
        )
        assert r.status_code == 201, r.text
    rows = c.get(f"/v1/cases/{case_id}/artifacts", params={"kind": "image"}).json()["rows"]
    return case_id, {r["ref"]["file_id"]: r["ref"] for r in rows}


def _questioned(ref: dict[str, Any], **over: Any) -> dict[str, Any]:
    fid = ref["file_id"]
    d = {
        "image": ref,
        "role": "questioned",
        "scene_item": "Lift 1",
        "impression_method": "scene_impression",
        "capture": "photograph_perpendicular",
        "scale_present": fid in EXP["scales"],
        "scale_mark": EXP["scales"].get(fid),
        "coverage_percent": 50,
        "impression_region": EXP["impression_region"].get(fid),
    }
    d.update(over)
    return d


def _reference(ref: dict[str, Any], **over: Any) -> dict[str, Any]:
    g = EXP["gallery"].get(ref["file_id"], {})
    d = {
        "image": ref,
        "role": "reference",
        "physical_shoe": g.get("physical_shoe"),
        "design": g.get("design"),
        "size": g.get("size"),
        "side": "left",
        "impression_method": "test_impression",
        "capture": "flatbed_scan",
        "scale_present": True,
        "scale_mark": EXP["scales"].get(ref["file_id"]),
        "coverage_percent": 100,
    }
    d.update(over)
    return d


def _put(c: TestClient, case_id: str, body: dict[str, Any]) -> Any:
    return c.put(f"/v1/cases/{case_id}/footwear/images/{body['image']['file_id']}", json=body)


def _whole(ref: dict[str, Any]) -> dict[str, Any]:
    return {**ref, "locator": {"kind": "whole"}}


def _setup(c: TestClient) -> tuple[str, dict[str, dict[str, Any]]]:
    case_id, refs = _case(c)
    r = c.post(
        f"/v1/cases/{case_id}/dependencies/declarations",
        json={
            "derived": _whole(refs["E3"]),
            "source": _whole(refs["E2"]),
            "derived_kind": "copy",
            "basis": "acquisition_record",
        },
    )
    assert r.status_code == 201, r.text
    for body in (
        _questioned(refs["E1"]),
        _reference(refs["E2"], physical_shoe=SHOE),
        _reference(refs["E4"]),
        _questioned(refs["E5"], coverage_percent=60),
    ):
        r = _put(c, case_id, body)
        assert r.status_code == 200, r.text
    return case_id, refs


def _comparison(refs: dict[str, dict[str, Any]], **over: Any) -> dict[str, Any]:
    d = {
        "questioned": refs["E1"],
        "reference": refs["E2"],
        "model": "similarity",
        "pairs": EXP["pairs"],
        "regions": [
            {
                "region_id": "r1",
                "questioned": {"x0": 60, "y0": 80, "x1": 100, "y1": 120},
                "reference": {"x0": 80, "y0": 60, "x1": 130, "y1": 110},
                "note": NOTE,
            }
        ],
    }
    d.update(over)
    return {"comparison": d}


def test_declarations_quality_copies_and_gallery(
    cc: TestClient, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        case_id, refs = _setup(cc)
        # The format copy is not declared again: the original is.
        r = _put(cc, case_id, _reference(refs["E3"], **EXP["gallery"]["E2"]))
        assert (r.status_code, r.json()["code"]) == (422, "format_copy")
        r = cc.get(f"/v1/cases/{case_id}/footwear")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    res = r.json()["result"]
    assert res["feature"] == "footwear_review"
    assert res["observation_class"] == "derived_measurement"
    assert res["status"] == "partial" and res["reasons"] == ["gallery_note_not_declared"]
    p = res["payload"]
    assert p["status"] == "experimental"
    images = {x["declaration"]["image"]["file_id"]: x for x in p["images"]}
    assert set(images) == {"E1", "E2", "E4", "E5"}
    q1, q5 = images["E1"]["quality"], images["E5"]["quality"]
    assert q1["state"] == "within_screening_limits" and q1["px_per_mm"] == pytest.approx(1.04, 0.01)
    assert q5["state"] == "low_quality" and {"low_contrast", "blurred"} <= set(q5["flags"])
    assert q1["method"]["revision"] == "bt06-footwear-1"
    assert images["E2"]["copies"] == ["E3"]
    assert p["copies"] == [
        {
            "file_id": "E3",
            "source_file_id": "E2",
            "basis": "examiner_declared",
            "declaration_id": p["copies"][0]["declaration_id"],
        }
    ]
    g = p["gallery"]
    assert [x["file_id"] for x in g["references"]] == ["E2", "E4"]
    assert g["n_physical_shoes"] == 2 and g["designs"] == ["A", "B"] and g["sizes"] == ["10", "9"]
    assert g["declared"] is None
    cov = {x["name"]: x["count"] for x in res["coverage"]}
    assert cov["questioned_images"] == 2 and cov["reference_images"] == 2
    assert cov["format_copies"] == 1
    # The gallery note completes the record.
    r = cc.put(
        f"/v1/cases/{case_id}/footwear/gallery",
        json={"missing_designs": [MISSING], "missing_sizes": ["11"], "note": NOTE},
    )
    assert r.status_code == 200, r.text
    res = cc.get(f"/v1/cases/{case_id}/footwear").json()["result"]
    assert res["status"] == "ready"
    assert res["payload"]["gallery"]["declared"]["missing_designs"] == [MISSING]
    trail = (tmp_path / "a.jsonl").read_text()
    events = [json.loads(x)["event"] for x in trail.splitlines()]
    assert events.count("footwear_image_declared") == 4
    assert "footwear_gallery_declared" in events
    for secret in (SHOE, NOTE, MISSING):
        assert secret not in trail and secret not in caplog.text


def test_comparison_alignment_against_the_known_transform(cc: TestClient, tmp_path: Path) -> None:
    case_id, refs = _setup(cc)
    r = cc.put(f"/v1/cases/{case_id}/footwear/comparisons", json=_comparison(refs))
    assert r.status_code == 200, r.text
    st = r.json()["comparison"]
    a = st["alignment"]
    t = EXP["transform"]["matrix"]
    assert a["status"] == "aligned" and a["n_pairs"] == len(EXP["pairs"])
    assert all(abs(x - y) < 0.01 for x, y in zip(a["matrix"][:4], t[:4], strict=True))
    assert all(abs(x - y) < 1.5 for x, y in zip(a["matrix"][4:], t[4:], strict=True))
    assert a["rms_px"] < 1.0
    assert a["expected_scale"] == pytest.approx(0.8, abs=0.01)  # from the two scale marks
    # Saving again with the same images replaces the record (one comparison per pair).
    again = cc.put(
        f"/v1/cases/{case_id}/footwear/comparisons",
        json=_comparison(refs, pairs=EXP["pairs"][:1]),
    ).json()["comparison"]
    assert again["comparison_id"] == st["comparison_id"]
    assert again["alignment"]["reasons"] == ["too_few_pairs"]
    comps = cc.get(f"/v1/cases/{case_id}/footwear").json()["result"]["payload"]["comparisons"]
    assert len(comps) == 1 and comps[0]["comparison"]["regions"][0]["note"] == NOTE
    assert NOTE not in (tmp_path / "a.jsonl").read_text()
    r = cc.delete(f"/v1/cases/{case_id}/footwear/comparisons/{st['comparison_id']}")
    assert r.status_code == 204
    r = cc.delete(f"/v1/cases/{case_id}/footwear/comparisons/{st['comparison_id']}")
    assert r.status_code == 404


def test_refusals(cc: TestClient) -> None:
    case_id, refs = _setup(cc)

    def put(body: dict[str, Any]) -> Any:
        return cc.put(f"/v1/cases/{case_id}/footwear/comparisons", json=body)

    # The reference must be declared a reference, the questioned image questioned.
    r = put(_comparison(refs, reference=refs["E5"]))
    assert (r.status_code, r.json()["code"]) == (422, "not_reference")
    r = put(_comparison(refs, questioned=refs["E4"], reference=refs["E2"]))
    assert (r.status_code, r.json()["code"]) == (422, "not_questioned")
    far = [{"pair_id": "p1", "questioned": {"x": 9999, "y": 1}, "reference": {"x": 1, "y": 1}}]
    r = put(_comparison(refs, pairs=far))
    assert (r.status_code, r.json()["code"]) == (422, "point_out_of_bounds")
    big = _questioned(refs["E1"], impression_region={"x0": 0, "y0": 0, "x1": 999, "y1": 10})
    assert _put(cc, case_id, big).json()["code"] == "point_out_of_bounds"
    r = cc.put(f"/v1/cases/{case_id}/footwear/images/E2", json=_questioned(refs["E1"]))
    assert (r.status_code, r.json()["code"]) == (422, "file_mismatch")
    stale = {**refs["E1"], "file_sha256": "0" * 64}
    r = _put(cc, case_id, _questioned(stale))
    assert (r.status_code, r.json()["code"]) == (409, "revision_incompatible")
    # Withdraw, then the declaration is gone.
    assert cc.delete(f"/v1/cases/{case_id}/footwear/images/E5").status_code == 204
    assert cc.delete(f"/v1/cases/{case_id}/footwear/images/E5").status_code == 404


def test_stale_after_the_exhibit_leaves(cc: TestClient) -> None:
    case_id, refs = _setup(cc)
    cc.put(f"/v1/cases/{case_id}/footwear/comparisons", json=_comparison(refs))
    assert cc.delete(f"/v1/cases/{case_id}/files/E1").status_code == 204
    res = cc.get(f"/v1/cases/{case_id}/footwear").json()["result"]
    e1 = next(x for x in res["payload"]["images"] if x["declaration"]["image"]["file_id"] == "E1")
    assert e1["state"] == "stale" and e1["quality"] is None
    (comp,) = res["payload"]["comparisons"]
    assert comp["state"] == "stale" and comp["alignment"] is None
    assert "stale_declarations" in res["reasons"]


BANNED = ("rank", "retriev", "candidate", "search", "match", "score", "lead", "suggest")


def test_no_retrieval_ranking_or_candidate_routes_or_fields(cc: TestClient) -> None:
    paths = [p for p in cc.app.openapi()["paths"] if "/footwear" in p]  # type: ignore[attr-defined]
    assert sorted(paths) == [
        "/v1/cases/{case_id}/footwear",
        "/v1/cases/{case_id}/footwear/comparisons",
        "/v1/cases/{case_id}/footwear/comparisons/{comparison_id}",
        "/v1/cases/{case_id}/footwear/gallery",
        "/v1/cases/{case_id}/footwear/images/{file_id}",
    ]
    assert not [p for p in paths if any(b in p for b in BANNED)]
    case_id, refs = _setup(cc)
    cc.put(f"/v1/cases/{case_id}/footwear/comparisons", json=_comparison(refs))
    payload = cc.get(f"/v1/cases/{case_id}/footwear").json()["result"]["payload"]

    def keys(x: Any) -> set[str]:
        if isinstance(x, dict):
            return set(x) | {k for v in x.values() for k in keys(v)}
        if isinstance(x, list):
            return {k for v in x for k in keys(v)}
        return set()

    assert not [k for k in keys(payload) if any(b in k for b in BANNED)]
