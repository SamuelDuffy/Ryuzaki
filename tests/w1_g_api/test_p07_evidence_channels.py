"""P07 evidence channels.

Research side: the fusion benchmark route serves Codex's aggregate results.json as read (every
number traces to the file), "unavailable" without it, and the HANDOFF gate is never met by it.
Case side: the evidence-channels route states which channels each scoped message has, from the
Timeline's projection and the Thread view's attachments, and carries no score of any kind.
Synthetic fixtures only (tests/fixtures/synthetic_only/{fusion_benchmark,context_mixed,chats})."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.app import create_app
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.settings import Settings
from ryuzaki_core.schemas.evidence_channels import CHANNELS, EvidenceChannelsResult

from .conftest import FakeClock

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "synthetic_only"
RESULTS = FIX / "fusion_benchmark" / "results.json"
CODEX = ROOT / "experiments" / "forensic_research" / "fusion_wiki" / "results.json"
MAIL = FIX / "context_mixed" / "E1-dispatch-mail.mbox"
CHAT = FIX / "context_mixed" / "E2-crew-chat.json"
PLAIN = FIX / "chats" / "conv_cooking_00.txt"

# Key fragments that would mean a score, LR, threshold or fused output reached the case view.
SCORE_WORDS = ("score", "llr", "likelihood", "threshold", "fused", "fusion", "cllr", "probab")


# -- research: fusion benchmark ---------------------------------------------------------------


def _bench(path: Path | None) -> dict[str, Any]:
    app = create_app()
    app.state.fusion_results_path = path
    r = TestClient(app).get("/v1/research/fusion-benchmark")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    body: dict[str, Any] = r.json()
    return body


def _numbers(x: Any) -> Iterator[float]:
    if isinstance(x, bool):
        return
    if isinstance(x, int | float):
        yield float(x)
    elif isinstance(x, dict):
        for v in x.values():
            yield from _numbers(v)
    elif isinstance(x, list):
        for v in x:
            yield from _numbers(v)


def _check_traces(body: dict[str, Any], path: Path) -> None:
    """Every number in the response is a number of the file, at its own place."""
    doc = json.loads(path.read_bytes())
    assert body["status"] == "ok"
    assert body["source_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert body["study_status"] == doc["status"]
    for k in ("archive_rows", "eligible_threads", "matched_blocks", "archive_sha256"):
        assert body[k] == doc[k]
    parts = body["partitions"]
    assert [p["blocks"] for p in parts] == doc["train_cal_eval_blocks"]
    assert [p["distinct_accounts"] for p in parts] == doc["train_cal_eval_distinct_accounts"]
    for arm in body["arms"]:
        raw = doc["results"].get(arm["arm_id"])
        assert arm["in_file"] == (raw is not None)
        raw = raw or {}
        for k in ("cllr", "auc", "coverage", "false_supports", "false_inconsistent", "delta_cllr"):
            assert arm[k] == raw.get(k), (arm["arm_id"], k)
        assert arm["delta_cllr_interval"] == raw.get("paired_95_interval")
    allowed = set(_numbers(doc))
    assert set(_numbers(body)) <= allowed, "a number in the response is not in the file"


def test_unavailable_without_the_file(tmp_path: Path) -> None:
    body = _bench(tmp_path / "absent.json")
    assert body["status"] == "unavailable"
    assert "not on this machine" in body["reason"]
    assert body["arms"] == [] and body["partitions"] == []
    assert body["gate"]["met"] is False
    assert list(_numbers(body)) == []


def test_unavailable_when_the_file_is_malformed(tmp_path: Path) -> None:
    bad = tmp_path / "results.json"
    bad.write_text("{not json")
    assert _bench(bad)["status"] == "unavailable"
    bad.write_text(json.dumps({"results": {"lexical_fusion": {}}}))
    body = _bench(bad)
    assert body["status"] == "unavailable" and "baseline" in body["reason"]


def test_fixture_numbers_trace_to_the_file_and_missing_arms_are_null() -> None:
    body = _bench(RESULTS)
    _check_traces(body, RESULTS)
    arms = {a["arm_id"]: a for a in body["arms"]}
    assert body["primary_baseline"] == "lexical" and body["primary_candidate"] == "lexical_fusion"
    assert arms["lexical_fusion"]["channels"] == ["lexical", "temporal", "reply"]
    for missing in ("lexical_reply", "availability_only", "permuted_metadata"):
        assert arms[missing]["in_file"] is False
        assert all(arms[missing][k] is None for k in ("cllr", "auc", "coverage", "delta_cllr"))
    assert body["channel_availability"] is None  # the file reports none: never filled in


def test_gate_is_not_met_and_each_check_is_decided_from_the_file() -> None:
    body = _bench(RESULTS)
    gate = body["gate"]
    assert gate["met"] is False
    checks = {c["check_id"]: c["met"] for c in gate["checks"]}
    # Interval [-0.045, 0.005]: its upper bound is not below 0.
    assert checks["paired_cllr_gain"] is False
    # Point rates of 20% and 27.5% are already above 5%.
    assert checks["false_supports"] is False and checks["false_inconsistent"] is False
    # 0.8 -> 0.725 is a decline of more than 5 points.
    assert checks["coverage"] is False
    assert checks["shortcut_controls"] is None  # no frozen rule in the file
    assert checks["fresh_cohort"] is False  # a seen archive


def test_gate_leaves_undecidable_checks_open(tmp_path: Path) -> None:
    doc = json.loads(RESULTS.read_text())
    doc["status"] = "synthetic_fixture_fresh"
    doc["results"]["lexical_fusion"].update(
        false_supports=0.01,
        false_inconsistent=0.02,
        coverage=0.79,
        paired_95_interval=[-0.05, -0.01],
    )
    p = tmp_path / "results.json"
    p.write_text(json.dumps(doc))
    gate = _bench(p)["gate"]
    checks = {c["check_id"]: c["met"] for c in gate["checks"]}
    assert checks["paired_cllr_gain"] is True and checks["coverage"] is True
    # The file has point rates only: their upper bounds are not decided.
    assert checks["false_supports"] is None and checks["false_inconsistent"] is None
    assert gate["met"] is False


@pytest.mark.skipif(not CODEX.exists(), reason="Codex's fusion_wiki results are not on this branch")
def test_codex_results_trace_to_the_file() -> None:
    body = _bench(CODEX)
    _check_traces(body, CODEX)
    assert body["gate"]["met"] is False


# -- case: evidence channels ------------------------------------------------------------------


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=AuditLog(clock))


def _case(cc: TestClient) -> str:
    case_id: str = cc.post("/v1/cases", json={"name": "Channels synthetic"}).json()["case_id"]
    for fid, path, mime in (
        ("E1", MAIL, "application/mbox"),
        ("E2", CHAT, "application/json"),
        ("E3", PLAIN, "text/plain"),
    ):
        r = cc.post(
            f"/v1/cases/{case_id}/files",
            files={"file": (path.name, path.read_bytes(), mime)},
            data={"file_id": fid},
        )
        assert r.status_code == 201, r.text
    return case_id


def _channels(cc: TestClient, case_id: str, **params: Any) -> dict[str, Any]:
    r = cc.get(f"/v1/cases/{case_id}/evidence-channels", params={"limit": 200, **params})
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    EvidenceChannelsResult.model_validate(r.json()["result"])
    body: dict[str, Any] = r.json()
    return body


def _keys(x: Any) -> Iterator[str]:
    if isinstance(x, dict):
        for k, v in x.items():
            yield k
            yield from _keys(v)
    elif isinstance(x, list):
        for v in x:
            yield from _keys(v)


def _item(items: list[dict[str, Any]], fid: str, row: int) -> dict[str, Any]:
    return next(i for i in items if i["ref"]["file_id"] == fid and i["ref"]["row_index"] == row)


def test_channels_follow_the_timeline_and_thread_facts(cc: TestClient) -> None:
    case_id = _case(cc)
    body = _channels(cc, case_id, file_id=["E1", "E2"])
    result = body["result"]
    assert result["feature"] == "evidence_channels"
    assert result["observation_class"] == "observed_fact"
    p = result["payload"]
    items = p["items"]
    assert p["n_messages"] == p["n_items"] == len(items) == 12  # 7 email rows + 5 chat rows
    # The same timestamp, reply link and eligibility as the evidence events (not recomputed).
    events = cc.get(
        f"/v1/cases/{case_id}/evidence/events", params={"limit": 200, "file_id": ["E1", "E2"]}
    ).json()["events"]
    for e in events:
        i = _item(items, e["ref"]["file_id"], e["ref"]["row_index"])
        assert (i["timestamp"], i["reply"], i["text"]) == (e["timestamp"], e["reply"], e["text"])
    # Hand-written thread facts (context_mixed/expected.json).
    root = _item(items, "E1", 0)
    assert [a["filename"] for a in root["attachments"]] == ["gate-log.csv"]
    assert root["states"]["media_attachments"] == "attachments_linked"
    assert root["n_replies_received"] == 1
    assert root["states"]["reply_structure"] == "replied_to_only"
    assert _item(items, "E1", 1)["states"]["reply_structure"] == "reply_resolved"
    assert _item(items, "E1", 3)["states"]["reply_structure"] == "reply_target_missing"
    assert _item(items, "E1", 6)["states"]["reply_structure"] == "reply_ambiguous"
    assert _item(items, "E2", 3)["states"]["reply_structure"] == "reply_target_missing"
    assert _item(items, "E2", 1)["states"]["media_attachments"] == "attachments_linked"
    assert all(
        i["attachment_support"] == "available" and "reply_structure" in i["available"]
        for i in items
        if i["states"]["reply_structure"] in ("reply_resolved", "replied_to_only")
    )
    # Coverage adds up, per channel and across patterns.
    for c in p["channels"]:
        assert sum(s["count"] for s in c["states"]) == c["n_messages"] == 12
        assert c["n_available"] == sum(c["channel"] in i["available"] for i in items)
    assert [c["channel"] for c in p["channels"]] == list(CHANNELS)
    assert sum(x["count"] for x in p["patterns"]) == 12


def test_reader_without_context_is_unsupported_not_zero(cc: TestClient) -> None:
    case_id = _case(cc)
    p = _channels(cc, case_id, file_id=["E3"])["result"]["payload"]
    assert p["items"]
    assert {i["attachment_support"] for i in p["items"]} == {"unsupported_by_reader"}
    media = next(c for c in p["channels"] if c["channel"] == "media_attachments")
    assert media["n_available"] == 0
    assert {s["state"]: s["count"] for s in media["states"]}[
        "attachments_unsupported_by_reader"
    ] == p["n_messages"]


def test_filter_and_pages(cc: TestClient) -> None:
    case_id = _case(cc)
    full = _channels(cc, case_id)["result"]["payload"]
    missing = _channels(cc, case_id, channel="media_attachments", filter="missing")
    mp = missing["result"]["payload"]
    assert mp["n_messages"] == full["n_messages"]
    assert all("media_attachments" not in i["available"] for i in mp["items"])
    has = _channels(cc, case_id, channel="media_attachments", filter="available")["result"]
    assert has["payload"]["n_items"] + mp["n_items"] == full["n_messages"]
    page = _channels(cc, case_id, limit=3, offset=2)["result"]["payload"]
    assert [i["ref"] for i in page["items"]] == [i["ref"] for i in full["items"][2:5]]
    r = cc.get(f"/v1/cases/{case_id}/evidence-channels", params={"channel": "timing"})
    assert (r.status_code, r.json()["code"]) == (400, "invalid_filter")


def test_case_view_emits_no_score_and_no_text(cc: TestClient) -> None:
    case_id = _case(cc)
    body = _channels(cc, case_id)
    keys = {k.lower() for k in _keys(body)}
    assert not [k for k in keys if any(w in k for w in SCORE_WORDS)], keys
    ref = body["result"]["payload"]["items"][0]["ref"]
    text = cc.post(f"/v1/cases/{case_id}/evidence/message-view", json={"ref": ref}).json()["text"]
    assert text and text not in json.dumps(body)


def test_empty_scope_is_insufficient(cc: TestClient) -> None:
    case_id = _case(cc)
    r = _channels(
        cc, case_id, file_id=["E2"], start="2000-01-01T00:00:00Z", end="2000-01-02T00:00:00Z"
    )
    result = r["result"]
    # Undated messages still enter the scope; only a scope without any message is insufficient.
    if result["payload"]["n_messages"] == 0:
        assert result["status"] == "insufficient"
        assert result["reasons"] == ["no_messages_in_scope"]
    else:
        assert all(i["timestamp"]["utc"] is None for i in result["payload"]["items"])
