"""Account preview (F6): a capped sample of one account's messages, never logged or cached.

All text is synthetic.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings

from .conftest import FakeClock, make_chat

MARKER = f"zqxpeek{uuid.uuid4().hex}"


def _sample(c: TestClient, text: str, speaker: str, **data: str) -> httpx.Response:
    files = {"file": ("chat.txt", text.encode(), "text/plain")}
    r: httpx.Response = c.post("/v1/account-sample", files=files, data={"speaker": speaker, **data})
    return r


def test_first_and_last_messages_of_one_account(client: TestClient) -> None:
    chat = make_chat({"Alpha Synth": 12, "Beta Synth": 3}, words=f"synthetic line {MARKER}")
    r = _sample(client, chat, "Alpha Synth", n="3")
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["n_messages"] == 12
    assert [m["position"] for m in body["first"]] == [1, 2, 3]
    assert [m["position"] for m in body["last"]] == [10, 11, 12]
    assert body["first"][0]["text"].endswith(" 0") and MARKER in body["first"][0]["text"]
    assert body["last"][-1]["text"].endswith(" 11")
    assert body["first"][0]["timestamp_utc"].startswith("2026-01-01T10:00:00")
    assert body["first"][0]["truncated"] is False


def test_only_that_account(client: TestClient) -> None:
    chat = make_chat({"Alpha Synth": 4}, words="alpha words") + make_chat(
        {"Beta Synth": 4}, words="beta words"
    )
    body = _sample(client, chat, "Beta Synth").json()
    assert body["n_messages"] == 4
    assert all(m["text"].startswith("beta words") for m in body["first"] + body["last"])


def test_small_account_has_no_overlap(client: TestClient) -> None:
    body = _sample(client, make_chat({"Alpha Synth": 3}), "Alpha Synth", n="5").json()
    assert body["n_messages"] == 3
    assert [m["position"] for m in body["first"]] == [1, 2, 3]
    assert body["last"] == []
    body = _sample(client, make_chat({"Alpha Synth": 7}), "Alpha Synth", n="5").json()
    assert [m["position"] for m in body["last"]] == [6, 7]


def test_default_and_cap(client: TestClient) -> None:
    body = _sample(client, make_chat({"Alpha Synth": 40}), "Alpha Synth").json()
    assert len(body["first"]) == 5 and len(body["last"]) == 5
    assert _sample(client, make_chat({"Alpha Synth": 4}), "Alpha Synth", n="11").status_code == 400
    assert _sample(client, make_chat({"Alpha Synth": 4}), "Alpha Synth", n="0").status_code == 400


def test_long_messages_are_cut(client: TestClient) -> None:
    chat = make_chat({"Alpha Synth": 2}, words="word " * 300)
    m = _sample(client, chat, "Alpha Synth").json()["first"][0]
    assert len(m["text"]) == 500 and m["truncated"] is True


def test_unknown_account_and_bad_file(client: TestClient) -> None:
    r = _sample(client, make_chat({"Alpha Synth": 4}), f"Nobody {MARKER}")
    assert r.status_code == 422 and r.json()["code"] == "speaker_not_found"
    assert MARKER not in r.text
    files = {"file": ("chat.pdf", b"x", "application/pdf")}
    r = client.post("/v1/account-sample", files=files, data={"speaker": "A"})
    assert r.status_code == 415


def test_never_logged_stored_or_audited(
    make_client: Callable[..., TestClient],
    clock: FakeClock,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    audit = AuditLog(clock)
    cases_dir = tmp_path / "store"
    c = make_client(settings=Settings(cases_dir=cases_dir), audit=audit)
    chat = make_chat({"Alpha Synth": 6}, words=f"synthetic line {MARKER}")
    with caplog.at_level(logging.DEBUG):
        r = _sample(c, chat, "Alpha Synth")
        assert r.status_code == 200 and MARKER in r.text
        _sample(c, chat, "Missing Synth")
    assert MARKER not in caplog.text and "Alpha Synth" not in caplog.text
    assert audit.entries() == []
    assert not cases_dir.exists() or not any(cases_dir.rglob("*"))
