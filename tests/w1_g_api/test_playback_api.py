"""FF03 media playback: the declared profile, audited open, cited instants, the documented proxy
mapping, and bounded range reads (no whole-file read when seeking far into a long clip).

Fixtures: tests/fixtures/synthetic_only/playback (hand-written oracle in expected.json, made by
scripts/make_playback_fixtures.py; the long clip is built into tmp_path by the same script) and
tests/fixtures/synthetic_only/audio_review (BT03 WAV recordings).
"""

from __future__ import annotations

import importlib.util
import json
import logging
import sys
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.settings import Settings
from ryuzaki_core.ingest.mp4_timing import read_timing
from ryuzaki_core.ingest.playback_profile import mp4_profile, seek_text
from ryuzaki_core.schemas.playback import PLAYBACK_RANGE_MAX

from .conftest import FakeClock

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "synthetic_only" / "playback"
AUDIO = ROOT / "tests" / "fixtures" / "synthetic_only" / "audio_review"
EXP: dict[str, Any] = json.loads((FIX / "expected.json").read_text(encoding="utf-8"))


def _fixture_script() -> Any:
    spec = importlib.util.spec_from_file_location(
        "make_playback_fixtures", ROOT / "scripts" / "make_playback_fixtures.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock) -> TestClient:
    return make_client(
        settings=Settings(cases_dir=tmp_path / "store", max_file_bytes=24 * 1024 * 1024),
        audit=AuditLog(clock, tmp_path / "audit.jsonl"),
    )


def _add(c: TestClient, cid: str, file_id: str, name: str, data: bytes, decl: Any = None) -> None:
    form: dict[str, str] = {"file_id": file_id}
    if decl is not None:
        form |= {"reader": "mp4_timing", "declaration": json.dumps(decl)}
    r = c.post(f"/v1/cases/{cid}/exhibits", files={"file": (name, data, "video/mp4")}, data=form)
    assert r.status_code == 201, r.text


@pytest.fixture
def cid(cc: TestClient) -> str:
    r = cc.post("/v1/cases", json={"name": "FF03 (synthetic)"})
    case_id: str = r.json()["case_id"]
    for x in EXP["exhibits"]:
        data = (FIX / x["filename"]).read_bytes()
        _add(cc, case_id, x["file_id"], x["filename"], data, x["declaration"])
    _add(cc, case_id, "E7", "tone.wav", (AUDIO / "tone-16bit-mono.wav").read_bytes())
    _add(cc, case_id, "E8", "adpcm.wav", (AUDIO / "adpcm.wav").read_bytes())
    return case_id


def _whole(cc: TestClient, cid: str, file_id: str) -> dict[str, Any]:
    r = cc.get(f"/v1/cases/{cid}/artifacts?file_id={file_id}")
    rows = r.json()["rows"]
    assert len(rows) == 1
    return rows[0]["ref"]  # type: ignore[no-any-return]


def _frame(whole: dict[str, Any], pts: int, den: int, stream: int = 0) -> dict[str, Any]:
    loc = {"kind": "video_frame", "stream_index": stream, "pts": pts}
    return {**whole, "locator": loc | {"time_base_num": 1, "time_base_den": den}}


def _open(cc: TestClient, cid: str, ref: dict[str, Any], proxy: bool = False) -> Any:
    return cc.post(f"/v1/cases/{cid}/artifacts/playback", json={"ref": ref, "proxy": proxy})


def _views(cc: TestClient, cid: str) -> list[dict[str, Any]]:
    ev = cc.get(f"/v1/cases/{cid}/history").json()["events"]
    return [e for e in ev if e["event"] == "content_viewed"]


def _profile(cc: TestClient, cid: str, fid: str) -> dict[str, Any]:
    r = cc.get(f"/v1/cases/{cid}/exhibits/{fid}/playback")
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


def test_profiles_match_the_oracle_and_are_metadata_only(cc: TestClient, cid: str) -> None:
    short = _profile(cc, cid, "E1")
    assert short["playable"] and short["container"] == "mp4" and short["reasons"] == []
    assert [(s["kind"], s["codec"], s["in_playback_set"]) for s in short["streams"]] == [
        ("video", "avc1", True),
        ("audio", EXP["short"]["audio_codec"], True),
    ]
    assert short["duration_seconds"] == "3"
    hevc = _profile(cc, cid, "E3")
    assert not hevc["playable"]
    assert hevc["reasons"] == [EXP["unsupported_codec"]["reason"]]
    assert hevc["proxies"] == [{"file_id": "E4", "playable": True, "reasons": []}]
    assert _profile(cc, cid, "E4")["transcode_of"] == "E3"
    trunc = _profile(cc, cid, "E5")
    assert not trunc["playable"] and trunc["reasons"] == [EXP["truncated"]["reason"]]
    cut = _profile(cc, cid, "E6")
    assert cut["kind"] == "other" and cut["reasons"] == ["not_read_as_media"]
    assert _profile(cc, cid, "E7")["playable"]
    assert _profile(cc, cid, "E8")["reasons"] == ["codec_not_in_playback_set"]
    assert _views(cc, cid) == []


def test_open_is_audited_and_names_the_cited_instant(cc: TestClient, cid: str) -> None:
    s = EXP["short"]
    r = _open(cc, cid, _frame(_whole(cc, cid, "E1"), s["cited_pts"], s["time_base_den"]))
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["source_role"] == "original" and out["source_file_id"] == "E1"
    assert out["cited"]["seconds"] == s["cited_seconds"]
    assert out["cited"]["end_seconds"] == "9/5"
    assert out["seek_seconds"] == "1.701000"
    assert out["media_type"] == "video/mp4" and out["range_max"] == PLAYBACK_RANGE_MAX
    views = _views(cc, cid)
    assert [(v["kind"], v["file_id"], v["source_role"]) for v in views] == [
        ("artifact_video", "E1", "original")
    ]
    assert r.headers["cache-control"] == "no-store"


def test_vfr_frame_seeks_to_its_own_presentation_time(cc: TestClient, cid: str) -> None:
    v = EXP["vfr"]
    r = _open(cc, cid, _frame(_whole(cc, cid, "E2"), v["cited_pts"], v["time_base_den"]))
    assert r.status_code == 200, r.text
    assert r.json()["cited"]["seconds"] == v["cited_seconds"]
    # A PTS between frames is not a frame: the resolver refuses it.
    r = _open(cc, cid, _frame(_whole(cc, cid, "E2"), v["cited_pts"] + 1, v["time_base_den"]))
    assert r.status_code == 404


def test_audio_range_seeks_to_its_first_sample(cc: TestClient, cid: str) -> None:
    whole = _whole(cc, cid, "E7")
    rng = {"kind": "audio_range", "stream_index": 0, "sample_start": 4000, "sample_end": 4400}
    r = _open(cc, cid, {**whole, "locator": rng | {"sample_rate": 8000}})
    assert r.status_code == 200, r.text
    out = r.json()
    assert (out["cited"]["seconds"], out["cited"]["end_seconds"]) == ("1/2", "11/20")
    assert out["seek_seconds"] == "0.501000" and out["media_type"] == "audio/wav"
    assert _views(cc, cid)[-1]["kind"] == "artifact_audio"


def test_unsupported_and_corrupt_files_are_refused_with_their_reason(
    cc: TestClient, cid: str
) -> None:
    for fid, reason in (("E3", "codec_not_in_playback_set"), ("E5", "sample_data_outside_file")):
        r = _open(cc, cid, _whole(cc, cid, fid))
        assert r.status_code == 422 and r.json()["code"] == "not_playable"
        assert reason in r.json()["message"]
    r = _open(cc, cid, _whole(cc, cid, "E6"))
    assert r.status_code == 422
    r = _open(cc, cid, _whole(cc, cid, "E8"))
    assert r.status_code == 422 and "codec_not_in_playback_set" in r.json()["message"]
    r = _open(cc, cid, _whole(cc, cid, "E1"), proxy=True)
    assert (r.status_code, r.json()["code"]) == (422, "no_playable_proxy")
    assert _views(cc, cid) == []


def test_declared_proxy_plays_with_its_documented_mapping(cc: TestClient, cid: str) -> None:
    p = EXP["proxy"]
    ref = _frame(_whole(cc, cid, p["original_file_id"]), p["original_pts"], 90000)
    r = _open(cc, cid, ref, proxy=True)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["source_role"] == "proxy" and out["source_file_id"] == p["file_id"]
    m = out["mapping"]
    assert (m["original_pts"], m["proxy_pts"], m["proxy_time_base"], m["match"]) == (
        p["original_pts"],
        p["proxy_pts"],
        f"1/{p['proxy_time_base_den']}",
        p["match"],
    )
    assert m["original_seconds"] == m["proxy_seconds"] == p["seconds"]
    assert "time_base_differs" in m["disagreements"]
    assert out["cited"]["pts"] == p["proxy_pts"]
    v = _views(cc, cid)[-1]
    assert (v["file_id"], v["cited_file_id"], v["source_role"]) == ("E4", "E3", "proxy")
    # The original is never replaced: its bytes and profile are unchanged.
    assert not _profile(cc, cid, "E3")["playable"]


def _get(cc: TestClient, path: str, rng: str | None) -> Any:
    return cc.get(path, headers={"Range": rng} if rng else {})


def test_ranges_are_bounded_and_answer_exactly(cc: TestClient, cid: str) -> None:
    out = _open(cc, cid, _whole(cc, cid, "E1")).json()
    path, n = out["stream_path"], out["n_bytes"]
    data = (FIX / "short-av.mp4").read_bytes()
    r = _get(cc, path, "bytes=100-199")
    assert r.status_code == 206 and r.content == data[100:200]
    assert r.headers["content-range"] == f"bytes 100-199/{n}"
    assert r.headers["accept-ranges"] == "bytes" and r.headers["cache-control"] == "no-store"
    assert _get(cc, path, "bytes=-10").content == data[-10:]
    assert _get(cc, path, None).headers["content-range"] == f"bytes 0-{n - 1}/{n}"
    assert _get(cc, path, f"bytes={n}-").status_code == 416
    assert _get(cc, path, "items=0-1").status_code == 416
    reads = cc.get(path + "/reads").json()
    assert reads["n_requests"] == 3 and reads["whole_file_reads"] == 1
    # Another case can't read the stream; a closed stream is gone.
    other = cc.post("/v1/cases", json={"name": "other"}).json()["case_id"]
    assert cc.get(path.replace(cid, other), headers={"Range": "bytes=0-1"}).status_code == 404
    assert cc.delete(path).status_code == 204
    assert _get(cc, path, "bytes=0-1").status_code == 404


def test_long_clip_seek_reads_only_bounded_ranges(
    cc: TestClient, cid: str, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    long = _fixture_script().build_long()
    _add(cc, cid, "E9", "long.mp4", long)
    lx = EXP["long"]
    out = _open(cc, cid, _frame(_whole(cc, cid, "E9"), lx["cited_pts"], lx["time_base_den"]))
    assert out.status_code == 200, out.text
    o = out.json()
    assert o["cited"]["seconds"] == lx["cited_seconds"]
    assert o["profile"]["duration_seconds"] == str(lx["seconds"])
    n = o["n_bytes"]
    assert n > 8 * PLAYBACK_RANGE_MAX
    # What a browser does: the header, then a seek far in (the moov is at the front here).
    for rng in ("bytes=0-", f"bytes={n * 9 // 10}-", f"bytes={n - 5000}-"):
        r = _get(cc, o["stream_path"], rng)
        assert r.status_code == 206 and len(r.content) <= PLAYBACK_RANGE_MAX
    reads = cc.get(o["stream_path"] + "/reads").json()
    assert reads["whole_file_reads"] == 0 and reads["largest_read"] <= PLAYBACK_RANGE_MAX
    assert reads["distinct_bytes"] < n // 4
    assert "long.mp4" not in caplog.text


def test_changed_source_closes_the_stream(cc: TestClient, cid: str, tmp_path: Path) -> None:
    out = _open(cc, cid, _whole(cc, cid, "E1")).json()
    kept = tmp_path / "store" / cid / "files" / "E1.bin"
    kept.chmod(0o600)
    kept.write_bytes(kept.read_bytes()[:-1] + b"\0")
    r = _get(cc, out["stream_path"], "bytes=0-9")
    assert (r.status_code, r.json()["code"]) == (409, "source_changed")


def test_profile_and_seek_helpers() -> None:
    timing = read_timing((FIX / "hevc-original.mp4").read_bytes())
    assert mp4_profile(timing, 10).reasons == (
        "codec_not_in_playback_set",
        "sample_data_outside_file",
    )
    assert seek_text(Fraction(17, 10), Fraction(9, 5)) == "1.701000"
    assert seek_text(Fraction(0), Fraction(1, 1000)) == "0.000500"
    assert seek_text(Fraction(1, 3), None) == "0.334333"
