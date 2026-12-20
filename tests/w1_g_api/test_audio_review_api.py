"""BT03 audio review routes: sample-accurate ranges, audited playback, examiner records, and no
automatic flags.

Fixture: tests/fixtures/synthetic_only/audio_review (generated tone and silence only).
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

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "audio_review"
EXP: dict[str, Any] = json.loads((FIX / "expected.json").read_text(encoding="utf-8"))
GAP = EXP["gap"]
CONDITIONS = {
    "device": "Synthetic handheld recorder model Q",
    "app": "Built-in voice memo app",
    "codec_chain": "PCM 16-bit at capture, copied unchanged",
    "acquisition_notes": "Copied over cable by the examiner; private text marker zz-cond",
}


@pytest.fixture
def audit_file(tmp_path: Path) -> Path:
    return tmp_path / "audit.jsonl"


@pytest.fixture
def cc(
    make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock, audit_file: Path
) -> TestClient:
    return make_client(
        settings=Settings(cases_dir=tmp_path / "store"), audit=AuditLog(clock, audit_file)
    )


@pytest.fixture
def cid(cc: TestClient) -> str:
    r = cc.post("/v1/cases", json={"name": "BT03 (synthetic)"})
    assert r.status_code == 201
    case_id: str = r.json()["case_id"]
    for x in EXP["exhibits"]:
        r = cc.post(
            f"/v1/cases/{case_id}/exhibits",
            files={"file": (x["filename"], (FIX / x["filename"]).read_bytes(), "audio/wav")},
            data={"file_id": x["file_id"]},
        )
        assert r.status_code == 201, r.text
        assert r.json()["artifact_kind"] == "audio"
        assert r.json()["capabilities"]["reader"] == "audio_wav"
    return case_id


def _row(cc: TestClient, cid: str, file_id: str) -> dict[str, Any]:
    r = cc.get(f"/v1/cases/{cid}/artifacts?file_id={file_id}")
    assert r.status_code == 200, r.text
    rows = r.json()["rows"]
    assert len(rows) == 1 and rows[0]["kind"] == "audio"
    return rows[0]  # type: ignore[no-any-return]


def _range(
    whole: dict[str, Any], start: int, end: int, rate: int = 8000, stream: int = 0
) -> dict[str, Any]:
    return {
        **whole,
        "locator": {
            "kind": "audio_range",
            "stream_index": stream,
            "sample_start": start,
            "sample_end": end,
            "sample_rate": rate,
        },
    }


def _events(cc: TestClient, cid: str) -> list[dict[str, Any]]:
    return cc.get(f"/v1/cases/{cid}/history").json()["events"]  # type: ignore[no-any-return]


def _views(cc: TestClient, cid: str, kind: str) -> list[dict[str, Any]]:
    return [e for e in _events(cc, cid) if e["event"] == "content_viewed" and e.get("kind") == kind]


def test_overview_matches_the_oracle_and_is_audited(
    cc: TestClient, cid: str, audit_file: Path
) -> None:
    for case in EXP["overviews"]:
        f = case["file_id"]
        r = cc.post(
            f"/v1/cases/{cid}/exhibits/{f}/audio-overview",
            json={k: case[k] for k in ("sample_start", "sample_end", "buckets")},
        )
        assert r.status_code == 200, r.text
        assert r.headers["cache-control"] == "no-store"
        res = r.json()["result"]
        assert (res["status"], res["observation_class"]) == ("ready", "derived_measurement")
        assert res["payload"]["status"] == "descriptive"
        fmt = res["payload"]["format"]
        for k, v in EXP["formats"][f].items():
            if k != "chunks":
                assert fmt[k] == v, (f, k)
        ov = res["payload"]["overview"]
        assert (ov["min"], ov["max"], ov["rms"]) == (case["min"], case["max"], case["rms"])
    views = _views(cc, cid, "artifact_audio_overview")
    assert len(views) == len(EXP["overviews"])
    assert views[-1]["file_id"] == "E4"
    trail = [json.loads(x) for x in audit_file.read_text(encoding="utf-8").splitlines()]
    ranges = [
        (e["file_id"], e["sample_start"], e["sample_end"], e["buckets"])
        for e in trail
        if e.get("kind") == "artifact_audio_overview"
    ]
    assert ranges[1] == ("E1", 3990, 4010, 20)


def test_undecoded_codec_is_insufficient_and_not_audited(cc: TestClient, cid: str) -> None:
    r = cc.post(f"/v1/cases/{cid}/exhibits/E5/audio-overview", json={})
    assert r.status_code == 200
    res = r.json()["result"]
    assert res["status"] == "insufficient" and res["reasons"] == ["codec_not_decoded"]
    assert res["payload"]["overview"] is None
    assert res["payload"]["format"]["codec"] == "adpcm_ima_wav"
    assert not _views(cc, cid, "artifact_audio_overview")


def test_format_facts_alone_are_not_a_content_view(cc: TestClient, cid: str) -> None:
    r = cc.post(f"/v1/cases/{cid}/exhibits/E1/audio-overview", json={"include_overview": False})
    res = r.json()["result"]
    assert (res["status"], res["reasons"]) == ("partial", ["overview_not_requested"])
    assert res["payload"]["overview"] is None and res["payload"]["format"]["n_frames"] == 8000
    assert not _views(cc, cid, "artifact_audio_overview")


def test_overview_errors(cc: TestClient, cid: str) -> None:
    bad = cc.post(
        f"/v1/cases/{cid}/exhibits/E1/audio-overview", json={"sample_start": 10, "sample_end": 8001}
    )
    assert bad.status_code == 422 and bad.json()["code"] == "invalid_range"
    missing = cc.post(f"/v1/cases/{cid}/exhibits/E99/audio-overview", json={})
    assert missing.status_code == 404
    stale = cc.post(f"/v1/cases/{cid}/exhibits/E1/audio-overview", json={"snapshot_id": "0" * 32})
    assert stale.status_code == 409


def test_ranges_are_sample_accurate(cc: TestClient, cid: str) -> None:
    whole = _row(cc, cid, "E1")["ref"]
    ok = cc.post(
        f"/v1/cases/{cid}/artifacts/resolve",
        json={"ref": _range(whole, GAP["sample_start"], GAP["sample_end"])},
    )
    assert ok.status_code == 200, ok.text
    last = cc.post(f"/v1/cases/{cid}/artifacts/resolve", json={"ref": _range(whole, 7999, 8000)})
    assert last.status_code == 200
    for ref in (
        _range(whole, 7999, 8001),  # one frame past the end
        _range(whole, 0, 10, rate=16000),  # another sample rate
        _range(whole, 0, 10, stream=1),  # no such stream
    ):
        r = cc.post(f"/v1/cases/{cid}/artifacts/resolve", json={"ref": ref})
        assert r.status_code == 404 and r.json()["code"] == "ref_not_found", ref["locator"]
    e5 = _row(cc, cid, "E5")["ref"]
    r = cc.post(f"/v1/cases/{cid}/artifacts/resolve", json={"ref": _range(e5, 0, 1)})
    assert r.status_code == 404


def test_playback_is_the_audited_original(
    cc: TestClient, cid: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = _row(cc, cid, "E1")
    r = cc.post(f"/v1/cases/{cid}/artifacts/content", json={"ref": row["ref"]})
    assert r.status_code == 200
    assert r.content == (FIX / "tone-16bit-mono.wav").read_bytes()  # never re-encoded
    assert r.headers["content-type"] == "audio/wav"
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["content-security-policy"] == "sandbox"
    views = _views(cc, cid, "artifact_audio")
    assert len(views) == 1 and views[0]["artifact_id"] == row["artifact_id"]
    rng = cc.post(f"/v1/cases/{cid}/artifacts/content", json={"ref": _range(row["ref"], 0, 10)})
    assert rng.status_code == 422
    from ryuzaki_api.cases import CaseStore

    def fail(*_a: Any, **_k: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(CaseStore, "record", fail)
    r = cc.post(f"/v1/cases/{cid}/artifacts/content", json={"ref": row["ref"]})
    assert r.status_code == 500 and b"RIFF" not in r.content


def test_no_automatic_flags(cc: TestClient, cid: str) -> None:
    for x in EXP["exhibits"]:
        f = x["file_id"]
        rec = cc.get(f"/v1/cases/{cid}/exhibits/{f}/audio-records")
        assert rec.status_code == 200
        body = rec.json()
        assert body["marks"] == [] and body["review_ranges"] == [] and body["conditions"] is None
        res = cc.post(f"/v1/cases/{cid}/exhibits/{f}/audio-overview", json={"buckets": 50})
        payload = res.json()["result"]["payload"]
        # Format facts and the sample reduction only: no score, candidate or alarm field.
        assert set(payload) == {
            "version",
            "status",
            "notice",
            "reader",
            "reader_version",
            "file_sha256",
            "n_bytes",
            "format",
            "overview",
        }
        assert payload["status"] == "descriptive"
        text = res.text.lower()
        for word in ("candidate", "score", "splice", "alarm"):
            assert word not in text, (f, word)
    assert not [e for e in _events(cc, cid) if e["event"].startswith("audio_mark")]


def test_examiner_marks(cc: TestClient, cid: str, audit_file: Path) -> None:
    whole = _row(cc, cid, "E1")["ref"]
    gap = _range(whole, GAP["sample_start"], GAP["sample_end"])
    url = f"/v1/cases/{cid}/exhibits/E1/audio-marks"
    r = cc.post(url, json={"ref": gap, "reason": "pause"})
    assert r.status_code == 201, r.text
    mark = r.json()
    assert mark["mark"]["observation_class"] == "examiner_assertion"
    assert mark["mark"]["ref"]["locator"]["sample_start"] == 4000
    assert cc.post(url, json={"ref": gap, "reason": "tampering"}).status_code == 400
    assert cc.post(url, json={"ref": whole, "reason": "other"}).status_code == 422
    e2 = _row(cc, cid, "E2")["ref"]
    assert (
        cc.post(url, json={"ref": _range(e2, 0, 10, rate=48000), "reason": "other"}).status_code
        == 422
    )
    assert (
        cc.post(url, json={"ref": _range(whole, 0, 9000), "reason": "dropout"}).status_code == 404
    )
    rec = cc.get(f"/v1/cases/{cid}/exhibits/E1/audio-records").json()
    assert [(m["mark"]["reason"], m["stale"]) for m in rec["marks"]] == [("pause", False)]
    saved = [e for e in _events(cc, cid) if e["event"] == "audio_mark_saved"]
    assert (
        saved
        and saved[0]["reason_code"] == "pause"
        and saved[0]["artifact_id"] == mark["artifact_id"]
    )
    d = cc.delete(f"{url}/{mark['mark']['mark_id']}")
    assert d.status_code == 204
    assert cc.delete(f"{url}/{mark['mark']['mark_id']}").status_code == 404
    assert cc.get(f"/v1/cases/{cid}/exhibits/E1/audio-records").json()["marks"] == []


def test_review_state_bookmark_and_note_attach_to_a_range(cc: TestClient, cid: str) -> None:
    whole = _row(cc, cid, "E1")["ref"]
    gap = _range(whole, GAP["sample_start"], GAP["sample_end"])
    aid = cc.post(f"/v1/cases/{cid}/artifacts/resolve", json={"ref": gap}).json()["artifact_id"]
    for action, rev in (("bookmark", 0), ("needs_follow_up", 1)):
        r = cc.post(
            f"/v1/cases/{cid}/review/bulk",
            json={"action": action, "items": [{"ref": gap, "expected_rev": rev}]},
        )
        assert r.status_code == 200, r.text
        assert r.json()["results"][0]["status"] == "applied"
    n = cc.post(
        f"/v1/cases/{cid}/review/notes", json={"anchor": {"ref": gap}, "body": "Hear a click here"}
    )
    assert n.status_code == 201, n.text
    item = cc.get(f"/v1/cases/{cid}/review/items/{aid}").json()
    assert item["item"]["state"] == "needs_follow_up" and item["item"]["bookmarked"]
    assert len(item["notes"]) == 1
    # A range past the end is not a review item.
    bad = cc.post(
        f"/v1/cases/{cid}/review/bulk",
        json={"action": "bookmark", "items": [{"ref": _range(whole, 0, 9000), "expected_rev": 0}]},
    )
    assert bad.status_code == 404
    rec = cc.get(f"/v1/cases/{cid}/exhibits/E1/audio-records").json()
    assert len(rec["review_ranges"]) == 1
    got = rec["review_ranges"][0]
    assert got["ref"]["locator"]["sample_end"] == 4400 and got["item"]["n_notes"] == 1


def test_recording_conditions(
    cc: TestClient, cid: str, audit_file: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    url = f"/v1/cases/{cid}/exhibits/E1/audio-conditions"
    r = cc.put(url, json={"conditions": CONDITIONS})
    assert r.status_code == 200, r.text
    assert (r.json()["revision"], r.json()["basis"]) == (1, "examiner_declared")
    stale = cc.put(url, json={"conditions": CONDITIONS})
    assert stale.status_code == 409 and stale.json()["code"] == "audio_conditions_conflict"
    r2 = cc.put(url, json={"conditions": {**CONDITIONS, "device": "Q2"}, "base_revision": 1})
    assert r2.status_code == 200 and r2.json()["revision"] == 2
    rec = cc.get(f"/v1/cases/{cid}/exhibits/E1/audio-records").json()
    assert rec["conditions"]["device"] == "Q2" and not rec["conditions_stale"]
    trail = audit_file.read_text(encoding="utf-8")
    assert "zz-cond" not in trail and "zz-cond" not in caplog.text
    assert '"audio_conditions_saved"' in trail
    other = cc.put(
        f"/v1/cases/{cid}/exhibits/E99/audio-conditions", json={"conditions": CONDITIONS}
    )
    assert other.status_code == 404
