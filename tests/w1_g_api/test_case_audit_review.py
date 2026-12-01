"""Blind-review fixes to the case audit trail: viewing message text from a case file is
recorded (`content_viewed`), each alias link and unlink is recorded with hashed accounts, and a
comparison records which automatic pre-compare checks were shown. Never names or text.

All names and text are synthetic.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog, sha256_hex, verify_entries
from textstyle_api.settings import Settings

from .conftest import FakeClock, comparison_files, make_chat

MARKER = f"zqxview{uuid.uuid4().hex}"
NAME = f"Alpha {MARKER}"
CHAT = make_chat({NAME: 12, "Beta Synth": 48}, words=f"synthetic line {MARKER}")


def _line(k: int, speaker: str, text: str) -> str:
    return f"[2026-01-01 10:00:{k:02d}] {speaker}: {text}"


REMOVED = (
    "\n".join(
        [
            _line(0, NAME, "the soup turned out great"),
            _line(1, "Helper [bot]", f"reminder posted {MARKER} 1"),
            _line(2, "Helper [bot]", f"reminder posted {MARKER} 2"),
            _line(3, "Helper [bot]", f"reminder posted {MARKER} 3"),
            _line(4, "Helper [bot]", f"reminder posted {MARKER} 4"),
            _line(5, NAME, "<Media omitted>"),
            _line(6, NAME, f"> quoted only {MARKER}"),
        ]
    )
    + "\n"
)


@pytest.fixture
def audit(clock: FakeClock) -> AuditLog:
    return AuditLog(clock)


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, audit: AuditLog) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=audit)


def _case(c: TestClient, *texts: str) -> str:
    r = c.post("/v1/cases", json={"name": "Synthetic"})
    case_id: str = r.json()["case_id"]
    for i, text in enumerate(texts, start=1):
        r = c.post(
            f"/v1/cases/{case_id}/files",
            files={"file": (f"c{i}.txt", text.encode(), "text/plain")},
            data={"file_id": f"E{i}"},
        )
        assert r.status_code == 201, r.text
    return case_id


def _post(c: TestClient, path: str, text: str, **data: str) -> Any:
    return c.post(path, files={"file": ("chat.txt", text.encode(), "text/plain")}, data=data)


def _events(audit: AuditLog, name: str) -> list[dict[str, Any]]:
    return [e for e in audit.entries() if e["event"] == name]


# ------------------------------------------------------------------------ content_viewed


def test_account_messages_viewed_from_a_case_are_recorded(
    cc: TestClient, audit: AuditLog, caplog: pytest.LogCaptureFixture
) -> None:
    case_id = _case(cc, CHAT)
    with caplog.at_level(logging.DEBUG):
        r = _post(
            cc, "/v1/account-sample", CHAT, speaker=NAME, n="3", case_id=case_id, file_id="E1"
        )
    assert r.status_code == 200, r.text
    assert MARKER in r.text  # the examiner sees the text...
    (e,) = _events(audit, "content_viewed")
    assert e["kind"] == "account_messages" and e["file_id"] == "E1"
    assert e["n_shown"] == 6  # first 3 and last 3
    assert e["account_sha256"] == sha256_hex(NAME)
    assert e["file_sha256"] == sha256_hex(CHAT.encode())
    assert "reasons" not in e
    # ...but the trail, the history and the logs hold neither the text nor the name.
    assert MARKER not in json.dumps(audit.entries())
    assert MARKER not in caplog.text
    history = cc.get(f"/v1/cases/{case_id}/history").json()
    (h,) = [x for x in history["events"] if x["event"] == "content_viewed"]
    assert h["kind"] == "account_messages" and h["n_shown"] == 6 and h["file_id"] == "E1"
    assert "account_sha256" not in h and MARKER not in json.dumps(history)
    assert verify_entries(audit.entries()) == []


def test_removed_text_viewed_from_a_case_is_recorded(
    cc: TestClient, audit: AuditLog, caplog: pytest.LogCaptureFixture
) -> None:
    case_id = _case(cc, REMOVED)
    with caplog.at_level(logging.DEBUG):
        r = _post(cc, "/v1/removed-sample", REMOVED, n="3", case_id=case_id, file_id="E1")
    assert r.status_code == 200, r.text
    (e,) = _events(audit, "content_viewed")
    assert e["kind"] == "removed_text" and e["file_id"] == "E1"
    # Every example sent counts: 3 of 4 bot messages, 1 media placeholder, 1 quote.
    assert e["reasons"] == ["bot", "quote", "media"]
    assert e["n_shown"] == 5
    assert "account_sha256" not in e  # whole file, no account
    assert MARKER not in json.dumps(audit.entries()) and MARKER not in caplog.text
    # A single account: its name goes in hashed only.
    r = _post(cc, "/v1/removed-sample", REMOVED, speaker=NAME, case_id=case_id, file_id="E1")
    assert r.status_code == 200, r.text
    e = _events(audit, "content_viewed")[-1]
    assert e["account_sha256"] == sha256_hex(NAME) and e["reasons"] == ["quote", "media"]
    assert MARKER not in json.dumps(audit.entries())


def test_without_a_case_nothing_is_recorded(cc: TestClient, audit: AuditLog) -> None:
    assert _post(cc, "/v1/account-sample", CHAT, speaker=NAME).status_code == 200
    assert _post(cc, "/v1/removed-sample", REMOVED).status_code == 200
    assert audit.entries() == []


def test_unknown_case_or_file_returns_no_text(cc: TestClient, audit: AuditLog) -> None:
    case_id = _case(cc, CHAT)
    n = len(audit.entries())
    for path, extra in (("/v1/account-sample", {"speaker": NAME}), ("/v1/removed-sample", {})):
        r = _post(cc, path, CHAT, case_id="0" * 32, file_id="E1", **extra)
        assert r.status_code == 404 and MARKER not in r.text
        r = _post(cc, path, CHAT, case_id=case_id, file_id="E9", **extra)
        assert r.status_code == 404 and MARKER not in r.text
        r = _post(cc, path, CHAT, case_id=case_id, **extra)  # file_id missing
        assert r.status_code == 400 and MARKER not in r.text
    assert len(audit.entries()) == n


def test_failed_audit_write_returns_no_text(
    cc: TestClient, audit: AuditLog, monkeypatch: pytest.MonkeyPatch
) -> None:
    case_id = _case(cc, CHAT)

    def broken(*_: Any, **__: Any) -> dict[str, Any]:
        raise OSError("disk full")

    monkeypatch.setattr(audit, "append", broken)
    r = _post(cc, "/v1/account-sample", CHAT, speaker=NAME, case_id=case_id, file_id="E1")
    assert r.status_code == 500 and MARKER not in r.text


# ------------------------------------------------------------------------ alias links


def _link(a: tuple[str, str], b: tuple[str, str], source: str) -> dict[str, Any]:
    return {
        "a": {"file_id": a[0], "account": a[1]},
        "b": {"file_id": b[0], "account": b[1]},
        "source": source,
        "basis": "account_names" if source == "suggestion" else "case_documents",
    }


def test_each_link_and_unlink_is_recorded_with_hashed_accounts(
    cc: TestClient, audit: AuditLog
) -> None:
    other = make_chat({"Beta Synth": 6, f"Gamma {MARKER}": 6})
    case_id = _case(cc, CHAT, other)
    one = _link(("E1", NAME), ("E2", f"Gamma {MARKER}"), "suggestion")
    two = _link(("E1", "Beta Synth"), ("E2", "Beta Synth"), "examiner")
    assert cc.patch(f"/v1/cases/{case_id}", json={"links": [one]}).status_code == 200
    assert cc.patch(f"/v1/cases/{case_id}", json={"links": [one, two]}).status_code == 200
    assert cc.patch(f"/v1/cases/{case_id}", json={"links": [two]}).status_code == 200
    linked, unlinked = _events(audit, "accounts_linked"), _events(audit, "accounts_unlinked")
    assert [e["link_source"] for e in linked] == ["suggestion", "examiner"]
    assert [e["link_basis"] for e in linked] == ["account_names", "case_documents"]
    assert linked[0]["a_file_id"] == "E1" and linked[0]["b_file_id"] == "E2"
    assert linked[0]["a_account_sha256"] == sha256_hex(NAME)
    assert linked[0]["b_account_sha256"] == sha256_hex(f"Gamma {MARKER}")
    (u,) = unlinked
    assert u["link_source"] == "suggestion" and u["a_account_sha256"] == sha256_hex(NAME)
    # The case_updated event still counts them.
    assert [e["n_links"] for e in _events(audit, "case_updated")] == [1, 2, 1]
    assert MARKER not in json.dumps(audit.entries())
    history = cc.get(f"/v1/cases/{case_id}/history").json()
    kinds = [e["event"] for e in history["events"] if e["event"].startswith("accounts_")]
    assert kinds == ["accounts_linked", "accounts_linked", "accounts_unlinked"]
    bases = [e["link_basis"] for e in history["events"] if e["event"].startswith("accounts_")]
    assert bases == ["account_names", "case_documents", "account_names"]
    assert MARKER not in json.dumps(history)
    assert not any(k.endswith("sha256") and "account" in k for e in history["events"] for k in e)


# ------------------------------------------------------------------------ comparison


def test_comparison_records_the_checks_shown(cc: TestClient, audit: AuditLog) -> None:
    case_id = _case(cc, CHAT)
    data = {
        "speaker_a": NAME,
        "speaker_b": "Beta Synth",
        "case_id": case_id,
        "review_warning_ids": json.dumps(["same_file", "small_side"]),
        "review_phrasing": "assistant",
    }
    r = cc.post("/v1/comparisons", files=comparison_files(CHAT, CHAT), data=data)
    assert r.status_code == 201, r.text
    (created,) = _events(audit, "comparison_created")
    assert created["review_warning_ids"] == ["same_file", "small_side"]
    assert created["review_phrasing"] == "assistant"
    (started,) = _events(audit, "comparison_started")
    assert started["warning_ids"] == ["same_file", "small_side"]
    report = cc.get(f"/v1/comparisons/{r.json()['job_id']}/report").json()
    assert report["evidence"]["review_warning_ids"] == ["same_file", "small_side"]
    assert report["evidence"]["review_phrasing"] == "assistant"
    history = cc.get(f"/v1/cases/{case_id}/history").json()
    (h,) = [e for e in history["events"] if e["event"] == "comparison_started"]
    assert h["warning_ids"] == ["same_file", "small_side"] and h["review_phrasing"] == "assistant"


def test_comparison_with_no_checks_fired_or_not_run(cc: TestClient, audit: AuditLog) -> None:
    base = {"speaker_a": NAME, "speaker_b": "Beta Synth"}
    files = comparison_files(CHAT, CHAT)
    r = cc.post("/v1/comparisons", files=files, data={**base, "review_warning_ids": "[]"})
    assert r.status_code == 201, r.text
    assert _events(audit, "comparison_created")[-1]["review_warning_ids"] == []
    # Not sent = the checks didn't run: nothing recorded, phrasing ignored.
    r = cc.post("/v1/comparisons", files=files, data={**base, "review_phrasing": "assistant"})
    assert r.status_code == 201, r.text
    last = _events(audit, "comparison_created")[-1]
    assert "review_warning_ids" not in last and "review_phrasing" not in last
    # Unknown ids are refused without echoing them.
    bad = json.dumps([f"made_up_{MARKER}"])
    r = cc.post("/v1/comparisons", files=files, data={**base, "review_warning_ids": bad})
    assert r.status_code == 400 and MARKER not in r.text
