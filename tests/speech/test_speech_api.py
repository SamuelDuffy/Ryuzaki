"""LE10 speech-to-text and translation: derivatives tied to native samples, coverage gaps,
indexed search that resolves to the original clip, redaction and revocation.

Runs the deterministic fakes only (`model_runtime/fake_speech.py`): the fake whisper CLI reads
the transcript scripted inside each synthetic fixture, and the fake translation runtime answers
from a fixture glossary. No model, weights or network. Fixtures:
tests/fixtures/synthetic_only/speech (scripts/make_speech_fixtures.py).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.app import create_app
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.model_runtime.asr import parse_whisper_json
from ryuzaki_api.model_runtime.client import MalformedResponse
from ryuzaki_api.model_runtime.fake_speech import FakeSpeech
from ryuzaki_api.settings import Settings

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "speech"
GLOSSARY: dict[str, str] = json.loads((FIX / "translations.json").read_text(encoding="utf-8"))
EXHIBITS = {
    "E1": "dispatch-es.wav",
    "E2": "harbour-en.wav",
    "E3": "stereo-44k.wav",
    "E4": "alaw.wav",
}
PLANTED = ["muelle", "north pier", "barco", "clave", "parcel", "nobody must know"]


def _clock() -> datetime:
    return datetime(2026, 12, 20, tzinfo=UTC)


@pytest.fixture
def fake(tmp_path: Path) -> Iterator[FakeSpeech]:
    f = FakeSpeech.install(tmp_path / "fake", GLOSSARY)
    yield f
    f.stop()


@pytest.fixture
def audit_file(tmp_path: Path) -> Path:
    return tmp_path / "audit.jsonl"


def _client(tmp_path: Path, audit_file: Path, **kw: Any) -> TestClient:
    settings = Settings(cases_dir=tmp_path / "cases", **kw)
    app = create_app(settings=settings, clock=_clock, audit=AuditLog(_clock, audit_file))
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def cc(tmp_path: Path, audit_file: Path, fake: FakeSpeech) -> TestClient:
    return _client(tmp_path, audit_file, **fake.settings())


def _case(cc: TestClient) -> str:
    r = cc.post("/v1/cases", json={"name": "LE10 (synthetic)"})
    assert r.status_code == 201, r.text
    cid: str = r.json()["case_id"]
    for fid, name in EXHIBITS.items():
        r = cc.post(
            f"/v1/cases/{cid}/exhibits",
            files={"file": (name, (FIX / name).read_bytes(), "audio/wav")},
            data={"file_id": fid},
        )
        assert r.status_code == 201, r.text
        assert r.json()["capabilities"]["reader"] == "audio_wav"
    return cid


@pytest.fixture
def cid(cc: TestClient) -> str:
    return _case(cc)


def _search(cc: TestClient, cid: str, q: str) -> dict[str, Any]:
    r = cc.post(f"/v1/cases/{cid}/search", json={"query": q})
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


def _ok(r: Any, status: int = 200) -> dict[str, Any]:
    assert r.status_code == status, r.text
    return r.json()  # type: ignore[no-any-return]


def _transcribe(cc: TestClient, cid: str, fid: str, lang: str) -> Any:
    return cc.post(f"/v1/cases/{cid}/exhibits/{fid}/transcribe", json={"language": lang})


def _approve(cc: TestClient, cid: str, did: str) -> dict[str, Any]:
    return _ok(cc.post(f"/v1/cases/{cid}/artifacts/derivatives/{did}/approve"))


def _approved_pair(cc: TestClient, cid: str) -> tuple[str, str]:
    t = _ok(_transcribe(cc, cid, "E1", "es"), 201)["derivative_id"]
    _approve(cc, cid, t)
    tr = _ok(cc.post(f"/v1/cases/{cid}/speech/{t}/translate", json={"target_language": "en"}), 201)[
        "derivative_id"
    ]
    _approve(cc, cid, tr)
    return t, tr


def _status(cc: TestClient, cid: str) -> dict[str, dict[str, Any]]:
    body = _ok(cc.get(f"/v1/cases/{cid}/speech"))
    return {x["file_id"]: x for x in body["exhibits"]}


def test_status_lists_format_gaps_and_runtimes(cc: TestClient, cid: str) -> None:
    r = cc.get(f"/v1/cases/{cid}/speech")
    body = _ok(r)
    assert r.headers["cache-control"] == "no-store"
    assert body["supported_format"] == {
        "container": "wav",
        "codec": "pcm_s16le",
        "sample_rate": 16000,
        "channels": 1,
    }
    assert body["translation_pairs"] == [["es", "en"]]
    assert body["asr"]["state"] == "available"
    assert body["asr"]["evaluation_status"] == "unevaluated"
    assert body["translation"]["state"] == "available"
    ex = {x["file_id"]: x for x in body["exhibits"]}
    assert ex["E1"]["eligible"] and ex["E1"]["gaps"] == []
    assert {g["code"] for g in ex["E3"]["gaps"]} == {
        "sample_rate_unsupported",
        "channels_unsupported",
    }
    assert [g["code"] for g in ex["E4"]["gaps"]] == [
        "codec_unsupported",
        "sample_rate_unsupported",
    ]
    assert "127.0.0.1" not in r.text and "fake_whisper_cli" not in r.text


def test_unsupported_codec_and_rate_are_refused_and_recorded(
    cc: TestClient, cid: str, audit_file: Path
) -> None:
    r = _transcribe(cc, cid, "E4", "es")
    assert r.status_code == 422 and r.json()["code"] == "codec_unsupported"
    r = _transcribe(cc, cid, "E3", "es")
    assert r.status_code == 422 and r.json()["code"] == "sample_rate_unsupported"
    events = [json.loads(x) for x in audit_file.read_text().splitlines()]
    gaps = [e for e in events if e["event"] == "speech_coverage_gap"]
    assert [g["codes"] for g in gaps] == [
        ["codec_unsupported", "sample_rate_unsupported"],
        ["sample_rate_unsupported", "channels_unsupported"],
    ]
    assert _ok(cc.get(f"/v1/cases/{cid}/artifacts/derivatives"))["derivatives"] == []


def test_wrong_language_is_a_gap_and_keeps_no_transcript(cc: TestClient, cid: str) -> None:
    r = _transcribe(cc, cid, "E2", "es")
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "language_mismatch"
    assert "parcel" not in r.text
    gaps = _status(cc, cid)["E2"]["gaps"]
    assert [g["code"] for g in gaps] == ["language_mismatch"]
    assert _ok(cc.get(f"/v1/cases/{cid}/artifacts/derivatives"))["derivatives"] == []


def test_transcript_segments_are_native_sample_ranges(cc: TestClient, cid: str) -> None:
    rec = _ok(_transcribe(cc, cid, "E1", "es"), 201)
    assert (rec["kind"], rec["status"], rec["method"]) == ("text_transcript", "pending", "asr")
    assert rec["engine"] == "fake-org/fake-whisper" and rec["language"] == "es"
    assert rec["n_words"] == 3  # the 4th segment starts past the end and is dropped
    assert "muelle" not in json.dumps(rec)
    view = _ok(cc.post(f"/v1/cases/{cid}/speech/{rec['derivative_id']}/view", json={}))
    ranges = [
        (s["ref"]["locator"]["sample_start"], s["ref"]["locator"]["sample_end"])
        for s in view["segments"]
    ]
    # 1 ms = 16 samples at 16 kHz; the third segment (2400-3100 ms) is clipped to 48000 frames.
    assert ranges == [(0, 19200), (19200, 38400), (38400, 48000)]
    assert view["segments"][0]["text"] == "la entrega llega al muelle norte"
    assert view["transcript"]["n_dropped"] == 1
    for s in view["segments"]:
        got = _ok(cc.post(f"/v1/cases/{cid}/artifacts/resolve", json={"ref": s["ref"]}))
        assert got["artifact_id"]
    codes = [g["code"] for g in _status(cc, cid)["E1"]["gaps"]]
    assert codes == ["segment_out_of_range"]


def test_planted_phrase_resolves_to_the_original_clip(cc: TestClient, cid: str) -> None:
    t = _ok(_transcribe(cc, cid, "E1", "es"), 201)["derivative_id"]
    assert _search(cc, cid, '"muelle norte"')["n_hits"] == 0  # pending: not indexed
    _approve(cc, cid, t)
    res = _search(cc, cid, '"muelle norte"')
    [hit] = res["hits"]
    assert hit["match_source"] == "derivative:text_transcript"
    assert hit["field"] == "text_transcript"
    assert hit["segment_index"] == 0
    assert hit["derivative"]["kind"] == "text_transcript"
    assert hit["derivative"]["language"] == "es"
    loc = hit["segment_ref"]["locator"]
    assert (loc["kind"], loc["sample_start"], loc["sample_end"], loc["sample_rate"]) == (
        "audio_range",
        0,
        19200,
        16000,
    )
    assert hit["ref"]["file_id"] == "E1" and hit["ref"]["locator"]["kind"] == "whole"
    _ok(cc.post(f"/v1/cases/{cid}/artifacts/resolve", json={"ref": hit["segment_ref"]}))
    ctx = _ok(
        cc.post(
            f"/v1/cases/{cid}/search/context",
            json={"search_id": res["search_id"], "artifact_id": hit["artifact_id"]},
        )
    )
    [unit] = ctx["units"]
    assert unit["segment_index"] == 0
    assert unit["text"][unit["spans"][0]["start"] : unit["spans"][0]["end"]] == "muelle norte"
    # A field query reaches transcripts only.
    assert _search(cc, cid, "text_transcript:barco")["n_hits"] == 1


def test_translation_is_a_distinct_derivative_of_the_segments(cc: TestClient, cid: str) -> None:
    t = _ok(_transcribe(cc, cid, "E1", "es"), 201)["derivative_id"]
    r = cc.post(f"/v1/cases/{cid}/speech/{t}/translate", json={"target_language": "en"})
    assert r.status_code == 409  # only an approved transcript is translated
    _approve(cc, cid, t)
    tr = _ok(cc.post(f"/v1/cases/{cid}/speech/{t}/translate", json={"target_language": "en"}), 201)
    assert (tr["kind"], tr["source_derivative_id"], tr["language"]) == (
        "text_translation",
        t,
        "en",
    )
    assert _search(cc, cid, '"north pier"')["n_hits"] == 0  # pending
    _approve(cc, cid, tr["derivative_id"])
    [hit] = _search(cc, cid, '"north pier"')["hits"]
    assert hit["match_source"] == "derivative:text_translation"
    assert hit["derivative"]["source_derivative_id"] == t
    assert (hit["derivative"]["source_language"], hit["derivative"]["language"]) == ("es", "en")
    assert hit["segment_ref"]["locator"]["sample_end"] == 19200
    view = _ok(cc.post(f"/v1/cases/{cid}/speech/{t}/view", json={}))
    s0 = view["segments"][0]
    assert s0["text"] == "la entrega llega al muelle norte"
    assert s0["translation"] == "the delivery arrives at the north pier"
    assert s0["translation_state"] == "shown"
    assert view["translation"]["engine"]["model_id"] == "fake-org/fake-translate"


def test_unsupported_language_pair_is_a_gap(cc: TestClient, cid: str) -> None:
    t = _ok(_transcribe(cc, cid, "E2", "en"), 201)["derivative_id"]
    _approve(cc, cid, t)
    r = cc.post(f"/v1/cases/{cid}/speech/{t}/translate", json={"target_language": "en"})
    assert r.status_code == 422 and r.json()["code"] == "language_pair_unsupported"
    assert "language_pair_unsupported" in [g["code"] for g in _status(cc, cid)["E2"]["gaps"]]


def test_redacted_interval_leaves_search_views_translation_and_export(
    cc: TestClient, cid: str, audit_file: Path
) -> None:
    t, _ = _approved_pair(cc, cid)
    before = _search(cc, cid, "muelle OR pier")
    assert before["n_hits"] == 2
    summary = _ok(
        cc.post(
            f"/v1/cases/{cid}/speech/{t}/redactions",
            json={"sample_start": 100, "sample_end": 200},
        ),
        201,
    )
    assert summary["redacted_segments"] == [0]
    for q in ("muelle", '"north pier"', "entrega"):
        assert _search(cc, cid, q)["n_hits"] == 0, q
    assert cc.get(f"/v1/cases/{cid}/search/runs/{before['search_id']}").status_code == 404
    assert _search(cc, cid, "barco")["n_hits"] == 1  # the other segments stay searchable
    view = _ok(cc.post(f"/v1/cases/{cid}/speech/{t}/view", json={}))
    s0 = view["segments"][0]
    assert (s0["text"], s0["redacted"], s0["translation"], s0["translation_state"]) == (
        None,
        True,
        None,
        "withheld",
    )
    r = cc.post(f"/v1/cases/{cid}/speech/{t}/export")
    assert r.status_code == 200, r.text
    doc = r.json()
    assert doc["transcript"]["segments"][0] == {
        "index": 0,
        "ref": doc["transcript"]["segments"][0]["ref"],
        "withheld": "redacted",
    }
    assert "muelle" not in r.text and "north pier" not in r.text
    assert "barco" in r.text and "blue boat" in r.text
    assert [x["index"] for x in doc["translations"][0]["segments"]] == [1, 2]
    # A new translation never sends the redacted segment.
    tr2 = _ok(cc.post(f"/v1/cases/{cid}/speech/{t}/translate", json={"target_language": "en"}), 201)
    view2 = _ok(
        cc.post(f"/v1/cases/{cid}/speech/{t}/view", json={"translation_id": tr2["derivative_id"]})
    )
    assert view2["translation"]["withheld"] == [0]
    events = [json.loads(x) for x in audit_file.read_text().splitlines()]
    red = [e for e in events if e["event"] == "speech_interval_redacted"]
    assert red and red[0]["n_segments"] == 1
    assert any(e["event"] == "case_exported" for e in events)


def test_revoking_the_transcript_revokes_its_translation(cc: TestClient, cid: str) -> None:
    t, tr = _approved_pair(cc, cid)
    _ok(cc.post(f"/v1/cases/{cid}/artifacts/derivatives/{t}/revoke"))
    recs = {
        r["derivative_id"]: r["status"]
        for r in _ok(cc.get(f"/v1/cases/{cid}/artifacts/derivatives"))["derivatives"]
    }
    assert recs == {t: "revoked", tr: "revoked"}
    assert _search(cc, cid, "barco OR boat")["n_hits"] == 0
    assert cc.post(f"/v1/cases/{cid}/speech/{t}/export").status_code == 409
    assert cc.post(f"/v1/cases/{cid}/speech/{t}/view", json={}).status_code == 409


def test_unconfigured_runtime_is_unavailable(tmp_path: Path, audit_file: Path) -> None:
    cc = _client(tmp_path, audit_file, asr_cli=None, asr_revision=None)
    cid = _case(cc)
    assert _ok(cc.get(f"/v1/cases/{cid}/speech"))["asr"]["state"] == "not_configured"
    r = _transcribe(cc, cid, "E1", "es")
    assert r.status_code == 503 and r.json()["code"] == "runtime_unavailable"


def test_whisper_output_parsing_is_strict() -> None:
    lang, segs = parse_whisper_json(
        {
            "result": {"language": "ES"},
            "transcription": [{"offsets": {"from": 0, "to": 10}, "text": "x"}],
        }
    )
    assert lang == "es" and segs[0].to_ms == 10
    assert parse_whisper_json({"result": {"language": "auto"}, "transcription": []})[0] is None
    with pytest.raises(MalformedResponse):
        parse_whisper_json({"transcription": [{"offsets": {}, "text": "x"}]})


def test_no_text_reaches_logs_or_the_trail(
    cc: TestClient,
    cid: str,
    audit_file: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    t, _ = _approved_pair(cc, cid)
    _search(cc, cid, '"muelle norte"')
    _transcribe(cc, cid, "E2", "es")
    _ok(cc.post(f"/v1/cases/{cid}/speech/{t}/view", json={}))
    trail = audit_file.read_text()
    logs = caplog.text
    req_logs = "".join(p.read_text() for p in (tmp_path / "cases").rglob("requests.jsonl"))
    assert req_logs  # the translation requests were logged, as metadata
    for word in PLANTED:
        assert word not in trail, word
        assert word not in logs, word
        assert word not in req_logs, word
