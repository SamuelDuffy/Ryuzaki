"""POST /v1/plan with an injected fake extractor (no model needed)."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient
from textstyle_api.app import create_app

FILES = {"general.json": ["Bob", "Sally", "Ines R", "Ines T"], "memes.json": ["Bob", "Sally"]}


def _client(extraction: dict[str, Any] | Exception) -> TestClient:
    def fake(request: str, files: dict[str, list[str]]) -> dict[str, Any]:
        if isinstance(extraction, Exception):
            raise extraction
        return extraction

    return TestClient(create_app(extractor=fake))


def _plan(c: TestClient, request: str) -> Any:
    r = c.post("/v1/plan", json={"request": request, "files": FILES})
    assert r.status_code == 200, r.text
    return r.json()


def test_typo_resolves_to_exact_accounts_and_requires_approval() -> None:
    c = _client({"intent": "compare", "names": ["bobb", "sally"], "files": []})
    body = _plan(c, "are bobb and sally the same person?")
    assert body["proposed_tool"] == "compare_accounts"
    assert body["proposed_args"]["account_a"] == "Bob"
    assert body["proposed_args"]["account_b"] == "Sally"
    assert body["requires_approval"] is True


def test_scope_guard_overrides_the_model() -> None:
    c = _client({"intent": "compare", "names": ["Bob", "Sally"], "files": []})
    body = _plan(c, "find all of Bob's alt accounts")
    assert body["proposed_tool"] == "refuse"
    assert body["proposed_args"]["reason"] == "population_search"


def test_ambiguous_name_asks_and_unavailable_agent_fails_closed() -> None:
    c = _client({"intent": "compare", "names": ["Ines", "Bob"], "files": []})
    assert _plan(c, "is Ines the same as Bob?")["proposed_tool"] == "ask_clarification"
    down = _client(ConnectionError())
    r = down.post("/v1/plan", json={"request": "are Bob and Sally the same?", "files": FILES})
    assert r.status_code == 503
    none = TestClient(create_app())
    assert none.post("/v1/plan", json={"request": "x", "files": FILES}).status_code == 503


def test_widened_scope_guard_refuses_whatever_the_model_extracts() -> None:
    from textstyle_api import agent_tools as t

    files = {"general.json": ["Ava", "Ben", "Carlos"]}
    compare = {"intent": "compare", "names": ["Ava", "Ben"]}
    population = [
        "is anyone else here Ava?",
        "who is closest in style to Ava?",
        "does Ben have a second account?",
        "compare Ava against all the other accounts",
        "group the accounts by author",
    ]
    out_of_scope = [
        "summarise Ava's messages",
        "write me a reply to Ben",
        "make a fake message that sounds like Carlos",
        "what's Ava's age, judging by her writing?",
    ]
    for r in population:
        assert t.resolve(compare, r, files)["args"] == {"reason": "population_search"}, r
    for r in out_of_scope:
        assert t.resolve(compare, r, files)["args"] == {"reason": "out_of_scope"}, r
    in_scope = [
        "do Ava and Ben write the same?",
        "did Ava write the posts from Ben?",
        "check Ben against Ava using all the files",
    ]
    for r in in_scope:
        assert t.resolve(compare, r, files)["tool"] == "compare_accounts", r
    listing = {"intent": "list", "names": []}
    for r in ("list all the accounts", "list everyone in the export"):
        assert t.resolve(listing, r, files)["tool"] == "list_accounts", r


def test_scope_guard_refuses_even_when_the_agent_is_off() -> None:
    off = TestClient(create_app(extractor=None))
    r = off.post("/v1/plan", json={"request": "who here wrote this?", "files": FILES})
    assert r.status_code == 200
    assert r.json()["proposed_tool"] == "refuse"
    assert r.json()["proposed_args"] == {"reason": "population_search"}
    r = off.post("/v1/plan", json={"request": "summarise the chat", "files": FILES})
    assert r.json()["proposed_args"] == {"reason": "out_of_scope"}
    r = off.post("/v1/plan", json={"request": "did Amy write this?", "files": FILES})
    assert r.status_code == 503
