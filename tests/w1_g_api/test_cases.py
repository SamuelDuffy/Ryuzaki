"""Saved cases (F3): storage, choices, retention, deletion, strict ids, no text in logs.

All text is synthetic. Cases are kept under tmp_path (see conftest `_isolated_cases_dir`).
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog, sha256_hex, verify_entries
from textstyle_api.settings import Settings

from .conftest import FakeClock, make_chat

MARKER = f"zqxcase{uuid.uuid4().hex}"
CHAT = make_chat({"Alpha Synth": 12, "Beta Synth": 8}, words=f"synthetic line {MARKER}")


@pytest.fixture
def cases_dir(tmp_path: Path) -> Path:
    return tmp_path / "store"


@pytest.fixture
def audit(clock: FakeClock) -> AuditLog:
    return AuditLog(clock)


@pytest.fixture
def cc(make_client: Callable[..., TestClient], cases_dir: Path, audit: AuditLog) -> TestClient:
    return make_client(settings=Settings(cases_dir=cases_dir, case_retention_days=30), audit=audit)


def _create(c: TestClient, name: str = "Synthetic case", **kw: Any) -> dict[str, Any]:
    r = c.post("/v1/cases", json={"name": name, **kw})
    assert r.status_code == 201, r.text
    out: dict[str, Any] = r.json()
    return out


def _add(c: TestClient, case_id: str, text: str = CHAT, **data: str) -> Any:
    files = {"file": ("chat.txt", text.encode(), "text/plain")}
    return c.post(f"/v1/cases/{case_id}/files", files=files, data=data)


def test_create_list_get(cc: TestClient) -> None:
    case = _create(cc, retention_days=7)
    assert case["retention_days"] == 7
    assert case["delete_after"].startswith("2026-01-08")
    assert case["files"] == [] and case["notes"] == ""
    assert case["choices"] == {"known": None, "questioned": None}
    listed = cc.get("/v1/cases").json()["cases"]
    assert [c["case_id"] for c in listed] == [case["case_id"]]
    got = cc.get(f"/v1/cases/{case['case_id']}").json()
    assert got["name"] == "Synthetic case"


def test_default_and_max_retention(cc: TestClient) -> None:
    assert _create(cc)["retention_days"] == 30
    r = cc.post("/v1/cases", json={"name": "x", "retention_days": 366})
    assert r.status_code == 422 and r.json()["code"] == "retention_too_long"
    assert cc.post("/v1/cases", json={"name": "x", "retention_days": 0}).status_code == 400
    assert cc.post("/v1/cases", json={"name": ""}).status_code == 400
    assert cc.post("/v1/cases", json={"name": "x", "extra": 1}).status_code == 400


def test_add_file_stores_bytes_and_facts_not_text(cc: TestClient, cases_dir: Path) -> None:
    case_id = _create(cc)["case_id"]
    r = _add(cc, case_id)
    assert r.status_code == 201, r.text
    f = r.json()
    assert f["file_id"] == "E1" and f["filename"] == "chat.txt"
    assert f["preview"]["sha256"] == sha256_hex(CHAT.encode())
    assert {s["speaker"]: s["n_messages"] for s in f["preview"]["speakers"]} == {
        "Alpha Synth": 12,
        "Beta Synth": 8,
    }
    # The bytes are kept as received; the metadata holds facts only, never message text.
    assert (cases_dir / case_id / "files" / "E1.bin").read_bytes() == CHAT.encode()
    meta = (cases_dir / case_id / "case.json").read_text()
    assert MARKER not in meta
    # Next free label, or the client's own; a taken label is refused.
    assert _add(cc, case_id).json()["file_id"] == "E2"
    assert _add(cc, case_id, file_id="E9").json()["file_id"] == "E9"
    dup = _add(cc, case_id, file_id="E9")
    assert dup.status_code == 409
    assert _add(cc, case_id, file_id="E0").status_code == 400
    listed = cc.get(f"/v1/cases/{case_id}/files").json()["files"]
    assert [x["file_id"] for x in listed] == ["E1", "E2", "E9"]
    content = cc.get(f"/v1/cases/{case_id}/files/E1/content")
    assert content.status_code == 200 and content.content == CHAT.encode()
    assert content.headers["cache-control"] == "no-store"


def test_add_file_checks_like_parse_preview(
    make_client: Callable[..., TestClient], cases_dir: Path
) -> None:
    c = make_client(settings=Settings(cases_dir=cases_dir, max_file_bytes=1000, max_case_files=1))
    case_id = _create(c)["case_id"]
    bad_type = c.post(
        f"/v1/cases/{case_id}/files", files={"file": ("x.docx", b"abc", "text/plain")}
    )
    assert bad_type.status_code == 415
    assert _add(c, case_id, text="x" * 1001).status_code == 413
    assert _add(c, case_id, text="not a chat line\n").status_code == 422
    assert not (cases_dir / case_id / "files").exists() or not any(
        (cases_dir / case_id / "files").iterdir()
    )
    assert _add(c, case_id, text=make_chat({"A": 3})).status_code == 201
    full = _add(c, case_id, text=make_chat({"A": 3}))
    assert full.status_code == 409 and full.json()["code"] == "case_full"


def test_update_choices_notes_retention(cc: TestClient, clock: FakeClock) -> None:
    case_id = _create(cc)["case_id"]
    _add(cc, case_id)
    url = f"/v1/cases/{case_id}"
    r = cc.patch(
        url,
        json={
            "known": {"file_id": "E1", "account": "Alpha Synth"},
            "questioned": {"file_id": "E1", "account": "Beta Synth"},
            "notes": f"examiner note {MARKER}",
            "name": "Renamed",
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["choices"]["known"] == {"file_id": "E1", "account": "Alpha Synth"}
    assert body["notes"].endswith(MARKER) and body["name"] == "Renamed"
    # Only sent fields change; null clears a side.
    body = cc.patch(url, json={"questioned": None}).json()
    assert body["choices"]["questioned"] is None and body["choices"]["known"] is not None
    assert body["notes"].endswith(MARKER)
    # Unknown account / file, or both sides the same, are refused without echoing the name.
    r = cc.patch(url, json={"known": {"file_id": "E1", "account": MARKER}})
    assert r.status_code == 422 and MARKER not in r.text
    assert cc.patch(url, json={"known": {"file_id": "E5", "account": "A"}}).status_code == 422
    same = {"file_id": "E1", "account": "Alpha Synth"}
    assert cc.patch(url, json={"questioned": same}).json()["code"] == "same_choice"
    # Retention: counted from creation; one that would already have ended is refused.
    assert (
        cc.patch(url, json={"retention_days": 90}).json()["delete_after"].startswith("2026-04-01")
    )
    clock.advance(timedelta(days=10))
    r = cc.patch(url, json={"retention_days": 5})
    assert r.status_code == 422 and r.json()["code"] == "retention_in_past"


def test_delete_file_clears_choices_and_bytes(cc: TestClient, cases_dir: Path) -> None:
    case_id = _create(cc)["case_id"]
    _add(cc, case_id)
    cc.patch(f"/v1/cases/{case_id}", json={"known": {"file_id": "E1", "account": "Alpha Synth"}})
    assert cc.delete(f"/v1/cases/{case_id}/files/E1").status_code == 204
    assert not (cases_dir / case_id / "files" / "E1.bin").exists()
    got = cc.get(f"/v1/cases/{case_id}").json()
    assert got["files"] == [] and got["choices"]["known"] is None
    assert cc.delete(f"/v1/cases/{case_id}/files/E1").status_code == 404
    assert cc.get(f"/v1/cases/{case_id}/files/E1/content").status_code == 404


def test_delete_case_removes_everything(cc: TestClient, cases_dir: Path) -> None:
    case_id = _create(cc)["case_id"]
    _add(cc, case_id)
    assert cc.delete(f"/v1/cases/{case_id}").status_code == 204
    assert not (cases_dir / case_id).exists()
    assert cc.get(f"/v1/cases/{case_id}").status_code == 404
    assert cc.delete(f"/v1/cases/{case_id}").status_code == 404
    assert cc.get("/v1/cases").json()["cases"] == []


def test_expired_cases_purged_on_access_and_startup(
    make_client: Callable[..., TestClient], cc: TestClient, clock: FakeClock, cases_dir: Path
) -> None:
    short = _create(cc, retention_days=1)["case_id"]
    long = _create(cc, retention_days=5)["case_id"]
    _add(cc, short)
    clock.advance(timedelta(days=1))
    # On access: the deadline has passed, so the case is gone, bytes and all.
    assert cc.get(f"/v1/cases/{short}").status_code == 404
    assert not (cases_dir / short).exists()
    assert [c["case_id"] for c in cc.get("/v1/cases").json()["cases"]] == [long]
    # On startup: a new app over the same directory purges before any request.
    clock.advance(timedelta(days=4))
    make_client(settings=Settings(cases_dir=cases_dir))
    assert not (cases_dir / long).exists()


@pytest.mark.parametrize(
    "path",
    [
        "/v1/cases/..%2F..%2Fetc",
        "/v1/cases/%2E%2E",
        "/v1/cases/ABCDEF0123456789ABCDEF0123456789",
        "/v1/cases/0123456789abcdef0123456789abcdef0",
        "/v1/cases/0123456789abcdef0123456789abcdef/files/..%2Fcase.json/content",
        "/v1/cases/0123456789abcdef0123456789abcdef/files/E1.bin/content",
        "/v1/cases/0123456789abcdef0123456789abcdef/files/e1/content",
    ],
)
def test_ids_are_strict(cc: TestClient, path: str) -> None:
    r = cc.get(path)
    assert r.status_code in (400, 404), r.text
    assert cc.delete(path).status_code in (400, 404, 405)


def test_unknown_case_is_404(cc: TestClient) -> None:
    missing = "0" * 32
    assert cc.get(f"/v1/cases/{missing}").status_code == 404
    assert _add(cc, missing).status_code == 404
    assert cc.patch(f"/v1/cases/{missing}", json={"notes": "x"}).status_code == 404


def test_filename_is_metadata_only(cc: TestClient, cases_dir: Path) -> None:
    case_id = _create(cc)["case_id"]
    files = {"file": ("../../evil.txt", CHAT.encode(), "text/plain")}
    r = cc.post(f"/v1/cases/{case_id}/files", files=files)
    assert r.status_code == 201
    assert sorted(p.name for p in (cases_dir / case_id / "files").iterdir()) == ["E1.bin"]
    assert not (cases_dir.parent / "evil.txt").exists()


def test_audit_trail_has_no_text_or_notes(cc: TestClient, audit: AuditLog) -> None:
    case_id = _create(cc, name=f"case {MARKER}")["case_id"]
    _add(cc, case_id)
    cc.patch(
        f"/v1/cases/{case_id}",
        json={"notes": f"note {MARKER}", "known": {"file_id": "E1", "account": "Alpha Synth"}},
    )
    cc.delete(f"/v1/cases/{case_id}/files/E1")
    cc.delete(f"/v1/cases/{case_id}")
    entries = audit.entries()
    assert [e["event"] for e in entries] == [
        "case_created",
        "case_file_added",
        "note_saved",
        "case_updated",
        "case_file_deleted",
        "case_deleted",
    ]
    assert verify_entries(entries) == []
    dumped = json.dumps(entries)
    assert MARKER not in dumped and "Alpha Synth" not in dumped
    note = entries[2]
    assert note["note_revision"] == 1
    assert note["note_length"] == len(f"note {MARKER}")
    assert note["note_sha256"] == sha256_hex(f"note {MARKER}")
    updated = entries[3]
    # Notes are recorded by `note_saved`, not as a changed field.
    assert updated["changed"] == ["choices"]
    assert updated["known_account_sha256"] == sha256_hex("Alpha Synth")
    assert entries[1]["file_sha256"] == sha256_hex(CHAT.encode())


def test_no_text_in_logs(cc: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    case_id = _create(cc, name=f"case {MARKER}")["case_id"]
    _add(cc, case_id)
    _add(cc, case_id, text=f"unreadable {MARKER}\n")
    cc.patch(f"/v1/cases/{case_id}", json={"notes": f"note {MARKER}"})
    cc.patch(f"/v1/cases/{case_id}", json={"known": {"file_id": "E1", "account": MARKER}})
    cc.get(f"/v1/cases/{case_id}/files/E1/content")
    cc.delete(f"/v1/cases/{case_id}")
    text = caplog.text + "".join(repr(r.__dict__) for r in caplog.records)
    assert "case created" in caplog.text
    assert MARKER not in text and "Alpha Synth" not in text and "chat.txt" not in text


def test_stale_preview_shape_is_read_again(cc: TestClient, cases_dir: Path) -> None:
    case_id = _create(cc)["case_id"]
    _add(cc, case_id)
    meta_path = cases_dir / case_id / "case.json"
    meta = json.loads(meta_path.read_text())
    meta["files"][0]["preview"] = {"format": "txt"}  # an older, incomplete shape
    meta_path.write_text(json.dumps(meta))
    f = cc.get(f"/v1/cases/{case_id}").json()["files"][0]
    assert f["preview"]["n_messages"] == 20
    assert json.loads(meta_path.read_text())["files"][0]["preview"]["n_messages"] == 20


def test_notes_revision_time_and_audit(
    cc: TestClient, audit: AuditLog, clock: FakeClock, cases_dir: Path
) -> None:
    case = _create(cc)
    case_id = case["case_id"]
    assert case["notes_revision"] == 0 and case["notes_saved_at"] is None
    url = f"/v1/cases/{case_id}"
    clock.advance(timedelta(hours=2))
    body = cc.patch(url, json={"notes": f"first {MARKER}"}).json()
    assert body["notes_revision"] == 1
    assert body["notes_saved_at"].startswith("2026-01-01T02:00")
    assert body["notes"] == f"first {MARKER}"
    # Saving the same text again changes nothing and records nothing.
    n = len(audit.entries())
    clock.advance(timedelta(hours=1))
    same = cc.patch(url, json={"notes": f"first {MARKER}"}).json()
    assert same["notes_revision"] == 1 and same["notes_saved_at"] == body["notes_saved_at"]
    assert len(audit.entries()) == n
    # A new text is a new revision; clearing the notes is a save too.
    assert cc.patch(url, json={"notes": "second"}).json()["notes_revision"] == 2
    cleared = cc.patch(url, json={"notes": ""}).json()
    assert cleared["notes_revision"] == 3 and cleared["notes"] == ""
    saves = [e for e in audit.entries() if e["event"] == "note_saved"]
    assert [(e["note_revision"], e["note_length"]) for e in saves] == [
        (1, len(f"first {MARKER}")),
        (2, 6),
        (3, 0),
    ]
    assert saves[1]["note_sha256"] == sha256_hex("second")
    # A notes-only save is not also a case_updated event.
    assert not any(e["event"] == "case_updated" for e in audit.entries())
    assert MARKER not in json.dumps(audit.entries())
    # Kept on disk with the case.
    meta = json.loads((cases_dir / case_id / "case.json").read_text())
    assert meta["notes_revision"] == 3
    # Too long is refused without echoing the text.
    r = cc.patch(url, json={"notes": MARKER * 1000})
    assert r.status_code == 400 and MARKER not in r.text


def test_case_saved_before_note_revisions_still_opens(cc: TestClient, cases_dir: Path) -> None:
    case_id = _create(cc)["case_id"]
    meta_path = cases_dir / case_id / "case.json"
    meta = json.loads(meta_path.read_text())
    meta["notes"] = "older note"
    meta.pop("notes_revision", None)
    meta.pop("notes_saved_at", None)
    meta_path.write_text(json.dumps(meta))
    body = cc.get(f"/v1/cases/{case_id}").json()
    assert body["notes"] == "older note"
    assert body["notes_revision"] == 0 and body["notes_saved_at"] is None
    assert cc.patch(f"/v1/cases/{case_id}", json={"notes": "newer"}).json()["notes_revision"] == 1
