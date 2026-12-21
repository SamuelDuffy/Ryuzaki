"""LE01 custody log, LE03 holds, purge and restore, LE04 jobs view. Synthetic only.

Descriptions, parties, locations, hold references and case names use marker strings that must
never reach the audit trail or the logs.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.audit import AuditLog, verify_entries
from ryuzaki_api.settings import Settings

from .conftest import FakeClock, make_chat

CASE_NAME = "Custody case QZX-NAME (synthetic)"
DESC = "Black phone QZX-DESC"
STORE = "Evidence store QZX-PARTY"
EXAMINER = "Examiner QZX-EXAM"
SHELF = "Shelf QZX-LOC 4"
BENCH = "Bench QZX-LOC 1"
HOLD_REF = "Order QZX-HOLDREF 17"
MARKERS = ("QZX-NAME", "QZX-DESC", "QZX-PARTY", "QZX-EXAM", "QZX-LOC", "QZX-HOLDREF")


@pytest.fixture
def cases_dir(tmp_path: Path) -> Path:
    return tmp_path / "store"


@pytest.fixture
def audit(clock: FakeClock) -> AuditLog:
    return AuditLog(clock)


@pytest.fixture
def lc(make_client: Callable[..., TestClient], cases_dir: Path, audit: AuditLog) -> TestClient:
    s = Settings(cases_dir=cases_dir, case_retention_days=30, intake_worker=False)
    return make_client(settings=s, audit=audit)


def _ok(r: Any, code: int = 200) -> dict[str, Any]:
    assert r.status_code == code, r.text
    out: dict[str, Any] = r.json()
    return out


def _case(c: TestClient, **kw: Any) -> str:
    case_id: str = _ok(c.post("/v1/cases", json={"name": CASE_NAME, **kw}), 201)["case_id"]
    chat = make_chat({"Alpha Synth": 6, "Beta Synth": 6})
    _ok(c.post(f"/v1/cases/{case_id}/files", files={"file": ("c.txt", chat, "text/plain")}), 201)
    return case_id


def _register(c: TestClient, case_id: str, base: int = 0, **kw: Any) -> dict[str, Any]:
    body = {
        "base_seq": base,
        "actor_role": "custodian",
        "description": DESC,
        "item_kind": "device",
        "exhibit_ids": ["E1"],
        "to_party": STORE,
        "location": SHELF,
        "condition": "sealed_intact",
        **kw,
    }
    return _ok(c.post(f"/v1/cases/{case_id}/custody/items", json=body), 201)


def _transfer(c: TestClient, case_id: str, log: dict[str, Any], **kw: Any) -> Any:
    body = {
        "base_seq": log["base_seq"],
        "actor_role": "custodian",
        "from_party": STORE,
        "to_party": EXAMINER,
        "location": BENCH,
        "reason": "examination",
        "condition": "sealed_intact",
        **kw,
    }
    return c.post(f"/v1/cases/{case_id}/custody/items/C1/transfers", json=body)


def _no_markers(lc: TestClient, audit: AuditLog, caplog: pytest.LogCaptureFixture) -> None:
    trail = json.dumps(audit.entries())
    for m in MARKERS:
        assert m not in trail and m not in caplog.text, m
    assert not verify_entries(audit.entries())


# -- LE01 ---------------------------------------------------------------------------------------


def test_custody_moves_from_intake_to_return_with_receipts_and_corrections(
    lc: TestClient, audit: AuditLog, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    case_id = _case(lc)
    log = _register(lc, case_id)
    item = log["items"][0]
    assert item["state"]["holder"] == STORE and item["state"]["status"] == "in_custody"
    clock.advance(timedelta(hours=1))
    log = _ok(_transfer(lc, case_id, log))
    st = log["items"][0]["state"]
    assert st["status"] == "awaiting_receipt" and st["pending_transfer_id"] == "K2"
    assert log["n_awaiting_receipt"] == 1
    # The missing acknowledgement is visible across the lab, and blocks the next transfer.
    q = _ok(lc.get("/v1/lab/custody"))
    assert q["n_awaiting_receipt"] == 1 and q["rows"][0]["status"] == "awaiting_receipt"
    r = _transfer(lc, case_id, log, from_party=EXAMINER, to_party=STORE)
    assert (r.status_code, r.json()["code"]) == (409, "receipt_pending")
    # Receipt, then a correction of the receipt: the original stays in the log.
    clock.advance(timedelta(minutes=5))
    log = _ok(
        lc.post(
            f"/v1/cases/{case_id}/custody/items/C1/receipts",
            json={
                "base_seq": log["base_seq"],
                "actor_role": "examiner",
                "acknowledges": "K2",
                "condition": "sealed_intact",
            },
        )
    )
    assert log["items"][0]["state"]["status"] == "in_custody"
    before = [e for e in log["items"][0]["events"]]
    log = _ok(
        lc.post(
            f"/v1/cases/{case_id}/custody/items/C1/corrections",
            json={
                "base_seq": log["base_seq"],
                "actor_role": "examiner",
                "supersedes": "K3",
                "correction_reason": "entry_error",
                "condition": "seal_broken",
            },
        )
    )
    item = log["items"][0]
    assert item["events"][: len(before)] == before  # nothing rewritten
    assert item["superseded"] == ["K3"] and item["state"]["condition"] == "seal_broken"
    assert item["state"]["n_corrections"] == 1 and log["chain_intact"]
    # The wrong "from" party, a stale view and a future time are refused.
    r = _transfer(lc, case_id, log, from_party="Someone else", to_party=STORE)
    assert r.json()["code"] == "from_not_current_holder"
    r = _transfer(lc, case_id, {"base_seq": 1})
    assert (r.status_code, r.json()["code"]) == (409, "custody_conflict")
    r = _transfer(
        lc, case_id, log, from_party=EXAMINER, at=(clock.now + timedelta(days=1)).isoformat()
    )
    assert (r.status_code, r.json()["code"]) == (422, "time_in_future")
    # Return: the item leaves the lab.
    log = _ok(_transfer(lc, case_id, log, from_party=EXAMINER, to_party="Owner", reason="return"))
    assert log["items"][0]["state"]["status"] == "returned"
    hist = [e["event"] for e in _ok(lc.get(f"/v1/cases/{case_id}/history"))["events"]]
    for ev in ("custody_item_registered", "custody_transferred", "custody_received"):
        assert ev in hist
    assert "custody_corrected" in hist
    _no_markers(lc, audit, caplog)


def test_custody_log_file_is_append_only_and_tamper_evident(
    lc: TestClient, cases_dir: Path
) -> None:
    case_id = _case(lc)
    log = _register(lc, case_id)
    log = _ok(_transfer(lc, case_id, log))
    path = cases_dir / case_id / "lab" / "custody.json"
    first = json.loads(path.read_bytes())["events"]
    _ok(
        lc.post(
            f"/v1/cases/{case_id}/custody/items/C1/links",
            json={"base_seq": 2, "actor_role": "custodian", "exhibit_ids": [], "request_ids": []},
        )
    )
    after = json.loads(path.read_bytes())["events"]
    assert after[:2] == first and len(after) == 3
    # Editing a recorded event in place breaks the chain, and the API says so.
    after[1]["location"] = "Somewhere else"
    path.write_text(json.dumps({"events": after}))
    log = _ok(lc.get(f"/v1/cases/{case_id}/custody"))
    assert not log["chain_intact"] and log["chain_problems"]
    assert _ok(lc.get("/v1/lab/custody"))["n_chain_broken"] == 1


def test_custody_links_are_checked_and_filtered_by_exhibit(lc: TestClient) -> None:
    case_id = _case(lc)
    r = lc.post(
        f"/v1/cases/{case_id}/custody/items",
        json={
            "base_seq": 0,
            "actor_role": "custodian",
            "description": DESC,
            "item_kind": "device",
            "exhibit_ids": ["E9"],
            "to_party": STORE,
            "location": SHELF,
            "condition": "unsealed",
        },
    )
    assert (r.status_code, r.json()["code"]) == (422, "unknown_exhibit")
    r = lc.post(
        f"/v1/cases/{case_id}/lab/requests",
        json={"requester": "Unit", "question": "Synthetic question", "exhibit_ids": ["E1"]},
    )
    _ok(r, 201)
    log = _register(lc, case_id, request_ids=["R1"])
    assert log["items"][0]["state"]["request_ids"] == ["R1"]
    log = _register(lc, case_id, base=1, exhibit_ids=[])
    assert len(_ok(lc.get(f"/v1/cases/{case_id}/custody?exhibit=E1"))["items"]) == 1
    assert len(_ok(lc.get(f"/v1/cases/{case_id}/custody"))["items"]) == 2


# -- LE03 ---------------------------------------------------------------------------------------


def _hold(c: TestClient, case_id: str) -> dict[str, Any]:
    base = _ok(c.get(f"/v1/cases/{case_id}/holds"))["base_seq"]
    body = {"base_seq": base, "actor_role": "lab_manager", "basis": "court_order"}
    return _ok(c.post(f"/v1/cases/{case_id}/holds", json={**body, "reference": HOLD_REF}), 201)


def _release(c: TestClient, case_id: str, out: dict[str, Any]) -> dict[str, Any]:
    body = {
        "base_seq": out["base_seq"],
        "actor_role": "lab_manager",
        "release_reason": "proceedings_concluded",
    }
    return _ok(c.post(f"/v1/cases/{case_id}/holds/H1/release", json=body))


def test_hold_blocks_deletion_and_expiry_and_every_refusal_is_recorded(
    lc: TestClient,
    audit: AuditLog,
    clock: FakeClock,
    cases_dir: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    case_id = _case(lc, retention_days=1)
    held = _hold(lc, case_id)
    assert held["n_active"] == 1
    r = lc.delete(f"/v1/cases/{case_id}/files/E1")
    assert (r.status_code, r.json()["code"]) == (409, "legal_hold_active")
    r = lc.delete(f"/v1/cases/{case_id}")
    assert (r.status_code, r.json()["code"]) == (409, "legal_hold_active")
    # Expiry passes: the case is kept, the deferral recorded once.
    clock.advance(timedelta(days=2))
    assert lc.get(f"/v1/cases/{case_id}").status_code == 200
    assert lc.get("/v1/cases").status_code == 200
    out = _ok(lc.get(f"/v1/cases/{case_id}/holds"))
    assert out["expired"] and not out["due_for_purge"] and (cases_dir / case_id).exists()
    assert [e["kind"] for e in out["events"]] == ["hold_placed", "expiry_deferred"]
    # Purge is refused while held.
    scope = _ok(lc.get(f"/v1/cases/{case_id}/purge-scope"))
    assert scope["blocked_by"] == ["H1"]
    r = lc.post(
        f"/v1/cases/{case_id}/purge",
        json={
            "scope_sha256": scope["scope_sha256"],
            "confirm_name": CASE_NAME,
            "purge_reason": "retention_ended",
            "actor_role": "lab_manager",
        },
    )
    assert (r.status_code, r.json()["code"]) == (409, "legal_hold_active")
    kinds = [e["deletion_kind"] for e in audit.entries() if e["event"] == "deletion_blocked"]
    assert kinds == ["exhibit_delete", "case_delete", "purge"]
    # Released: still not deleted by expiry. It waits for an explicit purge.
    out = _release(lc, case_id, out)
    assert out["n_active"] == 0 and out["due_for_purge"]
    clock.advance(timedelta(days=1))
    assert lc.get(f"/v1/cases/{case_id}").status_code == 200
    q = _ok(lc.get("/v1/lab/holds"))
    assert q["n_due_for_purge"] == 1 and q["rows"][0]["case_id"] == case_id
    _no_markers(lc, audit, caplog)


def test_purge_needs_reviewed_scope_and_name_then_restores_with_parity(
    lc: TestClient, audit: AuditLog, cases_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    case_id = _case(lc)
    _register(lc, case_id)
    scope = _ok(lc.get(f"/v1/cases/{case_id}/purge-scope"))
    areas = {a["area"]: a["n_files"] for a in scope["areas"]}
    assert areas["originals"] == 1 and areas["lab_records"] == 1 and scope["n_exhibits"] == 1
    body = {
        "scope_sha256": scope["scope_sha256"],
        "confirm_name": "wrong",
        "purge_reason": "request_withdrawn",
        "actor_role": "lab_manager",
    }
    r = lc.post(f"/v1/cases/{case_id}/purge", json=body)
    assert (r.status_code, r.json()["code"]) == (422, "confirmation_mismatch")
    # A case that changed after the review is not purged.
    _register(lc, case_id, base=1)
    r = lc.post(f"/v1/cases/{case_id}/purge", json={**body, "confirm_name": CASE_NAME})
    assert (r.status_code, r.json()["code"]) == (409, "purge_scope_changed")
    scope = _ok(lc.get(f"/v1/cases/{case_id}/purge-scope"))
    body = {**body, "confirm_name": CASE_NAME, "scope_sha256": scope["scope_sha256"]}
    purged = _ok(lc.post(f"/v1/cases/{case_id}/purge", json=body))
    assert purged["n_files"] >= scope["n_files"]
    assert lc.get(f"/v1/cases/{case_id}").status_code == 404
    assert not (cases_dir / case_id).exists()
    q = _ok(lc.get("/v1/lab/holds"))
    assert [p["case_id"] for p in q["purged"]] == [case_id]
    # A tampered copy is refused and the refusal recorded; restored once it matches again.
    original = cases_dir / "_purged" / case_id / "case" / "files" / "E1.bin"
    data = original.read_bytes()
    original.write_bytes(data + b"x")
    act = {"confirm_name": CASE_NAME, "actor_role": "custodian"}
    r = lc.post(f"/v1/lab/purged/{case_id}/restore", json=act)
    assert (r.status_code, r.json()["code"]) == (409, "restore_parity_failed")
    refused = [e for e in audit.entries() if e["event"] == "case_restore_refused"]
    assert refused and refused[0]["n_changed"] == 1
    original.write_bytes(data)
    _ok(lc.post(f"/v1/lab/purged/{case_id}/restore", json=act))
    assert lc.get(f"/v1/cases/{case_id}").status_code == 200
    assert len(_ok(lc.get(f"/v1/cases/{case_id}/custody"))["items"]) == 2
    kinds = [e["kind"] for e in _ok(lc.get(f"/v1/cases/{case_id}/holds"))["events"]]
    assert kinds == ["purged", "restored"]
    # Purge again and destroy: confirmed by name, recorded first.
    scope = _ok(lc.get(f"/v1/cases/{case_id}/purge-scope"))
    _ok(lc.post(f"/v1/cases/{case_id}/purge", json={**body, "scope_sha256": scope["scope_sha256"]}))
    r = lc.post(f"/v1/lab/purged/{case_id}/destroy", json={**act, "confirm_name": "no"})
    assert r.status_code == 422
    assert lc.post(f"/v1/lab/purged/{case_id}/destroy", json=act).status_code == 204
    assert not (cases_dir / "_purged" / case_id).exists()
    events = [e["event"] for e in audit.entries() if e.get("case_id") == case_id]
    for ev in ("case_purged", "case_restored", "purged_case_destroyed"):
        assert ev in events
    _no_markers(lc, audit, caplog)


def test_unheld_case_still_expires_as_before(
    lc: TestClient, clock: FakeClock, cases_dir: Path
) -> None:
    case_id = _case(lc, retention_days=1)
    clock.advance(timedelta(days=1))
    assert lc.get(f"/v1/cases/{case_id}").status_code == 404
    assert not (cases_dir / case_id).exists()


# -- LE04 ---------------------------------------------------------------------------------------


def test_jobs_lists_intake_batches_and_lab_runs_once(lc: TestClient) -> None:
    case_id = _case(lc)
    data = make_chat({"Alpha Synth": 3, "Beta Synth": 3}).encode()
    item = {"client_name": "x.txt", "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    b1 = _ok(lc.post(f"/v1/cases/{case_id}/intake/batches", json={"items": [item]}), 201)
    b2 = _ok(lc.post(f"/v1/cases/{case_id}/intake/batches", json={"items": [item]}), 201)
    req = _ok(
        lc.post(
            f"/v1/cases/{case_id}/lab/requests",
            json={"requester": "Unit", "question": "Synthetic question"},
        ),
        201,
    )["request"]
    for to, role, extra in (
        ("accepted", "lab_manager", {}),
        ("assigned", "lab_manager", {"assignee": "Examiner"}),
        ("in_progress", "examiner", {}),
    ):
        req = _ok(
            lc.post(
                f"/v1/cases/{case_id}/lab/requests/R1/transitions",
                json={
                    "base_revision": req["revision"],
                    "to_state": to,
                    "actor_role": role,
                    **extra,
                },
            )
        )["request"]
    _ok(
        lc.post(
            f"/v1/cases/{case_id}/lab/requests/R1/runs",
            json={"intake_batch_id": b2["batch_id"], "actor_role": "examiner"},
        ),
        201,
    )
    out = _ok(lc.get("/v1/lab/jobs"))
    assert out["n_total"] == 2
    kinds = {r["job_id"]: (r["kind"], r["run_id"], r["attempts"]) for r in out["rows"]}
    assert kinds[b1["batch_id"]] == ("intake_batch", None, 1)
    assert kinds[b2["batch_id"]] == ("lab_run", "P1", 1)
    assert all(r["status"] == "awaiting_input" and r["finished_at"] is None for r in out["rows"])
    assert out["n_by_status"] == {"awaiting_input": 2}
    assert len(_ok(lc.get("/v1/lab/jobs?limit=1"))["rows"]) == 1
