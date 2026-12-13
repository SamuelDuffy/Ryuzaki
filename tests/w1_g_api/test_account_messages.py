"""Message reader: one account's messages a page at a time, with an optional text filter. Shown
to the caller only: never logged or kept, `no-store`, and viewing a saved case's file is
recorded (file, hashed account, how many shown) before any text is returned.

All names and text are synthetic.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings

from .conftest import FakeClock, make_chat

MARKER = f"zqxread{uuid.uuid4().hex}"
NAME = f"Alpha {MARKER}"
CHAT = make_chat({NAME: 30, "Beta Synth": 5}, words=f"synthetic line {MARKER}")


def _read(c: TestClient, text: str, speaker: str | None, **data: str) -> Any:
    files = {"file": ("chat.txt", text.encode(), "text/plain")}
    who = {"speaker": speaker} if speaker is not None else {}
    return c.post("/v1/account-messages", files=files, data={**who, **data})


@pytest.fixture
def audit(clock: FakeClock) -> AuditLog:
    return AuditLog(clock)


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, audit: AuditLog) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=audit)


def test_pages_in_file_order(client: TestClient) -> None:
    r = _read(client, CHAT, NAME, limit="10")
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert (body["n_messages"], body["n_matching"], body["offset"]) == (30, 30, 0)
    assert [m["account_position"] for m in body["messages"]] == list(range(1, 11))
    assert {m["speaker"] for m in body["messages"]} == {NAME}
    body = _read(client, CHAT, NAME, offset="25", limit="10").json()
    assert [m["account_position"] for m in body["messages"]] == [26, 27, 28, 29, 30]
    assert _read(client, CHAT, NAME, offset="40").json()["messages"] == []


def test_query_filters_across_the_whole_account(client: TestClient) -> None:
    body = _read(client, CHAT, NAME, query="LINE " + MARKER.upper() + " 2").json()
    # Messages end with their index: " 2" and " 20" ... " 29" contain "2".
    assert body["n_messages"] == 30
    assert body["n_matching"] == 11
    assert [m["account_position"] for m in body["messages"]][:2] == [3, 21]
    assert _read(client, CHAT, NAME, query="nothing like this").json()["n_matching"] == 0


def test_only_that_account_and_long_messages_cut(client: TestClient) -> None:
    body = _read(client, CHAT, "Beta Synth").json()
    assert body["n_messages"] == 5
    long = make_chat({"Alpha Synth": 1}, words="word " * 1000)
    m = _read(client, long, "Alpha Synth").json()["messages"][0]
    assert len(m["text"]) == 4000 and m["truncated"] is True


def test_whole_chat_has_every_speaker_numbered_in_the_file(client: TestClient) -> None:
    chat = make_chat({"Alpha Synth": 3}, words="alpha") + make_chat({"Beta Synth": 2}, words="beta")
    body = _read(client, chat, None).json()
    assert body["n_messages"] == 5
    got = [(m["index"], m["speaker"], m["account_position"]) for m in body["messages"]]
    assert got == [
        (1, "Alpha Synth", 1),
        (2, "Alpha Synth", 2),
        (3, "Alpha Synth", 3),
        (4, "Beta Synth", 1),
        (5, "Beta Synth", 2),
    ]


def test_start_at_keeps_the_place_across_views(client: TestClient) -> None:
    chat = make_chat({"Alpha Synth": 3}, words="alpha") + make_chat({"Beta Synth": 2}, words="beta")
    # In the account view, Beta's first message is index 4 in the file ...
    beta = _read(client, chat, "Beta Synth").json()["messages"]
    assert beta[0]["index"] == 4
    # ... so the whole chat opened at that index starts there (offset 3).
    body = _read(client, chat, None, start_at="4", limit="2").json()
    assert body["offset"] == 3 and [m["index"] for m in body["messages"]] == [4, 5]
    # And back: the account view at a whole-chat index starts at the next message of the account.
    body = _read(client, chat, "Alpha Synth", start_at="2").json()
    assert [m["account_position"] for m in body["messages"]] == [2, 3]
    assert _read(client, chat, None, start_at="99").json()["messages"] == []


def test_limits_and_unknown_account(client: TestClient) -> None:
    assert _read(client, CHAT, NAME, limit="101").status_code == 400
    assert _read(client, CHAT, NAME, limit="0").status_code == 400
    assert _read(client, CHAT, NAME, offset="-1").status_code == 400
    r = _read(client, CHAT, f"Nobody {MARKER}")
    assert r.status_code == 422 and r.json()["code"] == "speaker_not_found"
    assert MARKER not in r.text


def test_never_logged_or_kept_without_a_case(
    cc: TestClient, audit: AuditLog, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        r = _read(cc, CHAT, NAME, query=MARKER)
        assert r.status_code == 200 and MARKER in r.text
    assert MARKER not in caplog.text
    assert audit.entries() == []
    store = tmp_path / "store"
    assert not store.exists() or not any(store.rglob("*"))


def _case(c: TestClient) -> str:
    case_id: str = c.post("/v1/cases", json={"name": "Synthetic"}).json()["case_id"]
    r = c.post(
        f"/v1/cases/{case_id}/files",
        files={"file": ("c1.txt", CHAT.encode(), "text/plain")},
        data={"file_id": "E1"},
    )
    assert r.status_code == 201, r.text
    return case_id


def test_case_file_viewing_is_recorded_without_text(cc: TestClient, audit: AuditLog) -> None:
    case_id = _case(cc)
    r = _read(cc, CHAT, NAME, limit="12", case_id=case_id, file_id="E1")
    assert r.status_code == 200
    views = [e for e in audit.entries() if e["event"] == "content_viewed"]
    assert len(views) == 1
    assert views[0]["kind"] == "account_messages" and views[0]["n_shown"] == 12
    assert MARKER not in str(audit.entries())
    # An empty page shows nothing, so nothing is recorded.
    _read(cc, CHAT, NAME, offset="99", case_id=case_id, file_id="E1")
    assert len([e for e in audit.entries() if e["event"] == "content_viewed"]) == 1
    history = cc.get(f"/v1/cases/{case_id}/history").json()["events"]
    assert any(h["event"] == "content_viewed" and h["n_shown"] == 12 for h in history)
    # The whole chat is recorded as such, with no account.
    _read(cc, CHAT, None, limit="5", case_id=case_id, file_id="E1")
    chat_view = [e for e in audit.entries() if e["event"] == "content_viewed"][-1]
    assert chat_view["kind"] == "chat_messages" and chat_view["n_shown"] == 5
    assert "account_sha256" not in chat_view


def test_unknown_case_file_or_failed_audit_returns_no_text(
    cc: TestClient, audit: AuditLog, monkeypatch: pytest.MonkeyPatch
) -> None:
    case_id = _case(cc)
    r = _read(cc, CHAT, NAME, case_id="0" * 32, file_id="E1")
    assert r.status_code == 404 and MARKER not in r.text
    r = _read(cc, CHAT, NAME, case_id=case_id, file_id="E9")
    assert r.status_code == 404 and MARKER not in r.text

    def broken(*_: Any, **__: Any) -> dict[str, Any]:
        raise OSError("disk full")

    monkeypatch.setattr(audit, "append", broken)
    r = _read(cc, CHAT, NAME, case_id=case_id, file_id="E1")
    assert r.status_code == 500 and MARKER not in r.text
