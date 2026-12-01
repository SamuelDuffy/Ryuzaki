"""POST /v1/describe with an injected fake model (no model needed)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.agent_describe import FileFacts, check_sentence, template_sentence
from textstyle_api.app import create_app

FACTS: dict[str, Any] = {
    "format": "WhatsApp export",
    "kind_of_writing": "Text messages",
    "kind_of_writing_checked": True,
    "n_accounts": 2,
    "n_messages": 79,
    "account_message_counts": [56, 23],
    "first_message_date": "2024-04-11",
    "last_message_date": "2024-04-30",
}
TEMPLATE = (
    "WhatsApp export with 2 accounts and 79 messages from 11 April 2024 to 30 April 2024; "
    "kind of writing: Text messages (read from the writing)."
)


def _client(answer: str | Exception, seen: list[dict[str, Any]] | None = None) -> TestClient:
    def fake(facts: dict[str, Any]) -> str:
        if seen is not None:
            seen.append(facts)
        if isinstance(answer, Exception):
            raise answer
        return answer

    return TestClient(create_app(describer=fake))


def _describe(c: TestClient, facts: dict[str, Any] = FACTS) -> Any:
    r = c.post("/v1/describe", json={"facts": facts})
    assert r.status_code == 200, r.text
    return r.json()


def test_good_sentence_is_kept_and_only_facts_reach_the_model() -> None:
    seen: list[dict[str, Any]] = []
    good = "A WhatsApp export of text messages: 2 accounts and 79 messages, 11 to 30 April 2024."
    body = _describe(_client(good, seen))
    assert body == {"sentence": good, "source": "assistant", "rejected_because": []}
    assert seen == [FACTS]  # exactly the facts, nothing added


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        # invented numbers: a total, a duration, a percentage, a number word, a wrong month
        ("A WhatsApp export with 2 accounts and 80 messages.", "number_not_in_facts"),
        ("A WhatsApp export of 79 messages over 19 days.", "number_not_in_facts"),
        ("A WhatsApp export with three accounts and 79 messages.", "number_not_in_facts"),
        ("A WhatsApp export of 79 messages, 1.5 per hour.", "number_not_in_facts"),
        ("A WhatsApp export of 79 messages from March 2024.", "date_not_in_facts"),
        # authorship / likelihood / style language
        ("Both accounts were likely written by the same author.", "claim_language"),
        ("A WhatsApp export where 2 accounts are probably the same person.", "claim_language"),
        ("Dee wrote 56 of the 79 messages.", "claim_language"),
        ("A WhatsApp export of 79 messages in a casual style.", "claim_language"),
        ("A WhatsApp export with a 90% match.", "claim_language"),
        # shape
        ("A WhatsApp export. It has 79 messages.", "not_one_sentence"),
        ("A WhatsApp export with 79 messages", "not_one_sentence"),
        ("A WhatsApp export with 79 messages" + " and more" * 30 + ".", "length_or_lines"),
    ],
)
def test_bad_sentences_fall_back_to_the_template(answer: str, code: str) -> None:
    body = _describe(_client(answer))
    assert body["source"] == "template"
    assert code in body["rejected_because"]
    assert body["sentence"] == TEMPLATE
    assert answer not in body["sentence"]


def test_number_check_accepts_counts_dates_and_words_from_the_facts() -> None:
    f = FileFacts.model_validate(FACTS)
    both = "Two accounts, 56 and 23 messages, from 2024-04-11 to 2024-04-30."
    assert check_sentence(both, f) == []
    assert check_sentence("A WhatsApp file of 79 messages from April 2024.", f) == []
    one = FileFacts.model_validate({**FACTS, "n_messages": 1204, "account_message_counts": [1204]})
    assert check_sentence("A WhatsApp export of 1,204 messages.", one) == []


def test_template_without_dates_and_guessed_kind() -> None:
    f = FileFacts.model_validate(
        {
            **FACTS,
            "n_accounts": 1,
            "n_messages": 1,
            "account_message_counts": [1],
            "kind_of_writing_checked": False,
            "first_message_date": None,
            "last_message_date": None,
        }
    )
    assert template_sentence(f) == (
        "WhatsApp export with 1 account and 1 message; "
        "kind of writing: Text messages (guessed from the format)."
    )


def test_assistant_off_or_failing_is_503_and_names_are_not_accepted() -> None:
    off = TestClient(create_app())
    r = off.post("/v1/describe", json={"facts": FACTS})
    assert r.status_code == 503 and r.json()["code"] == "agent_unavailable"
    down = _client(ConnectionError())
    assert down.post("/v1/describe", json={"facts": FACTS}).status_code == 503
    c = _client("unused.")
    # extra fields (account names, file names, text) are refused, not forwarded
    r = c.post("/v1/describe", json={"facts": {**FACTS, "accounts": ["Dee", "M"]}})
    assert r.status_code == 400
    r = c.post("/v1/describe", json={"facts": {**FACTS, "format": "Dee's <chat>"}})
    assert r.status_code == 400


def test_agent_server_describe_route_with_a_fake_model() -> None:
    """agent/server.py's /describe handler, without loading MLX (fake Extractor)."""
    import json
    import threading
    import urllib.request
    from http.server import ThreadingHTTPServer

    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("agent_server", root / "agent" / "server.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    class Fake:
        name = "fake@0"

        def describe(self, facts: dict[str, Any]) -> str:
            return f"A file with {facts['n_messages']} messages."

        def __call__(self, request: str, files: dict[str, list[str]]) -> dict[str, Any]:
            return {"intent": "unclear"}

    server = ThreadingHTTPServer(("127.0.0.1", 0), mod.make_handler(Fake()))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/describe"
        req = urllib.request.Request(
            url, data=json.dumps({"facts": FACTS}).encode(), headers={"Content-Type": "x"}
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            out = json.loads(resp.read())
        assert out == {"sentence": "A file with 79 messages.", "model": "fake@0"}
    finally:
        server.shutdown()
