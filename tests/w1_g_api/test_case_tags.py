"""Examiner tags on case files (F10): stored with the case, audited as hashes, never scored.

All text is synthetic. Cases are kept under tmp_path (see conftest `_isolated_cases_dir`).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog, sha256_hex, verify_entries
from textstyle_api.settings import Settings

from .conftest import FakeClock, make_chat

CHAT = make_chat({"Alpha Synth": 12, "Beta Synth": 8})
TAG = "zqxtag synthetic phone"


@pytest.fixture
def cases_dir(tmp_path: Path) -> Path:
    return tmp_path / "store"


@pytest.fixture
def audit(clock: FakeClock) -> AuditLog:
    return AuditLog(clock)


@pytest.fixture
def cc(make_client: Callable[..., TestClient], cases_dir: Path, audit: AuditLog) -> TestClient:
    return make_client(settings=Settings(cases_dir=cases_dir), audit=audit)


def _case_with_file(c: TestClient) -> str:
    case_id: str = c.post("/v1/cases", json={"name": "Synthetic"}).json()["case_id"]
    files = {"file": ("chat.txt", CHAT.encode(), "text/plain")}
    assert c.post(f"/v1/cases/{case_id}/files", files=files).status_code == 201
    return case_id


def _put(c: TestClient, case_id: str, tags: list[str], file_id: str = "E1") -> Any:
    return c.put(f"/v1/cases/{case_id}/files/{file_id}/tags", json={"tags": tags})


def test_tags_default_empty_and_are_stored(cc: TestClient, cases_dir: Path) -> None:
    case_id = _case_with_file(cc)
    assert cc.get(f"/v1/cases/{case_id}").json()["files"][0]["tags"] == []
    r = _put(cc, case_id, ["  seized   phone ", "Disputed", "disputed", ""])
    assert r.status_code == 200, r.text
    # Trimmed, spaces collapsed, empty and repeated (ignoring case) dropped, order kept.
    assert r.json()["tags"] == ["seized phone", "Disputed"]
    assert cc.get(f"/v1/cases/{case_id}").json()["files"][0]["tags"] == ["seized phone", "Disputed"]
    assert cc.get(f"/v1/cases/{case_id}/files").json()["files"][0]["tags"] == [
        "seized phone",
        "Disputed",
    ]
    meta = json.loads((cases_dir / case_id / "case.json").read_text())
    assert meta["files"][0]["tags"] == ["seized phone", "Disputed"]


def test_tag_limits_and_errors_do_not_echo(cc: TestClient) -> None:
    case_id = _case_with_file(cc)
    long = "x" * 41
    r = _put(cc, case_id, [long])
    assert r.status_code == 422 and r.json()["code"] == "tag_too_long"
    assert long not in r.text
    r = _put(cc, case_id, [f"t{i}" for i in range(13)])
    assert r.status_code == 422 and r.json()["code"] == "too_many_tags"
    r = _put(cc, case_id, ["bad\x00tag"])
    assert r.status_code == 422 and r.json()["code"] == "invalid_tag"
    assert _put(cc, case_id, ["x" * 40]).status_code == 200
    assert cc.put(f"/v1/cases/{case_id}/files/E1/tags", json={"tags": "x"}).status_code == 400
    assert cc.put(f"/v1/cases/{case_id}/files/E1/tags", json={}).status_code == 400
    assert _put(cc, case_id, ["a"], file_id="E9").status_code == 404
    assert _put(cc, "0" * 32, ["a"]).status_code == 404
    assert _put(cc, case_id, ["a"], file_id="..").status_code in (400, 404)


def test_tag_changes_audited_as_hashes(cc: TestClient, audit: AuditLog) -> None:
    case_id = _case_with_file(cc)
    _put(cc, case_id, [TAG, "work email"])
    _put(cc, case_id, ["WORK EMAIL"])  # only the case changes: one untag, nothing new tagged
    _put(cc, case_id, ["WORK EMAIL"])  # no change, no event
    entries = audit.entries()
    tag_events = [e for e in entries if e["event"] in ("file_tagged", "file_untagged")]
    assert [(e["event"], e["tag_sha256"]) for e in tag_events] == [
        ("file_tagged", sha256_hex(TAG)),
        ("file_tagged", sha256_hex("work email")),
        ("file_untagged", sha256_hex(TAG)),
    ]
    assert all(e["file_id"] == "E1" and e["case_id"] == case_id for e in tag_events)
    assert verify_entries(entries) == []
    # The tag text itself is kept in the case only, never in the trail.
    assert "zqxtag" not in json.dumps(entries)
    history = cc.get(f"/v1/cases/{case_id}/history").json()["events"]
    shown = [e for e in history if e["event"] in ("file_tagged", "file_untagged")]
    assert len(shown) == 3 and "zqxtag" not in json.dumps(history)
    assert cc.get(f"/v1/cases/{case_id}").json()["files"][0]["tags"] == ["WORK EMAIL"]


def test_deleting_file_drops_its_tags(cc: TestClient, cases_dir: Path) -> None:
    case_id = _case_with_file(cc)
    _put(cc, case_id, [TAG])
    assert cc.delete(f"/v1/cases/{case_id}/files/E1").status_code == 204
    assert "zqxtag" not in (cases_dir / case_id / "case.json").read_text()


def test_tags_not_in_logs(cc: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    case_id = _case_with_file(cc)
    _put(cc, case_id, [TAG])
    _put(cc, case_id, ["x" * 41 + "zqxtag"])
    text = caplog.text + "".join(repr(r.__dict__) for r in caplog.records)
    assert "case file tags set" in caplog.text
    assert "zqxtag" not in text


def test_audit_failure_keeps_old_tags(
    cc: TestClient, audit: AuditLog, monkeypatch: pytest.MonkeyPatch
) -> None:
    case_id = _case_with_file(cc)
    _put(cc, case_id, ["kept"])

    def fail(*_: Any, **__: Any) -> dict[str, Any]:
        raise OSError("disk full")

    monkeypatch.setattr(audit, "append", fail)
    r = _put(cc, case_id, ["new"])
    assert r.status_code == 500
    monkeypatch.undo()
    assert cc.get(f"/v1/cases/{case_id}").json()["files"][0]["tags"] == ["kept"]


def test_cors_allows_put_for_tags(cc: TestClient) -> None:
    r = cc.options(
        "/v1/cases/" + "0" * 32 + "/files/E1/tags",
        headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "PUT"},
    )
    assert r.status_code == 200 and "PUT" in r.headers["access-control-allow-methods"]
