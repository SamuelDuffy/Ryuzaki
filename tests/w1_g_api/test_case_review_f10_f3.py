"""Blind review of tags (F10), case notes (F3) and pooling (F6b), 2026-12-01: fixes.

- A write never undoes a change saved by another request since the case was read (adding a file
  awaits parsing between its read and its write).
- Notes saved from a stale tab are refused (409 notes_conflict) instead of overwriting newer
  notes; the text is never echoed or audited.
- Tags with text-direction controls are refused.

All text is synthetic. Cases are kept under tmp_path (see conftest `_isolated_cases_dir`).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.cases import CaseStore
from textstyle_api.settings import Settings

from .conftest import FakeClock, make_chat

CHAT = make_chat({"Alpha Synth": 12, "Beta Synth": 8})
NOTE = "zqxnote synthetic examiner notes"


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


def test_a_stale_copy_never_undoes_a_newer_save(
    cc: TestClient, cases_dir: Path, clock: FakeClock, audit: AuditLog
) -> None:
    case_id = _case_with_file(cc)
    store = CaseStore(cases_dir, clock, audit)
    # Request 1 reads the case, then awaits (parsing a new file) ...
    stale = store.get(case_id)
    assert stale is not None
    # ... while request 2 tags E1 and saves notes.
    fresh = store.get(case_id)
    assert fresh is not None
    store.set_tags(fresh, "E1", ["seized phone"])
    store.update(store.get(case_id) or {}, {"notes": NOTE})
    # Request 1 now writes from its stale copy: the newer tags and notes are kept.
    store.add_file(stale, "E2", "other.txt", CHAT.encode(), fresh["files"][0]["preview"])
    meta = json.loads((cases_dir / case_id / "case.json").read_text())
    assert [f["file_id"] for f in meta["files"]] == ["E1", "E2"]
    assert meta["files"][0]["tags"] == ["seized phone"]
    assert meta["notes"] == NOTE and meta["notes_revision"] == 1
    # The caller's copy is the current case afterwards.
    assert stale["notes"] == NOTE
    # A stale tag write keeps the file added since, and a stale update keeps the tags.
    stale2 = json.loads((cases_dir / case_id / "case.json").read_text())
    stale2["files"] = stale2["files"][:1]
    store.set_tags(stale2, "E1", ["seized phone", "disputed"])
    store.update(stale, {"links": []})
    meta = json.loads((cases_dir / case_id / "case.json").read_text())
    assert [f["file_id"] for f in meta["files"]] == ["E1", "E2"]
    assert meta["files"][0]["tags"] == ["seized phone", "disputed"]


def test_adding_a_label_taken_meanwhile_is_refused(
    cases_dir: Path, clock: FakeClock, audit: AuditLog, cc: TestClient
) -> None:
    case_id = _case_with_file(cc)
    store = CaseStore(cases_dir, clock, audit)
    stale = store.get(case_id)
    assert stale is not None
    preview = stale["files"][0]["preview"]
    store.add_file(store.get(case_id) or {}, "E2", "a.txt", CHAT.encode(), preview)
    with pytest.raises(FileExistsError):
        store.add_file(stale, "E2", "b.txt", CHAT.encode(), preview)
    meta = json.loads((cases_dir / case_id / "case.json").read_text())
    assert [f["filename"] for f in meta["files"]] == ["chat.txt", "a.txt"]


def test_notes_from_a_stale_tab_are_refused_not_overwritten(
    cc: TestClient, audit: AuditLog
) -> None:
    case_id = _case_with_file(cc)
    url = f"/v1/cases/{case_id}"
    # Tab A and tab B both opened the case at revision 0. Tab B saves first.
    r = cc.patch(url, json={"notes": "tab B synthetic", "notes_base_revision": 0})
    assert r.status_code == 200 and r.json()["notes_revision"] == 1
    n_events = len(audit.entries())
    r = cc.patch(url, json={"notes": NOTE, "notes_base_revision": 0})
    assert r.status_code == 409 and r.json()["code"] == "notes_conflict"
    assert NOTE not in r.text and "tab B" not in r.text
    after = cc.get(url).json()
    assert after["notes"] == "tab B synthetic" and after["notes_revision"] == 1
    assert len(audit.entries()) == n_events  # nothing recorded
    # From the current revision it saves.
    r = cc.patch(url, json={"notes": NOTE, "notes_base_revision": 1})
    assert r.status_code == 200 and r.json()["notes_revision"] == 2
    # Without a base revision: last write wins, as before.
    assert cc.patch(url, json={"notes": "plain"}).status_code == 200
    # The same text as stored is not a conflict (nothing to save).
    assert cc.patch(url, json={"notes": "plain", "notes_base_revision": 0}).status_code == 200
    assert cc.patch(url, json={"notes_base_revision": -1}).status_code == 400


@pytest.mark.parametrize("bad", ["abc‮def", "a⁦b", "x‏y", "c\x85d"])
def test_tags_with_direction_controls_are_refused(cc: TestClient, bad: str) -> None:
    case_id = _case_with_file(cc)
    r = cc.put(f"/v1/cases/{case_id}/files/E1/tags", json={"tags": [bad]})
    assert r.status_code == 422 and r.json()["code"] == "invalid_tag"
    assert bad not in r.text
