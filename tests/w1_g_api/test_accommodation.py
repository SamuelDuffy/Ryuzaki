"""ER08 case routes on the synthetic mailbox: exclusion reasons, windows, source links, no
inference fields, coverage, and the research diagnostic's unavailable and read states."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.settings import Settings
from ryuzaki_core.schemas.accommodation import ALTERNATIVES, NOT_CLAIMED

from .accommodation_mailbox import FIXTURE, build

FORBIDDEN_KEYS = (
    "score",
    "contrast",
    "difference",
    "delta",
    "effect",
    "p_value",
    "pvalue",
    "shuffle",
    "bootstrap",
    "interval",
    "ci95",
    "likelihood",
    "verdict",
    "significan",
    "influence",
    "causal",
    "accommodated",
    "identity",
    "similarity",
    "probability",
)


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"))


@pytest.fixture
def case_id(cc: TestClient) -> str:
    r = cc.post("/v1/cases", json={"name": "ER08 synthetic"})
    assert r.status_code == 201, r.text
    cid: str = r.json()["case_id"]
    r = cc.post(
        f"/v1/cases/{cid}/files",
        files={"file": ("E1-dyads.mbox", FIXTURE.read_bytes(), "application/mbox")},
        data={"file_id": "E1"},
    )
    assert r.status_code == 201, r.text
    return cid


def _keys(obj: Any) -> Iterator[str]:
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from _keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _keys(v)


def _list(cc: TestClient, case_id: str, **params: Any) -> dict[str, Any]:
    r = cc.get(f"/v1/cases/{case_id}/accommodation", params=params)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body: dict[str, Any] = r.json()
    return body


def _dyads(body: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    return {(d["focal_label"], d["partner_label"]): d for d in body["result"]["payload"]["dyads"]}


def _who(label: str) -> str:
    return label.split("@")[0]


def _dyad(cc: TestClient, case_id: str, focal: str, partner: str, **kw: Any) -> dict[str, Any]:
    body = _list(cc, case_id)
    accounts = {
        _who(d[f"{side}_label"]): d[f"{side}_account_ref"]
        for d in body["result"]["payload"]["dyads"]
        for side in ("focal", "partner")
    }
    r = cc.get(
        f"/v1/cases/{case_id}/accommodation/dyad",
        params={
            "snapshot_id": body["snapshot"]["snapshot_id"],
            "focal_account_ref": accounts[focal],
            "partner_account_ref": accounts[partner],
            **kw,
        },
    )
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


def test_fixture_is_current() -> None:
    assert FIXTURE.read_bytes() == build()


def test_every_dyad_has_its_status_and_rule(cc: TestClient, case_id: str) -> None:
    body = _list(cc, case_id)
    result = body["result"]
    assert result["feature"] == "accommodation_windows"
    assert result["observation_class"] == "derived_measurement"
    status = {
        (_who(f), _who(p)): (d["status"], d["excluded_by"]) for (f, p), d in _dyads(body).items()
    }
    assert status == {
        ("fen", "pat"): ("windows_built", None),
        ("kim", "lee"): ("excluded", "gap_below_minimum"),
        ("ann", "bob"): ("excluded", "repeated_text"),
        ("dan", "kim"): ("excluded", "fewer_than_four_matched_replies"),
        ("pat", "cal"): ("excluded", "no_matched_reply"),
        ("lee", "dan"): ("excluded", "no_matched_reply"),
        ("bob", "dan"): ("excluded", "no_matched_reply"),
    }
    fen = next(d for k, d in _dyads(body).items() if _who(k[0]) == "fen")
    assert fen["n_explicit_replies"] == 7 and fen["n_matched_replies"] == 4
    assert {r["reason"]: r["count"] for r in fen["replies_excluded"]} == {
        "conversation_too_small": 1,
        "focal_message_excluded": 1,
        "partner_message_excluded": 1,
    }
    assert fen["gap_days"] > 30
    cov = result["payload"]["coverage"]
    assert cov["n_dyads_considered"] == 7 and cov["n_dyads_windows_built"] == 1
    assert {r["reason"]: r["count"] for r in cov["dyads_excluded"]} == {
        "fewer_than_four_matched_replies": 1,
        "gap_below_minimum": 1,
        "no_matched_reply": 3,
        "repeated_text": 1,
    }
    excluded = {r["reason"]: r["count"] for r in cov["messages_excluded"]}
    assert excluded == {"length_out_of_range": 2, "quoted_lines": 1, "undated": 1}
    assert cov["n_messages_eligible"] + sum(excluded.values()) == cov["n_messages"]


def test_windows_link_their_source_messages(cc: TestClient, case_id: str) -> None:
    res = _dyad(cc, case_id, "fen", "pat", language="en")["result"]
    p = res["payload"]
    assert res["status"] == "ready"
    assert [c["state"] for c in p["trace"]] == ["passed"] * 5
    assert [w["window"] for w in p["windows"]] == ["early", "late"]
    for w in p["windows"]:
        assert [m["role"] for m in w["messages"]] == ["focal", "partner", "control"] * 2
        assert w["n_conversations"] == 2
    refs = [m["ref"] for w in p["windows"] for m in w["messages"]]
    assert res["evidence_refs"] == refs and all(r["file_id"] == "E1" for r in refs)
    # Every window message opens in the audited message view, and roles match its sender.
    labels = {"focal": "fen", "partner": "pat", "control": "cal"}
    events = cc.get(
        f"/v1/cases/{case_id}/evidence/events", params={"file_id": "E1", "limit": 200}
    ).json()["events"]
    by_row = {e["ref"]["row_index"]: e for e in events}
    for w in p["windows"]:
        for m in w["messages"]:
            assert _who(by_row[m["ref"]["row_index"]]["account_label"]) == labels[m["role"]]
            view = cc.post(f"/v1/cases/{case_id}/evidence/message-view", json={"ref": m["ref"]})
            assert view.status_code == 200
    # Matched replies in time order; the selected ones carry their window.
    assert [r["window"] for r in p["replies"]] == ["early", "early", "late", "late"]
    assert {r["reason"] for r in p["excluded_replies"]} == {
        "conversation_too_small",
        "focal_message_excluded",
        "partner_message_excluded",
    }
    # Phase 09 values per window and role; the late focal and partner end with "!".
    values = {(f["window"], f["role"], f["feature"]): f for f in p["features"]}
    assert len(values) == 2 * 3 * 4
    assert values[("late", "focal", "terminal_exclaim")]["value"] == 1.0
    assert values[("early", "focal", "terminal_exclaim")]["value"] == 0.0
    assert values[("early", "control", "token_count")]["denominator"] == 2


def test_word_list_feature_needs_a_language(cc: TestClient, case_id: str) -> None:
    p = _dyad(cc, case_id, "fen", "pat")["result"]["payload"]
    pron = [f for f in p["features"] if f["feature"] == "fw_pronoun"]
    assert pron and all(f["unavailable"] == "language_not_declared" for f in pron)
    assert all(f["value"] is None and f["numerator"] is None for f in pron)


@pytest.mark.parametrize(
    ("focal", "partner", "reason", "failed"),
    [
        ("kim", "lee", "gap_below_minimum", "minimum_gap"),
        ("ann", "bob", "repeated_text", "distinct_texts"),
        ("dan", "kim", "fewer_than_four_matched_replies", "four_matched_replies"),
        ("pat", "cal", "no_matched_reply", "matched_replies"),
        ("cal", "fen", "no_explicit_replies", "explicit_replies"),
    ],
)
def test_an_excluded_dyad_names_the_rule(
    cc: TestClient, case_id: str, focal: str, partner: str, reason: str, failed: str
) -> None:
    res = _dyad(cc, case_id, focal, partner)["result"]
    assert res["status"] == "insufficient" and res["reasons"] == [reason]
    p = res["payload"]
    assert p["dyad"]["excluded_by"] == reason
    assert p["windows"] == [] and p["features"] == [] and res["evidence_refs"] == []
    states = {c["rule"]: c["state"] for c in p["trace"]}
    assert states[failed] == "failed"
    order = [c["rule"] for c in p["trace"]]
    after = order[order.index(failed) + 1 :]
    assert all(states[r] == "not_reached" for r in after)
    assert all(states[r] == "passed" for r in order[: order.index(failed)])


def test_no_inference_fields_and_fixed_claim(cc: TestClient, case_id: str) -> None:
    for body in (_list(cc, case_id), _dyad(cc, case_id, "fen", "pat", language="en")):
        keys = {k.lower() for k in _keys(body)}
        assert not [k for k in keys if any(f in k for f in FORBIDDEN_KEYS)], keys
        p = body["result"]["payload"]
        assert p["scope_of_claim"] == "descriptive_only"
        assert tuple(p["not_claimed"]) == NOT_CLAIMED
        assert tuple(p["alternatives"]) == ALTERNATIVES
        assert any(a.startswith("Topic") for a in p["alternatives"])
        assert any(a.startswith("Exposure") for a in p["alternatives"])


def test_no_message_text_in_answers_or_logs(
    cc: TestClient, case_id: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    texts = [
        b.split("\n\n", 1)[1].strip()
        for b in FIXTURE.read_text("utf-8").split("\nFrom ")
        if "\n\n" in b
    ]
    answers = json.dumps(_list(cc, case_id)) + json.dumps(_dyad(cc, case_id, "fen", "pat"))
    for t in texts:
        assert t not in answers and t not in caplog.text


def test_selection_errors(cc: TestClient, case_id: str) -> None:
    body = _list(cc, case_id)
    sid = body["snapshot"]["snapshot_id"]
    ref = body["result"]["payload"]["dyads"][0]["focal_account_ref"]
    url = f"/v1/cases/{case_id}/accommodation/dyad"
    r = cc.get(
        url, params={"snapshot_id": sid, "focal_account_ref": ref, "partner_account_ref": ref}
    )
    assert (r.status_code, r.json()["code"]) == (400, "invalid_selection")
    other = "0" * 32
    r = cc.get(
        url, params={"snapshot_id": sid, "focal_account_ref": ref, "partner_account_ref": other}
    )
    assert (r.status_code, r.json()["code"]) == (422, "unknown_account_ref")
    r = cc.get(
        url,
        params={"snapshot_id": "1" * 32, "focal_account_ref": ref, "partner_account_ref": other},
    )
    assert r.status_code == 409


def test_a_case_without_reply_links_is_insufficient(cc: TestClient) -> None:
    cid = cc.post("/v1/cases", json={"name": "ER08 empty"}).json()["case_id"]
    chat = b"[2026-01-01 10:00:00] a: synthetic line one about the tide tables today\n"
    r = cc.post(
        f"/v1/cases/{cid}/files",
        files={"file": ("E1.txt", chat, "text/plain")},
        data={"file_id": "E1"},
    )
    assert r.status_code == 201, r.text
    res = _list(cc, cid)["result"]
    assert res["status"] == "insufficient" and res["reasons"] == ["no_explicit_replies"]
    assert res["payload"]["dyads"] == []


# -- research diagnostic -------------------------------------------------------------------------

SYNTHETIC_RESULTS = {
    "archive_rows": 101,
    "candidate_dyads": 11,
    "four_replies_and_minimum_gap": 7,
    "disjoint_dyads": 3,
    "status": "exploratory",
    "median_gap_days": 41.5,
    "measures": {
        "all": {
            "mean_contrast": 0.25,
            "bootstrap_ci95": [-0.5, 0.75],
            "two_sided_time_shuffle_tail": 0.5,
        },
        "punctuation": {
            "mean_contrast": -0.125,
            "bootstrap_ci95": [-1.0, 1.0],
            "two_sided_time_shuffle_tail": 1.0,
        },
    },
}


def test_research_view_reads_the_results_file(cc: TestClient, tmp_path: Path) -> None:
    f = tmp_path / "results.json"
    f.write_text(json.dumps(SYNTHETIC_RESULTS), encoding="utf-8")
    cc.app.state.er08_results_path = f  # type: ignore[attr-defined]
    body = cc.get("/v1/research/accommodation").json()
    assert body["status"] == "ok" and body["source"] == "results.json"
    assert len(body["source_sha256"]) == 64
    assert body["results"] == SYNTHETIC_RESULTS
    assert [r["view"] for r in body["rows"]] == ["all", "punctuation"]
    assert body["rows"][1]["bootstrap_ci95"] == [-1.0, 1.0]
    assert "lead/lag placebo" in body["gate"]


@pytest.mark.parametrize("content", [None, "{}", '{"archive_rows": 1, "extra": 2}'])
def test_research_view_is_unavailable_without_a_valid_file(
    cc: TestClient, tmp_path: Path, content: str | None
) -> None:
    f = tmp_path / "results.json"
    if content is not None:
        f.write_text(content, encoding="utf-8")
    cc.app.state.er08_results_path = f  # type: ignore[attr-defined]
    body = cc.get("/v1/research/accommodation").json()
    assert body["status"] == "unavailable" and body["reason"]
    assert body["results"] is None and body["rows"] == []
