"""POST /v1/alternatives-phrasing (A5): assistant wording for the gate's alternatives. The
stand-in model may only reword the deterministic lines (the order is fixed). All names are
synthetic; no real model runs."""

from __future__ import annotations

import importlib.util
import json
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.agent_alternatives import (
    AlternativesPhrasingRequest,
    apply_alternatives_phrasing,
)

ROOT = Path(__file__).resolve().parents[2]
MARKER = f"zqxalt{uuid.uuid4().hex[:12]}"


def line(oid: str, fid: str, fname: str, n: str) -> dict[str, Any]:
    return {"id": oid, "text": f"in {fid}, {fname}, {n} messages", "keep": [fid, fname, n]}


BODY: dict[str, Any] = {
    "side": "known",
    "options": [
        line("a", "E1", "s-crew.json", "412"),
        line("b", "E1", "s-crew.json", "1,204"),
        line("c", "E3", "s-tips.txt", "57"),
    ],
}


def _with(
    make_client: Callable[..., TestClient], answer: dict[str, Any] | Exception
) -> tuple[TestClient, list[Any]]:
    """A stand-in for the local model: returns a fixed answer (or fails)."""
    calls: list[Any] = []

    def fake(side: str, options: list[dict[str, str]]) -> dict[str, Any]:
        calls.append((side, options))
        if isinstance(answer, Exception):
            raise answer
        return answer

    return make_client(alternatives_phraser=fake), calls


def test_assistant_off_returns_the_lines_labelled_deterministic(client: TestClient) -> None:
    r = client.post("/v1/alternatives-phrasing", json=BODY)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["phrasing"] == "deterministic" and out["phrasing_rejected_because"] == []
    assert out["options"] == [{"id": o["id"], "text": o["text"]} for o in BODY["options"]]
    assert "Wording only" in out["note"]


def test_model_may_reword_but_not_reorder(make_client: Callable[..., TestClient]) -> None:
    c, calls = _with(
        make_client,
        {
            "order": ["c", "a"],
            "texts": {
                "c": "57 messages in E3 (s-tips.txt)",
                "b": "E1 (s-crew.json): 1,204 messages",
            },
        },
    )
    out = c.post("/v1/alternatives-phrasing", json=BODY).json()
    assert out["phrasing"] == "assistant" and out["phrasing_rejected_because"] == []
    # The fixed ranking stands whatever order the model gives; none dropped.
    assert [o["id"] for o in out["options"]] == ["a", "b", "c"]
    # "a" had no new text: its deterministic wording stands.
    assert out["options"][0]["text"] == "in E1, s-crew.json, 412 messages"
    assert out["options"][1]["text"] == "E1 (s-crew.json): 1,204 messages"
    assert out["options"][2]["text"] == "57 messages in E3 (s-tips.txt)"
    # The model sees the side and each line's id and text only (not the keep list).
    side, options = calls[0]
    assert side == "known"
    assert [set(o) for o in options] == [{"id", "text"}] * 3


def t(text: Any) -> dict[str, Any]:
    """A model answer that rewords line "a" only."""
    return {"texts": {"a": text}}


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        ({"order": ["a", "b", "c", "d"]}, "unknown_item"),
        ({"texts": {"d": "in E2, s-other.json, 30 messages"}}, "unknown_item"),
        ({"order": ["a", "a", "b"]}, "duplicate_item"),
        (t("in E1, s-crew.json, 4120 messages"), "number_not_in_line"),
        (t("in E1, s-crew.json, 412 messages over 3 years"), "number_not_in_line"),
        (t("in E2, s-crew.json, 412 messages"), "exhibit_not_in_line"),
        (t("in E1, s-crew.json and E4, 412 messages"), "exhibit_not_in_line"),
        (t("in E1, s-crew.json, 412 messages, like other.csv"), "file_not_in_line"),
        (t("in E1, 412 messages"), "fact_dropped"),
        (t("in s-crew.json, 412 messages"), "fact_dropped"),
        (t("in E1, s-crew.json, many messages"), "fact_dropped"),
        (t("in E1, s-crew.json, 412 messages; likely the same writer"), "claim_language"),
        (t("in E1, s-crew.json, 412 messages, probably a match"), "claim_language"),
        (t("the best choice: E1, s-crew.json, 412 messages"), "claim_language"),
        (t("the candidate wrote these: E1, s-crew.json, 412 messages"), "claim_language"),
        (t("E1, s-crew.json, 412 messages in a similar style"), "claim_language"),
        (t("E1, s-crew.json, 412 messages (90% chance)"), "claim_language"),
        (t("in E1, s-crew.json,\n412 messages"), "length_or_lines"),
        (t("in E1, s-crew.json, 412 messages " + "x" * 200), "length_or_lines"),
        (t(""), "length_or_lines"),
        (t(412), "length_or_lines"),
        ({"order": "a"}, "malformed"),
        ({"texts": ["a"]}, "malformed"),
    ],
)
def test_bad_model_answers_fall_back_to_the_lines(
    make_client: Callable[..., TestClient], answer: dict[str, Any], code: str
) -> None:
    c, _ = _with(make_client, answer)
    out = c.post("/v1/alternatives-phrasing", json=BODY).json()
    assert out["phrasing"] == "deterministic"
    assert code in out["phrasing_rejected_because"]
    assert out["options"] == [{"id": o["id"], "text": o["text"]} for o in BODY["options"]]


def test_model_failure_keeps_the_lines(make_client: Callable[..., TestClient]) -> None:
    c, _ = _with(make_client, ConnectionError())
    r = c.post("/v1/alternatives-phrasing", json=BODY)
    assert r.status_code == 200
    out = r.json()
    assert out["phrasing"] == "deterministic"
    assert out["phrasing_rejected_because"] == ["assistant_unavailable"]
    assert [o["id"] for o in out["options"]] == ["a", "b", "c"]


def test_apply_never_adds_or_drops_an_alternative() -> None:
    req = AlternativesPhrasingRequest.model_validate(BODY)
    out, rejected = apply_alternatives_phrasing(req.options, {"order": ["b"], "texts": {}})
    assert rejected == []
    assert [o.id for o in out] == ["a", "b", "c"]  # fixed ranking, whatever order the model gives
    out, rejected = apply_alternatives_phrasing(req.options, {})
    assert rejected == [] and [o.text for o in out] == [o.text for o in req.options]


@pytest.mark.parametrize(
    "bad",
    [
        {**BODY, "account": "someone"},  # extra field
        {**BODY, "side": "both"},
        {**BODY, "options": []},
        {**BODY, "options": BODY["options"] + [line("d", "E4", "x.json", "9")]},  # more than 3
        {**BODY, "options": [BODY["options"][0], BODY["options"][0]]},  # duplicate ids
        {**BODY, "options": [{**BODY["options"][0], "id": "alt1"}]},
        {**BODY, "options": [{**BODY["options"][0], "keep": ["E9"]}]},  # keep not in text
        {**BODY, "options": [{**BODY["options"][0], "name": "x"}]},
        {**BODY, "options": [{**BODY["options"][0], "text": "x" * 201, "keep": []}]},
    ],
)
def test_request_is_strict(client: TestClient, bad: dict[str, Any]) -> None:
    r = client.post("/v1/alternatives-phrasing", json=bad)
    assert r.status_code == 400, r.text


def test_no_text_in_logs(
    make_client: Callable[..., TestClient], caplog: pytest.LogCaptureFixture
) -> None:
    c, _ = _with(make_client, {"texts": {"a": f"{MARKER} likely"}})
    named = {"side": "known", "options": [line("a", "E1", f"{MARKER}.json", "12")]}
    with caplog.at_level("DEBUG"):
        r = c.post("/v1/alternatives-phrasing", json=named)
        assert r.status_code == 200
        assert c.post("/v1/alternatives-phrasing", json={**named, "x": MARKER}).status_code == 400
    assert r.json()["phrasing_rejected_because"]
    assert MARKER not in caplog.text


# --------------------------------------------------------------------- agent server route


def test_agent_server_alternatives_route_with_a_fake_model() -> None:
    """agent/server.py's /phrase-alternatives handler, without loading MLX (fake Extractor)."""
    import threading
    import urllib.error
    import urllib.request
    from http.server import ThreadingHTTPServer

    spec = importlib.util.spec_from_file_location("agent_server_a", ROOT / "agent" / "server.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert "never say who wrote" in mod.ALTERNATIVES_PROMPT

    class Fake:
        name = "fake@0"

        def phrase_alternatives(self, side: str, options: list[dict[str, Any]]) -> dict[str, Any]:
            return {"order": [o["id"] for o in reversed(options)], "side": side}

        def __call__(self, request: str, files: dict[str, list[str]]) -> dict[str, Any]:
            return {"intent": "unclear"}

    server = ThreadingHTTPServer(("127.0.0.1", 0), mod.make_handler(Fake()))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/phrase-alternatives"
        options = [{"id": "a", "text": "t"}, {"id": "b", "text": "u"}]
        req = urllib.request.Request(
            url, data=json.dumps({"side": "known", "options": options}).encode()
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            out = json.loads(resp.read())
        assert out == {"phrasing": {"order": ["b", "a"], "side": "known"}, "model": "fake@0"}
        for bad in ({"side": "both", "options": options}, {"side": "known", "options": "x"}):
            r = urllib.request.Request(url, data=json.dumps(bad).encode())
            with pytest.raises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(r, timeout=5)
            assert e.value.code == 400
    finally:
        server.shutdown()
