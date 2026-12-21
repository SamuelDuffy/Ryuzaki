"""Wave 7 gap 4 video-structure route: read-only, snapshot-bound, metadata only, no verdict.

Fixture: tests/fixtures/synthetic_only/video_structure (hand-derived oracle in expected.json).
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

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "video_structure"
ORACLE: dict[str, Any] = json.loads((FIX / "expected.json").read_text(encoding="utf-8"))
EXP = ORACLE["expected"]


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock) -> TestClient:
    return make_client(
        settings=Settings(cases_dir=tmp_path / "store"),
        audit=AuditLog(clock, tmp_path / "audit.jsonl"),
    )


def _seed(c: TestClient) -> str:
    r = c.post("/v1/cases", json={"name": "Video structure (synthetic)"})
    assert r.status_code == 201
    cid: str = r.json()["case_id"]
    for x in ORACLE["exhibits"]:
        data: dict[str, str] = {"file_id": x["file_id"]}
        if x["declaration"] is not None:
            data |= {"reader": "mp4_timing", "declaration": json.dumps(x["declaration"])}
        r = c.post(
            f"/v1/cases/{cid}/exhibits",
            files={"file": (x["filename"], (FIX / x["filename"]).read_bytes(), "video/mp4")},
            data=data,
        )
        assert r.status_code == 201, r.text
        assert r.json()["capabilities"]["reader"] == "mp4_timing"
    return cid


def _run(c: TestClient, cid: str, fid: str, body: dict[str, Any] | None = None) -> Any:
    return c.post(f"/v1/cases/{cid}/exhibits/{fid}/video-structure", json=body or {})


def _ref(c: TestClient, cid: str, fid: str) -> dict[str, Any]:
    rows = c.get(f"/v1/cases/{cid}/artifacts", params={"file_id": fid}).json()["rows"]
    ref: dict[str, Any] = rows[0]["ref"]
    return ref


def test_results_match_the_oracle(cc: TestClient) -> None:
    cid = _seed(cc)
    for label, want in EXP.items():
        r = _run(cc, cid, label)
        assert r.status_code == 200, label
        assert r.headers["cache-control"] == "no-store"
        res = r.json()["result"]
        assert res["feature"] == "video_structure"
        assert res["observation_class"] == "derived_measurement"
        p = res["payload"]
        assert p["status"] == "experimental" and "authentic" in p["notice"]
        assert [[s["stream_index"], s["status"], s["reason"]] for s in p["streams"]] == want[
            "streams"
        ]
        assert [t["status"] for t in p["tracks"]] == [t["status"] for t in want["tracks"]]
        assert [c["kind"] for c in p["candidates"]] == [c["kind"] for c in want["candidates"]]
        orig = p["original"]
        assert orig["hash_verified"] is True and orig["read_only"] is True
        assert orig["n_bytes"] == len(
            (FIX / ORACLE["exhibits"][int(label[1:]) - 1]["filename"]).read_bytes()
        )
        text = json.dumps(r.json())
        for word in ("tamper", "edited", "verdict", "forged", "manipulat"):
            assert word not in text.replace(p["notice"], "")
    assert _run(cc, cid, "E1").json()["result"]["status"] == "ready"
    e6 = _run(cc, cid, "E6").json()["result"]
    assert e6["status"] == "insufficient"
    assert e6["reasons"] == [
        "no_readable_video_track",
        "candidates_track_failed",
        "track_sample_outside_file",
    ]


def test_candidate_locators_resolve_and_neighbours_do_not(cc: TestClient) -> None:
    cid = _seed(cc)
    for label in ("E3", "E4", "E5"):
        ref = _ref(cc, cid, label)
        for cand in _run(cc, cid, label).json()["result"]["payload"]["candidates"]:
            for side in ("before", "after"):
                f = cand[side]
                if f is None:
                    continue
                loc = {
                    "kind": "video_frame",
                    "stream_index": cand["stream_index"],
                    "pts": f["pts"],
                    "time_base_num": 1,
                    "time_base_den": cand["time_base_den"],
                }
                body = {"ref": {**ref, "locator": loc}}
                assert cc.post(f"/v1/cases/{cid}/artifacts/resolve", json=body).status_code == 200
                off = {**loc, "pts": f["pts"] + 1}
                bad = {"ref": {**ref, "locator": off}}
                assert cc.post(f"/v1/cases/{cid}/artifacts/resolve", json=bad).status_code == 404


def test_original_bytes_are_returned_unchanged_and_audited(cc: TestClient) -> None:
    cid = _seed(cc)
    _run(cc, cid, "E1")
    ref = _ref(cc, cid, "E1")
    assert ref["locator"]["kind"] == "whole"
    r = cc.post(f"/v1/cases/{cid}/artifacts/content", json={"ref": ref})
    assert r.status_code == 200
    assert r.headers["content-type"] == "video/mp4"
    assert r.content == (FIX / "avc-original.mp4").read_bytes()
    hist = cc.get(f"/v1/cases/{cid}/history").json()
    events = hist["events"] if isinstance(hist, dict) else hist
    assert any(e.get("kind") == "artifact_video" for e in events)
    frame = {
        **ref,
        "locator": {
            "kind": "video_frame",
            "stream_index": 1,
            "pts": 0,
            "time_base_num": 1,
            "time_base_den": 30000,
        },
    }
    assert cc.post(f"/v1/cases/{cid}/artifacts/content", json={"ref": frame}).status_code == 422


def test_errors_and_snapshot(cc: TestClient) -> None:
    cid = _seed(cc)
    assert _run(cc, cid, "E99").status_code == 404
    assert _run(cc, cid, "E1", {"snapshot_id": "0" * 32}).status_code == 409
    snap = _run(cc, cid, "E1").json()["snapshot"]["snapshot_id"]
    assert _run(cc, cid, "E1", {"snapshot_id": snap}).status_code == 200
