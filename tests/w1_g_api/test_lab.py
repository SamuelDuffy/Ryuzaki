"""Lab slice: examination requests, the lab queue, processing runs over the RP02 intake queue,
and retention policy enforced on export and sharing. Synthetic only.

The request's free text (requester, question, assignee) uses marker strings that must never
reach the audit trail or the logs.
"""

from __future__ import annotations

import hashlib
import logging
import threading
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.settings import Settings

from .conftest import FakeClock, make_chat

REQUESTER = "Synthetic Unit QZX-REQ"
QUESTION = "Synthetic question QZX-QUESTION: who wrote the harbour notes?"
ASSIGNEE = "Examiner QZX-ASSIGNEE"
REFERENCE = "Synthetic policy QZX-REF section 4"
MARKERS = ("QZX-REQ", "QZX-QUESTION", "QZX-ASSIGNEE", "QZX-REF")
GOOD_CHAT = make_chat({"Alpha Synth": 6, "Beta Synth": 6}).encode()
BAD_JSON = b'{"messages": [ {"author": '


@pytest.fixture
def audit(clock: FakeClock) -> AuditLog:
    return AuditLog(clock)


@pytest.fixture
def lc(make_client: Callable[..., TestClient], audit: AuditLog) -> TestClient:
    return make_client(settings=Settings(intake_worker=False), audit=audit)


def _case(c: TestClient, name: str = "Lab case (synthetic)", files: int = 1) -> str:
    r = c.post("/v1/cases", json={"name": name})
    assert r.status_code == 201, r.text
    case_id: str = r.json()["case_id"]
    for k in range(files):
        chat = make_chat({"Alpha Synth": 6, "Beta Synth": 6 + k})
        r = c.post(
            f"/v1/cases/{case_id}/files",
            files={"file": (f"chat{k}.txt", chat.encode(), "text/plain")},
        )
        assert r.status_code == 201, r.text
    return case_id


def _submit(c: TestClient, case_id: str, **body: Any) -> dict[str, Any]:
    payload = {"requester": REQUESTER, "question": QUESTION, "exhibit_ids": ["E1"], **body}
    r = c.post(f"/v1/cases/{case_id}/lab/requests", json=payload)
    assert r.status_code == 201, r.text
    out: dict[str, Any] = r.json()
    return out


def _step(c: TestClient, case_id: str, out: dict[str, Any], to: str, role: str, **kw: Any) -> Any:
    req = out["request"]
    return c.post(
        f"/v1/cases/{case_id}/lab/requests/{req['request_id']}/transitions",
        json={"base_revision": req["revision"], "to_state": to, "actor_role": role, **kw},
    )


def _ok(r: Any) -> dict[str, Any]:
    assert r.status_code in (200, 201), r.text
    out: dict[str, Any] = r.json()
    return out


def _to_in_progress(c: TestClient, case_id: str, out: dict[str, Any]) -> dict[str, Any]:
    out = _ok(_step(c, case_id, out, "accepted", "lab_manager"))
    out = _ok(_step(c, case_id, out, "assigned", "lab_manager", assignee=ASSIGNEE))
    return _ok(_step(c, case_id, out, "in_progress", "examiner"))


def _events(audit: AuditLog, case_id: str, prefix: str) -> list[dict[str, Any]]:
    return [
        e for e in audit.entries() if e.get("case_id") == case_id and e["event"].startswith(prefix)
    ]


def _no_markers(audit: AuditLog, caplog: pytest.LogCaptureFixture) -> None:
    trail = "\n".join(str(e) for e in audit.entries())
    logs = caplog.text
    for m in MARKERS:
        assert m not in trail
        assert m not in logs


# -- request lifecycle ------------------------------------------------------------------------


def test_request_lifecycle_records_roles_and_never_the_text(
    lc: TestClient, audit: AuditLog, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    case_id = _case(lc)
    out = _submit(lc, case_id, priority="high", due_date="2026-01-10")
    req = out["request"]
    assert req["request_id"] == "R1"
    assert req["state"] == "submitted"
    assert req["exhibit_ids"] == ["E1"]
    assert req["requester"] == REQUESTER and req["question"] == QUESTION
    assert out["days_until_due"] == 9 and out["overdue"] is False
    assert out["retention"]["current"] is None
    assert out["retention"]["export_outcome"] == "allowed"

    out = _to_in_progress(lc, case_id, out)
    assert out["request"]["assignee"] == ASSIGNEE
    out = _ok(_step(lc, case_id, out, "returned", "examiner"))
    out = _ok(_step(lc, case_id, out, "closed", "lab_manager", reason="completed"))
    req = out["request"]
    assert req["state"] == "closed"
    assert req["revision"] == 6
    steps = [(h["from_state"], h["to_state"], h["actor_role"]) for h in req["history"]]
    assert steps == [
        (None, "submitted", "requester"),
        ("submitted", "accepted", "lab_manager"),
        ("accepted", "assigned", "lab_manager"),
        ("assigned", "in_progress", "examiner"),
        ("in_progress", "returned", "examiner"),
        ("returned", "closed", "lab_manager"),
    ]
    # The request's trail is the audit trail: roles and states, in order.
    trail = [(t["event"], t["actor_role"], t["to_state"]) for t in out["trail"]]
    assert trail[0] == ("lab_request_submitted", "requester", "submitted")
    assert trail[-1] == ("lab_request_transitioned", "lab_manager", "closed")
    assert out["trail"][-1]["reason_code"] == "completed"
    ev = _events(audit, case_id, "lab_request")
    assert ev[0]["question_sha256"] == hashlib.sha256(QUESTION.encode()).hexdigest()
    assigned = next(e for e in ev if e.get("to_state") == "assigned")
    assert assigned["assignee_sha256"] == hashlib.sha256(ASSIGNEE.encode()).hexdigest()
    # The case history shows the events (codes only).
    hist = lc.get(f"/v1/cases/{case_id}/history").json()["events"]
    names = [h["event"] for h in hist]
    assert names.count("lab_request_transitioned") == 5
    assert any(h.get("actor_role") == "examiner" for h in hist)
    _no_markers(audit, caplog)
    # A closed request is not changed any more.
    r = lc.patch(
        f"/v1/cases/{case_id}/lab/requests/R1",
        json={"base_revision": req["revision"], "actor_role": "lab_manager", "priority": "low"},
    )
    assert r.status_code == 409


def test_transition_rules(lc: TestClient) -> None:
    case_id = _case(lc)
    out = _submit(lc, case_id)
    # Not a step of the lifecycle.
    r = _step(lc, case_id, out, "in_progress", "examiner")
    assert r.status_code == 409 and r.json()["code"] == "transition_not_allowed"
    # The wrong role label.
    r = _step(lc, case_id, out, "accepted", "examiner")
    assert r.status_code == 422 and r.json()["code"] == "role_not_allowed"
    # Closing needs a reason, and "completed" only after the results were returned.
    r = _step(lc, case_id, out, "closed", "requester")
    assert r.json()["code"] == "reason_required"
    r = _step(lc, case_id, out, "closed", "requester", reason="completed")
    assert r.json()["code"] == "reason_not_allowed"
    accepted = _ok(_step(lc, case_id, out, "accepted", "lab_manager"))
    # A stale revision is refused.
    r = _step(lc, case_id, out, "assigned", "lab_manager", assignee=ASSIGNEE)
    assert r.status_code == 409 and r.json()["code"] == "lab_request_conflict"
    r = _step(lc, case_id, accepted, "assigned", "lab_manager")
    assert r.json()["code"] == "assignee_required"
    assigned = _ok(_step(lc, case_id, accepted, "assigned", "lab_manager", assignee=ASSIGNEE))
    # Unassign clears the assignee.
    back = _ok(_step(lc, case_id, assigned, "accepted", "lab_manager"))
    assert back["request"]["assignee"] is None
    withdrawn = _ok(_step(lc, case_id, back, "closed", "requester", reason="withdrawn"))
    assert withdrawn["request"]["state"] == "closed"


def test_request_validation_and_update(lc: TestClient, audit: AuditLog) -> None:
    case_id = _case(lc, files=2)
    r = lc.post(
        f"/v1/cases/{case_id}/lab/requests",
        json={"requester": "x", "question": "y", "exhibit_ids": ["E9"]},
    )
    assert r.status_code == 422 and r.json()["code"] == "unknown_exhibit"
    r = lc.post(
        f"/v1/cases/{case_id}/lab/requests",
        json={"requester": "x", "question": "y", "exhibit_ids": ["E1", "E1"]},
    )
    assert r.status_code == 422
    out = _submit(lc, case_id)
    url = f"/v1/cases/{case_id}/lab/requests/R1"
    up = _ok(
        lc.patch(
            url,
            json={
                "base_revision": 1,
                "actor_role": "lab_manager",
                "priority": "urgent",
                "exhibit_ids": ["E1", "E2"],
            },
        )
    )
    assert up["request"]["priority"] == "urgent"
    assert up["request"]["exhibit_ids"] == ["E1", "E2"]
    assert up["request"]["revision"] == 2
    assert out["request"]["revision"] == 1
    ev = _events(audit, case_id, "lab_request_updated")
    assert ev[-1]["changed"] == ["exhibit_ids", "priority"]
    # Stale edit refused.
    r = lc.patch(url, json={"base_revision": 1, "actor_role": "lab_manager", "priority": "low"})
    assert r.status_code == 409
    # Deleting a linked exhibit shows it as missing; the request itself is kept.
    assert lc.delete(f"/v1/cases/{case_id}/files/E2").status_code == 204
    assert _ok(lc.get(url))["missing_exhibits"] == ["E2"]
    assert lc.get(f"/v1/cases/{case_id}/lab/requests/R7").status_code == 404


# -- the queue --------------------------------------------------------------------------------


def test_queue_orders_by_overdue_priority_and_due_date(lc: TestClient, clock: FakeClock) -> None:
    a = _case(lc, "Case A (synthetic)")
    b = _case(lc, "Case B (synthetic)")
    _submit(lc, a, priority="low", due_date="2026-02-01")  # A/R1
    _submit(lc, a, priority="urgent")  # A/R2, no due date
    _submit(lc, b, priority="normal", due_date="2026-01-03")  # B/R1: overdue after the advance
    closed = _submit(lc, b, priority="urgent")  # B/R2: withdrawn
    _ok(_step(lc, b, closed, "closed", "requester", reason="withdrawn"))
    clock.advance(timedelta(days=5))
    q = _ok(lc.get("/v1/lab/queue"))
    order = [(r["case_name"][5], r["request_id"]) for r in q["rows"]]
    assert order == [("B", "R1"), ("A", "R2"), ("A", "R1")]
    assert [r["position"] for r in q["rows"]] == [1, 2, 3]
    assert q["rows"][0]["overdue"] is True and q["rows"][0]["days_until_due"] == -3
    assert q["n_overdue"] == 1
    assert q["n_unassigned"] == 3
    assert q["n_by_state"] == {"submitted": 3, "closed": 1}
    assert q["throughput"]["n_runs"] == 0
    full = _ok(lc.get("/v1/lab/queue?include_closed=true"))
    assert [r["state"] for r in full["rows"]][-1] == "closed"


# -- processing runs --------------------------------------------------------------------------


def _batch(c: TestClient, case_id: str, files: list[tuple[str, bytes]], digest: bool = True) -> str:
    items = [
        {
            "client_name": n,
            "size": len(b),
            **({"sha256": hashlib.sha256(b).hexdigest()} if digest else {}),
        }
        for n, b in files
    ]
    r = c.post(f"/v1/cases/{case_id}/intake/batches", json={"items": items})
    assert r.status_code == 201, r.text
    batch_id: str = r.json()["batch_id"]
    for k, (_, b) in enumerate(files, start=1):
        r = c.put(
            f"/v1/cases/{case_id}/intake/batches/{batch_id}/items/I{k}/content",
            content=b,
            headers={"Content-Type": "application/octet-stream"},
        )
        assert r.status_code == 200, r.text
    return batch_id


def test_processing_run_reuses_intake_with_retry_history(lc: TestClient, audit: AuditLog) -> None:
    case_id = _case(lc)
    out = _submit(lc, case_id)
    batch_id = _batch(lc, case_id, [("more.txt", GOOD_CHAT + b"\n"), ("broken.json", BAD_JSON)])
    runs = f"/v1/cases/{case_id}/lab/requests/R1/runs"
    # Runs belong to a request in progress.
    r = lc.post(runs, json={"intake_batch_id": batch_id})
    assert r.status_code == 409 and r.json()["code"] == "request_not_in_progress"
    _to_in_progress(lc, case_id, out)
    out = _ok(lc.post(runs, json={"intake_batch_id": batch_id, "actor_role": "examiner"}))
    run = out["runs"][0]
    assert run["run"]["run_id"] == "P1"
    assert [i["item_id"] for i in run["run"]["inputs"]] == ["I1", "I2"]
    assert run["status"] == "running"
    assert run["throughput"]["elapsed_seconds"] is None
    # The same batch cannot be a second run.
    r = lc.post(runs, json={"intake_batch_id": batch_id})
    assert r.status_code == 409 and r.json()["code"] == "batch_in_use"

    lc.app.state.intake.run_until_idle()  # type: ignore[attr-defined]
    run = _ok(lc.get(f"/v1/cases/{case_id}/lab/requests/R1"))["runs"][0]
    assert run["status"] == "completed_with_errors"
    t = run["throughput"]
    assert (t["n_inputs"], t["n_committed"], t["n_failed"], t["n_attempts"]) == (2, 1, 1, 1)
    assert t["bytes_committed"] == len(GOOD_CHAT) + 1
    assert t["bytes_declared"] == len(GOOD_CHAT) + 1 + len(BAD_JSON)
    assert t["elapsed_seconds"] is not None
    items = {i["item_id"]: i for i in run["items"]}
    assert items["I1"]["file_id"] == "E2"
    assert items["I2"]["failures"] == ["invalid_json"]

    # Retry: a second attempt over the failed item only; it fails again, and both are kept.
    out = _ok(lc.post(f"{runs}/P1/retry", json={"actor_role": "examiner"}))
    attempts = out["runs"][0]["run"]["attempts"]
    assert [(a["attempt"], a["trigger"], a["item_ids"]) for a in attempts] == [
        (1, "initial", ["I1", "I2"]),
        (2, "retry", ["I2"]),
    ]
    lc.app.state.intake.run_until_idle()  # type: ignore[attr-defined]
    run = _ok(lc.get(f"/v1/cases/{case_id}/lab/requests/R1"))["runs"][0]
    assert {i["item_id"]: i["failures"] for i in run["items"]}["I2"] == [
        "invalid_json",
        "invalid_json",
    ]
    ev = [e["event"] for e in _events(audit, case_id, "lab_run")]
    assert ev == ["lab_run_started", "lab_run_retried"]
    # The lab queue counts it.
    q = _ok(lc.get("/v1/lab/queue"))
    assert q["throughput"]["n_runs"] == 1
    assert q["throughput"]["n_items_committed"] == 1
    assert q["throughput"]["n_retries"] == 1
    assert q["rows"][0]["last_run_status"] == "completed_with_errors"
    # Cancel: the batch is cancelled, the committed exhibit stays.
    out = _ok(lc.post(f"{runs}/P1/cancel", json={}))
    assert out["runs"][0]["status"] == "cancelled"
    assert lc.get(f"/v1/cases/{case_id}/files").status_code == 200
    r = lc.post(f"{runs}/P1/retry", json={})
    assert r.status_code == 409


def test_retry_history_matches_the_item_state_when_the_retry_fails_during_a_read(
    lc: TestClient, audit: AuditLog, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression (main CI, after #86): the intake worker failed the retried item while a read
    was between taking the audit trail and reading the batch. The response showed the item failed
    again, its history with one failure, and the run no longer running, so the page never re-read
    it. A read is now one snapshot: either the retry is still in progress, or both failures show."""
    case_id = _case(lc)
    out = _submit(lc, case_id)
    batch_id = _batch(lc, case_id, [("more.txt", GOOD_CHAT + b"\n"), ("broken.json", BAD_JSON)])
    runs = f"/v1/cases/{case_id}/lab/requests/R1/runs"
    _to_in_progress(lc, case_id, out)
    _ok(lc.post(runs, json={"intake_batch_id": batch_id, "actor_role": "examiner"}))
    intake = lc.app.state.intake  # type: ignore[attr-defined]
    intake.run_until_idle()
    _ok(lc.post(f"{runs}/P1/retry", json={"actor_role": "examiner"}))  # I2 stored, not probed

    # The worker gets to run while the read is taking the audit trail.
    real = audit.entries
    worker: list[threading.Thread] = []

    def entries() -> list[dict[str, Any]]:
        snap = real()
        if not worker:
            worker.append(threading.Thread(target=intake.run_until_idle))
            worker[0].start()
            worker[0].join(timeout=1.0)  # blocks on the store lock when the read holds it
        return snap

    monkeypatch.setattr(audit, "entries", entries)
    run = _ok(lc.get(f"/v1/cases/{case_id}/lab/requests/R1"))["runs"][0]
    worker[0].join(timeout=10)
    assert not worker[0].is_alive()
    i2 = {i["item_id"]: i for i in run["items"]}["I2"]
    if i2["state"] == "failed":
        assert i2["failures"] == ["invalid_json", "invalid_json"]
    else:
        assert run["status"] == "running" and i2["failures"] == ["invalid_json"]

    # Read again once the worker is done: the item failed twice and both are in its history.
    monkeypatch.setattr(audit, "entries", real)
    run = _ok(lc.get(f"/v1/cases/{case_id}/lab/requests/R1"))["runs"][0]
    assert run["status"] == "completed_with_errors"
    assert run["throughput"]["n_attempts"] == 2
    i2 = {i["item_id"]: i for i in run["items"]}["I2"]
    assert (i2["state"], i2["failures"]) == ("failed", ["invalid_json", "invalid_json"])


def test_run_inputs_must_be_declared(lc: TestClient) -> None:
    case_id = _case(lc)
    out = _to_in_progress(lc, case_id, _submit(lc, case_id))
    assert out["request"]["state"] == "in_progress"
    batch_id = _batch(lc, case_id, [("more.txt", GOOD_CHAT)], digest=False)
    r = lc.post(f"/v1/cases/{case_id}/lab/requests/R1/runs", json={"intake_batch_id": batch_id})
    assert r.status_code == 422 and r.json()["code"] == "run_inputs_undeclared"
    r = lc.post(f"/v1/cases/{case_id}/lab/requests/R1/runs", json={"intake_batch_id": "0" * 16})
    assert r.status_code == 404


# -- retention --------------------------------------------------------------------------------


def _declare(c: TestClient, case_id: str, base: int | None = None, **body: Any) -> Any:
    payload = {
        "base_revision": base,
        "basis": "agency_policy",
        "reference": REFERENCE,
        "export_rule": "allow",
        "share_rule": "allow",
        "declared_by_role": "lab_manager",
        **body,
    }
    return c.put(f"/v1/cases/{case_id}/retention", json=payload)


EXPORT_BODY = {"items": [{"kind": "coverage", "scope": {"file_ids": ["E1"]}}]}


def test_retention_refuses_export_and_records_it(
    lc: TestClient, audit: AuditLog, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    case_id = _case(lc)
    url = f"/v1/cases/{case_id}/exports"
    assert lc.post(url, json=EXPORT_BODY).status_code == 200  # no policy: allowed
    pol = _ok(_declare(lc, case_id, export_rule="refuse"))
    assert pol["current"]["revision"] == 1
    assert pol["export_outcome"] == "refused" and pol["share_outcome"] == "allowed"
    r = lc.post(url, json=EXPORT_BODY)
    assert r.status_code == 409 and r.json()["code"] == "retention_refused"
    # The acknowledgement does not lift a refusal.
    assert lc.post(url + "?retention_ack=true", json=EXPORT_BODY).status_code == 409
    exported = _events(audit, case_id, "case_exported")
    assert len(exported) == 1  # only the export made before the policy
    enforced = _events(audit, case_id, "retention_enforced")
    assert [
        (e["retention_action"], e["retention_outcome"], e["retention_rule"]) for e in enforced
    ] == [
        ("export", "refused", "policy_refuses"),
        ("export", "refused", "policy_refuses"),
    ]
    assert enforced[0]["policy_revision"] == 1
    hist = [h["event"] for h in lc.get(f"/v1/cases/{case_id}/history").json()["events"]]
    assert "retention_declared" in hist and "retention_enforced" in hist
    _no_markers(audit, caplog)


def test_retention_warning_needs_acknowledgement(lc: TestClient, audit: AuditLog) -> None:
    case_id = _case(lc)
    _ok(_declare(lc, case_id, export_rule="warn"))
    url = f"/v1/cases/{case_id}/exports"
    r = lc.post(url, json=EXPORT_BODY)
    assert r.status_code == 409 and r.json()["code"] == "retention_ack_required"
    assert not _events(audit, case_id, "case_exported")
    assert lc.post(url + "?retention_ack=true", json=EXPORT_BODY).status_code == 200
    outcomes = [e["retention_outcome"] for e in _events(audit, case_id, "retention_enforced")]
    assert outcomes == ["ack_required", "acknowledged"]
    assert len(_events(audit, case_id, "case_exported")) == 1


def test_retention_on_sharing_and_period_end(lc: TestClient, clock: FakeClock) -> None:
    case_id = _case(lc)
    _ok(_declare(lc, case_id, share_rule="refuse"))
    ref = {
        "case_id": case_id,
        "file_id": "E1",
        "file_sha256": "0" * 64,
        "parse_revision": "0" * 32,
        "locator": {"kind": "whole"},
    }
    r = lc.post(
        f"/v1/cases/{case_id}/exhibit-packages", json={"snapshot_id": "0" * 32, "items": [ref]}
    )
    assert r.status_code == 409 and r.json()["code"] == "retention_refused"
    r = lc.post(f"/v1/cases/{case_id}/redactions/{'0' * 32}/export")
    assert r.status_code == 409 and r.json()["code"] == "retention_refused"
    # Export is allowed under that policy.
    assert lc.post(f"/v1/cases/{case_id}/exports", json=EXPORT_BODY).status_code == 200
    # A stale declaration is refused; a new revision keeps the old one.
    assert _declare(lc, case_id, base=None).status_code == 409
    pol = _ok(_declare(lc, case_id, base=1, retain_until="2026-01-05"))
    assert [p["revision"] for p in pol["revisions"]] == [1, 2]
    assert pol["export_outcome"] == "allowed"
    assert pol["deletion_before_retention_end"] is False
    # Once the declared period has ended, both export and sharing are refused.
    clock.advance(timedelta(days=10))
    pol = _ok(lc.get(f"/v1/cases/{case_id}/retention"))
    assert pol["export_rule_code"] == "retention_period_ended"
    r = lc.post(f"/v1/cases/{case_id}/exports", json=EXPORT_BODY)
    assert r.status_code == 409 and "retention period ended" in r.json()["message"]


def test_queue_withholds_request_text_while_the_case_is_blinded(lc: TestClient) -> None:
    case_id = _case(lc, "Blinded case QZX-CASE", files=2)
    _submit(lc, case_id)
    r = lc.post(
        f"/v1/cases/{case_id}/review-sessions",
        json={
            "stages": [{"label": "One", "file_ids": ["E1"]}, {"label": "Two", "file_ids": ["E2"]}]
        },
    )
    assert r.status_code == 201, r.text
    q = _ok(lc.get("/v1/lab/queue"))
    row = q["rows"][0]
    assert row["blinded"] is True
    assert row["question"] is None and row["requester"] is None
    for m in (*MARKERS, "QZX-CASE"):
        assert m not in str(q)
    # The request routes themselves are closed during the session (ER07 guard).
    r = lc.get(f"/v1/cases/{case_id}/lab/requests/R1")
    assert r.status_code == 409
