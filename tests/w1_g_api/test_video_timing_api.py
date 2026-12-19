"""BT02 video-timing route: read-only, snapshot-bound, metadata only, withholds when it must.

Fixture: tests/fixtures/synthetic_only/video_timing (hand-derived oracle in expected.json).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings

from .conftest import FakeClock

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "video_timing"
EXP: dict[str, Any] = json.loads((FIX / "expected.json").read_text(encoding="utf-8"))


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock) -> TestClient:
    return make_client(
        settings=Settings(cases_dir=tmp_path / "store"),
        audit=AuditLog(clock, tmp_path / "audit.jsonl"),
    )


def _seed(c: TestClient) -> str:
    r = c.post("/v1/cases", json={"name": "BT02 (synthetic)"})
    assert r.status_code == 201
    cid: str = r.json()["case_id"]
    for x in EXP["exhibits"]:
        data: dict[str, str] = {"file_id": x["file_id"]}
        if x["declaration"] is not None:
            data |= {"reader": "mp4_timing", "declaration": json.dumps(x["declaration"])}
        r = c.post(
            f"/v1/cases/{cid}/exhibits",
            files={"file": (x["filename"], (FIX / x["filename"]).read_bytes(), "video/mp4")},
            data=data,
        )
        assert r.status_code == 201, r.text
        assert r.json()["artifact_kind"] == "video"
        assert r.json()["capabilities"]["reader"] == "mp4_timing"
    return cid


def _timing(c: TestClient, cid: str, file_id: str, body: dict[str, Any] | None = None) -> Any:
    return c.post(f"/v1/cases/{cid}/exhibits/{file_id}/video-timing", json=body or {})


def test_streams_and_status_match_the_oracle(cc: TestClient) -> None:
    cid = _seed(cc)
    for label, streams in EXP["streams"].items():
        r = _timing(cc, cid, label)
        assert r.status_code == 200
        assert r.headers["cache-control"] == "no-store"
        res = r.json()["result"]
        assert res["observation_class"] == "derived_measurement"
        assert res["payload"]["status"] == "experimental"
        got = res["payload"]["streams"]
        assert [(s["stream_index"], s["status"], s["reasons"]) for s in got] == [
            (w["stream_index"], w["status"], w["reasons"]) for w in streams
        ]
        video = [w for w in streams if w["handler"] == "vide"]
        if all(w["status"] == "available" for w in video) and label != "E8":
            assert res["status"] == "ready", label
        elif not any(w["status"] == "available" for w in video):
            assert res["status"] == "insufficient"
            assert "no_available_timing_map" in res["reasons"]


def test_transcode_correspondence_and_links(cc: TestClient) -> None:
    cid = _seed(cc)
    e1 = _timing(cc, cid, "E1").json()["result"]["payload"]
    assert e1["transcode_of"] is None
    assert e1["linked_transcodes"] == ["E2", "E3"]
    for label, want in EXP["correspondence"].items():
        p = _timing(cc, cid, label).json()["result"]["payload"]
        assert p["transcode_of"] == want["original"]
        got = p["correspondence"]
        assert got["link"] == "examiner_declared"
        assert (got["status"], got["reasons"]) == (want["status"], want["reasons"])
        if got["status"] == "withheld":
            assert got["matches"] == [] and got["n_exact"] is None
            continue
        assert [
            [
                m["transcode_display_index"],
                m["original_display_index"],
                m["kind"],
                m["same_coded_bytes"],
            ]
            for m in got["matches"]
        ] == want["matches"]


def test_withheld_correspondence_makes_the_result_partial(cc: TestClient) -> None:
    cid = _seed(cc)
    res = _timing(cc, cid, "E8").json()["result"]
    assert res["status"] == "partial"
    assert res["reasons"] == ["correspondence_original_timing_unavailable"]


def test_drilldown_locator_resolves_to_the_original_frame(cc: TestClient) -> None:
    cid = _seed(cc)
    d = EXP["drilldown"]
    corr = _timing(cc, cid, d["transcode"]).json()["result"]["payload"]["correspondence"]
    m = next(
        x for x in corr["matches"] if x["transcode_display_index"] == d["transcode_display_index"]
    )
    ref = {
        "case_id": cid,
        "file_id": corr["original_file_id"],
        "file_sha256": corr["original_file_sha256"],
        "parse_revision": corr["original_parse_revision"],
        "locator": {
            "kind": "video_frame",
            "stream_index": corr["original_stream_index"],
            "pts": m["original_pts"],
            "time_base_num": 1,
            "time_base_den": int(corr["original_time_base"].split("/")[1]),
        },
    }
    assert (ref["file_id"], ref["locator"]["stream_index"], ref["locator"]["pts"]) == (
        d["original"],
        d["stream_index"],
        d["pts"],
    )
    r = cc.post(f"/v1/cases/{cid}/artifacts/resolve", json={"ref": ref})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ok"
    # a PTS between frames, another time base or the audio stream does not resolve
    for change in ({"pts": d["pts"] + 1}, {"time_base_den": 1000}, {"stream_index": 0}):
        bad = {**ref, "locator": {**ref["locator"], **change}}
        assert cc.post(f"/v1/cases/{cid}/artifacts/resolve", json={"ref": bad}).status_code == 404


def test_frames_of_an_unavailable_or_ambiguous_map_do_not_resolve(cc: TestClient) -> None:
    cid = _seed(cc)
    manifest = {
        x["source"]["file_id"]: x["source"]
        for x in cc.get(f"/v1/cases/{cid}/manifest").json()["exhibits"]
    }
    for label in ("E4", "E6"):  # ambiguous maps still list a PTS, but it is not a locator
        p = _timing(cc, cid, label).json()["result"]["payload"]["streams"][0]
        assert p["gaps"] is None
        pts = p["frames"][0]["pts"]
        ref = {
            "case_id": cid,
            "file_id": label,
            "file_sha256": manifest[label]["file_sha256"],
            "parse_revision": manifest[label]["parse_revision"],
            "locator": {
                "kind": "video_frame",
                "stream_index": 0,
                "pts": pts,
                "time_base_num": 1,
                "time_base_den": 30000,
            },
        }
        assert cc.post(f"/v1/cases/{cid}/artifacts/resolve", json={"ref": ref}).status_code == 404


def test_errors_and_snapshot_binding(cc: TestClient) -> None:
    cid = _seed(cc)
    assert _timing(cc, cid, "E99").json()["code"] == "exhibit_not_found"
    r = cc.post(
        f"/v1/cases/{cid}/exhibits",
        files={"file": ("x.bin", b"\x00\x01not a video", "application/octet-stream")},
        data={"file_id": "E20"},
    )
    assert r.status_code == 201
    assert _timing(cc, cid, "E20").json()["code"] == "not_video_exhibit"
    assert _timing(cc, cid, "E1", {"snapshot_id": "0" * 32}).json()["code"] == "snapshot_changed"
    bad = cc.post(
        f"/v1/cases/{cid}/exhibits",
        files={"file": ("y.mp4", (FIX / "remux.mp4").read_bytes(), "video/mp4")},
        data={
            "file_id": "E21",
            "reader": "mp4_timing",
            "declaration": json.dumps({"transcode_of": "E1", "x": 1}),
        },
    )
    assert bad.status_code == 422


def test_link_to_a_non_video_or_missing_exhibit_is_withheld(cc: TestClient) -> None:
    cid = _seed(cc)
    cc.post(
        f"/v1/cases/{cid}/exhibits",
        files={"file": ("x.bin", b"\x00\x01not a video", "application/octet-stream")},
        data={"file_id": "E20"},
    )
    remux = (FIX / "remux.mp4").read_bytes()
    for fid, target, reason in (
        ("E21", "E20", "link_target_not_video"),
        ("E22", "E90", "link_target_missing"),
        ("E23", "E23", "link_to_self"),
    ):
        r = cc.post(
            f"/v1/cases/{cid}/exhibits",
            files={"file": ("t.mp4", remux, "video/mp4")},
            data={
                "file_id": fid,
                "reader": "mp4_timing",
                "declaration": json.dumps({"transcode_of": target}),
            },
        )
        assert r.status_code == 201
        got = _timing(cc, cid, fid).json()["result"]["payload"]["correspondence"]
        assert (got["status"], got["reasons"]) == ("withheld", [reason])


def test_no_file_name_in_logs(cc: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    cid = _seed(cc)
    bodies = [_timing(cc, cid, label).text for label in EXP["streams"]]
    for x in EXP["exhibits"]:
        assert x["filename"] not in caplog.text
        assert all(x["filename"] not in b for b in bodies)
    # the coded sample bytes (labelled synthetic payloads) never leave the reader
    assert "BT02 synthetic" not in caplog.text
    assert all("BT02 synthetic" not in b for b in bodies)
