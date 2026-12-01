"""Linked accounts in saved cases (F6): stored, validated, cleared with their file, audited as
counts only. All names and text are synthetic."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings

from .conftest import FakeClock, make_chat

MARKER = f"zqxlink{uuid.uuid4().hex}"
CHAT_1 = make_chat({"mothlight": 10, "k_osei": 6})
CHAT_2 = make_chat({"mothlight_": 8, f"Kofi Osei {MARKER}": 6})


@pytest.fixture
def audit(clock: FakeClock) -> AuditLog:
    return AuditLog(clock)


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, audit: AuditLog) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=audit)


def _case_with_two_files(c: TestClient) -> str:
    case_id: str = c.post("/v1/cases", json={"name": "Synthetic"}).json()["case_id"]
    for i, text in enumerate((CHAT_1, CHAT_2), start=1):
        r = c.post(
            f"/v1/cases/{case_id}/files",
            files={"file": (f"c{i}.txt", text.encode(), "text/plain")},
            data={"file_id": f"E{i}"},
        )
        assert r.status_code == 201, r.text
    return case_id


def _link(
    a: tuple[str, str],
    b: tuple[str, str],
    source: str = "examiner",
    basis: str | None = "case_documents",
    note: str | None = None,
) -> dict[str, Any]:
    return {
        "a": {"file_id": a[0], "account": a[1]},
        "b": {"file_id": b[0], "account": b[1]},
        "source": source,
        "basis": basis,
        "basis_note": note,
    }


def test_new_case_has_no_links(cc: TestClient) -> None:
    assert cc.post("/v1/cases", json={"name": "x"}).json()["links"] == []


def test_save_and_read_links(cc: TestClient, tmp_path: Path, audit: AuditLog) -> None:
    case_id = _case_with_two_files(cc)
    links = [
        _link(("E1", "mothlight"), ("E2", "mothlight_"), "suggestion"),
        _link(("E1", "k_osei"), ("E2", f"Kofi Osei {MARKER}")),
    ]
    r = cc.patch(f"/v1/cases/{case_id}", json={"links": links})
    assert r.status_code == 200, r.text
    assert r.json()["links"] == links
    assert cc.get(f"/v1/cases/{case_id}").json()["links"] == links
    # Choices are untouched by a links change, and vice versa.
    r = cc.patch(f"/v1/cases/{case_id}", json={"known": {"file_id": "E1", "account": "mothlight"}})
    assert r.json()["links"] == links
    stored = json.loads((tmp_path / "store" / case_id / "case.json").read_text())
    assert stored["links"] == links
    # Audit: counts only, never the linked names.
    event = next(e for e in audit.entries() if e["event"] == "case_updated")
    assert event["n_links"] == 2 and "links" in event["changed"]
    assert MARKER not in json.dumps(audit.entries())
    # An empty list clears them.
    assert cc.patch(f"/v1/cases/{case_id}", json={"links": []}).json()["links"] == []


@pytest.mark.parametrize(
    ("links", "code"),
    [
        ([_link(("E1", "mothlight"), ("E2", f"nobody {MARKER}"))], "unknown_link"),
        ([_link(("E1", "mothlight"), ("E9", "mothlight_"))], "unknown_link"),
        ([_link(("E1", "mothlight"), ("E1", "mothlight"))], "self_link"),
        ([_link(("E1", "mothlight"), ("E2", "mothlight_"), basis=None)], "link_basis_missing"),
        ([_link(("E1", "mothlight"), ("E2", "mothlight_"), basis="other")], "link_note_missing"),
        (
            [_link(("E1", "mothlight"), ("E2", "mothlight_"), basis="other", note="   ")],
            "link_note_missing",
        ),
        (
            [
                _link(("E1", "mothlight"), ("E2", "mothlight_")),
                _link(("E2", "mothlight_"), ("E1", "mothlight")),
            ],
            "duplicate_link",
        ),
    ],
)
def test_bad_links_are_refused(cc: TestClient, links: list[dict[str, Any]], code: str) -> None:
    case_id = _case_with_two_files(cc)
    r = cc.patch(f"/v1/cases/{case_id}", json={"links": links})
    assert r.status_code == 422 and r.json()["code"] == code
    assert MARKER not in r.text
    assert cc.get(f"/v1/cases/{case_id}").json()["links"] == []


def test_bad_link_shape(cc: TestClient) -> None:
    case_id = _case_with_two_files(cc)
    link = _link(("E1", "mothlight"), ("E2", "mothlight_"), "model")
    assert cc.patch(f"/v1/cases/{case_id}", json={"links": [link]}).status_code == 400


def test_deleting_a_file_drops_its_links(cc: TestClient) -> None:
    case_id = _case_with_two_files(cc)
    links = [
        _link(("E1", "mothlight"), ("E2", "mothlight_")),
        _link(("E1", "k_osei"), ("E1", "mothlight")),
    ]
    cc.patch(f"/v1/cases/{case_id}", json={"links": links})
    assert cc.delete(f"/v1/cases/{case_id}/files/E2").status_code == 204
    assert cc.get(f"/v1/cases/{case_id}").json()["links"] == [links[1]]


def test_case_saved_before_links_existed(cc: TestClient, tmp_path: Path) -> None:
    case_id = _case_with_two_files(cc)
    path = tmp_path / "store" / case_id / "case.json"
    stored = json.loads(path.read_text())
    del stored["links"]
    path.write_text(json.dumps(stored))
    assert cc.get(f"/v1/cases/{case_id}").json()["links"] == []
    assert cc.delete(f"/v1/cases/{case_id}/files/E1").status_code == 204


def test_basis_and_note_are_stored_but_only_the_code_is_audited(
    cc: TestClient, tmp_path: Path, audit: AuditLog
) -> None:
    case_id = _case_with_two_files(cc)
    note = f"  subscriber record for {MARKER}  "
    links = [
        _link(("E1", "mothlight"), ("E2", "mothlight_"), "suggestion", "account_names"),
        _link(("E1", "k_osei"), ("E2", f"Kofi Osei {MARKER}"), "examiner", "other", note),
    ]
    r = cc.patch(f"/v1/cases/{case_id}", json={"links": links})
    assert r.status_code == 200, r.text
    got = r.json()["links"]
    assert [k["basis"] for k in got] == ["account_names", "other"]
    # The note is kept with the case (trimmed): it is the examiner's record.
    assert got[1]["basis_note"] == note.strip() and got[0]["basis_note"] is None
    stored = json.loads((tmp_path / "store" / case_id / "case.json").read_text())
    assert stored["links"][1]["basis_note"] == note.strip()
    linked = [e for e in audit.entries() if e["event"] == "accounts_linked"]
    assert [e["link_basis"] for e in linked] == ["account_names", "other"]
    # The trail gets the basis code only, never the note (it may name people).
    assert MARKER not in json.dumps(audit.entries())
    assert "basis_note" not in json.dumps(audit.entries())
    history = cc.get(f"/v1/cases/{case_id}/history").json()
    assert [e["link_basis"] for e in history["events"] if e["event"] == "accounts_linked"] == [
        "account_names",
        "other",
    ]
    assert MARKER not in json.dumps(history)


def test_a_link_saved_with_a_basis_cannot_lose_it(cc: TestClient) -> None:
    """Review 2026-12-01: re-sending a link that was stored with a basis as `basis: null` used to
    erase the basis silently (only links new to the case needed one)."""
    case_id = _case_with_two_files(cc)
    link = _link(("E1", "mothlight"), ("E2", "mothlight_"), basis="case_documents")
    assert cc.patch(f"/v1/cases/{case_id}", json={"links": [link]}).status_code == 200
    r = cc.patch(f"/v1/cases/{case_id}", json={"links": [{**link, "basis": None}]})
    assert r.status_code == 422 and r.json()["code"] == "link_basis_missing"
    (got,) = cc.get(f"/v1/cases/{case_id}").json()["links"]
    assert got["basis"] == "case_documents"


def test_note_too_long_is_refused(cc: TestClient) -> None:
    case_id = _case_with_two_files(cc)
    link = _link(("E1", "mothlight"), ("E2", "mothlight_"), basis="other", note="x" * 201)
    r = cc.patch(f"/v1/cases/{case_id}", json={"links": [link]})
    assert r.status_code == 400 and "x" * 50 not in r.text


def test_links_saved_before_the_basis_existed_still_load_and_can_be_kept(
    cc: TestClient, tmp_path: Path, audit: AuditLog
) -> None:
    case_id = _case_with_two_files(cc)
    path = tmp_path / "store" / case_id / "case.json"
    stored = json.loads(path.read_text())
    old = {
        "a": {"file_id": "E1", "account": "mothlight"},
        "b": {"file_id": "E2", "account": "mothlight_"},
        "source": "suggestion",
    }
    stored["links"] = [old]
    path.write_text(json.dumps(stored))
    (got,) = cc.get(f"/v1/cases/{case_id}").json()["links"]
    assert got["basis"] is None and got["basis_note"] is None
    # Re-sending the old link without a basis is allowed (it isn't new); a new one is not.
    resent = {**old, "basis": None}
    new = _link(("E1", "k_osei"), ("E2", f"Kofi Osei {MARKER}"), basis=None)
    r = cc.patch(f"/v1/cases/{case_id}", json={"links": [resent]})
    assert r.status_code == 200, r.text
    r = cc.patch(f"/v1/cases/{case_id}", json={"links": [resent, new]})
    assert r.status_code == 422 and r.json()["code"] == "link_basis_missing"
    assert MARKER not in r.text
    # Unlinking an old link records a null basis.
    assert cc.patch(f"/v1/cases/{case_id}", json={"links": []}).status_code == 200
    (u,) = [e for e in audit.entries() if e["event"] == "accounts_unlinked"]
    assert u["link_basis"] is None
