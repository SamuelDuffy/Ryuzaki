"""Gap 9: approved job specs run by the local CLI, idempotency keys, approval bound to the
scoped request and invalidated by a source change, retry and resume with one committed output,
and the lab throughput summary with provenance. Synthetic only.

Source file names carry a marker that must never reach the audit trail or the logs.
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
from ryuzaki_api import job_specs as job_specs_module
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.jobs_cli import Api, default_key, main
from ryuzaki_api.settings import Settings

from .conftest import FakeClock, make_chat

MARK = "QZX-SRC"
BAD_JSON = b'{"messages": [ {"author": '


@pytest.fixture
def audit(clock: FakeClock) -> AuditLog:
    return AuditLog(clock)


@pytest.fixture
def jc(make_client: Callable[..., TestClient], audit: AuditLog) -> TestClient:
    return make_client(settings=Settings(intake_worker=False), audit=audit)


def _ok(r: Any) -> dict[str, Any]:
    assert r.status_code in (200, 201), r.text
    out: dict[str, Any] = r.json()
    return out


def _case_in_progress(c: TestClient) -> str:
    case_id: str = _ok(c.post("/v1/cases", json={"name": "Jobs case (synthetic)"}))["case_id"]
    out = _ok(
        c.post(
            f"/v1/cases/{case_id}/lab/requests",
            json={"requester": "Synthetic unit", "question": "Synthetic question"},
        )
    )
    for to, role, kw in (
        ("accepted", "lab_manager", {}),
        ("assigned", "lab_manager", {"assignee": "Examiner Synth"}),
        ("in_progress", "examiner", {}),
    ):
        req = out["request"]
        out = _ok(
            c.post(
                f"/v1/cases/{case_id}/lab/requests/R1/transitions",
                json={"base_revision": req["revision"], "to_state": to, "actor_role": role, **kw},
            )
        )
    return case_id


def _folder(base: Path, files: dict[str, bytes]) -> Path:
    d = base / "sources"
    d.mkdir(parents=True)
    for name, data in files.items():
        (d / name).write_bytes(data)
    return d


def _files() -> dict[str, bytes]:
    return {
        f"a-{MARK}.txt": make_chat({"Alpha Synth": 6, "Beta Synth": 7}).encode(),
        f"b-{MARK}.txt": make_chat({"Alpha Synth": 8, "Beta Synth": 9}).encode(),
    }


def _api(c: TestClient) -> Api:
    def call(
        method: str, path: str, body: dict[str, Any] | None = None, content: bytes | None = None
    ) -> tuple[int, dict[str, Any]]:
        if content is not None:
            r = c.request(
                method, path, content=content, headers={"Content-Type": "application/octet-stream"}
            )
        else:
            r = c.request(method, path, json=body)
        return r.status_code, r.json()

    return call


def _cli(
    c: TestClient, capsys: pytest.CaptureFixture[str], *argv: str, api: Api | None = None
) -> tuple[int, dict[str, Any]]:
    code = main(list(argv), api=api or _api(c))
    out: dict[str, Any] = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    return code, out


def _submit_and_approve(
    c: TestClient, capsys: pytest.CaptureFixture[str], case_id: str, folder: Path
) -> dict[str, Any]:
    code, spec = _cli(c, capsys, "submit", "--case", case_id, "--request", "R1", str(folder))
    assert code == 0 and spec["approval_state"] == "awaiting_approval"
    code, out = _cli(
        c,
        capsys,
        "approve",
        "--case",
        case_id,
        "--spec",
        spec["spec_id"],
        "--digest",
        spec["scope_digest"],
    )
    assert code == 0 and out["approval_state"] == "approved"
    return spec


def _exhibits(c: TestClient, case_id: str) -> list[str]:
    case = _ok(c.get(f"/v1/cases/{case_id}"))
    return sorted(f["file_id"] for f in case["files"])


def _no_marker(audit: AuditLog, caplog: pytest.LogCaptureFixture) -> None:
    assert MARK not in "\n".join(str(e) for e in audit.entries())
    assert MARK not in caplog.text


def _batches(c: TestClient, case_id: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = _ok(c.get(f"/v1/cases/{case_id}/intake/batches"))["batches"]
    return out


# -- approval binds the scoped request ------------------------------------------------------


def test_approval_binds_the_scope_digest_and_roles(jc: TestClient, tmp_path: Path) -> None:
    case_id = _case_in_progress(jc)
    files = _files()
    sources = [
        {"name": n, "size": len(b), "sha256": hashlib.sha256(b).hexdigest()}
        for n, b in files.items()
    ]
    base = f"/v1/cases/{case_id}/lab/job-specs"
    r = jc.post(base, json={"request_id": "R1", "sources": sources, "actor_role": "requester"})
    assert r.status_code == 422 and r.json()["code"] == "role_not_allowed"
    r = jc.post(base, json={"request_id": "R9", "sources": sources})
    assert r.status_code == 404
    r = jc.post(base, json={"request_id": "R1", "sources": [sources[0], sources[0]]})
    assert r.status_code == 422 and r.json()["code"] == "duplicate_source_name"
    r = jc.post(base, json={"request_id": "R1", "sources": [{**sources[0], "name": "../x"}]})
    assert r.status_code == 400 or r.status_code == 422
    spec = _ok(jc.post(base, json={"request_id": "R1", "sources": sources}))
    assert spec["spec"]["spec_id"] == "J1" and spec["status"] == "awaiting_approval"
    digest = spec["spec"]["scope_digest"]
    # Submitting the same scope again is the same spec.
    r = jc.post(base, json={"request_id": "R1", "sources": sources})
    assert r.status_code == 200 and r.json()["spec"]["spec_id"] == "J1"
    # Execution needs an approval.
    body = {"idempotency_key": "key-00000001", "observed": sources}
    r = jc.post(f"{base}/J1/execute", json=body)
    assert r.status_code == 409 and r.json()["code"] == "spec_not_approved"
    # The approval names the reviewed digest; an examiner cannot approve.
    r = jc.post(f"{base}/J1/approve", json={"scope_digest": "0" * 64})
    assert r.status_code == 409 and r.json()["code"] == "scope_digest_mismatch"
    r = jc.post(f"{base}/J1/approve", json={"scope_digest": digest, "actor_role": "examiner"})
    assert r.status_code == 422 and r.json()["code"] == "role_not_allowed"
    out = _ok(jc.post(f"{base}/J1/approve", json={"scope_digest": digest}))
    assert out["approval_state"] == "approved"
    assert out["spec"]["approval"]["role"] == "lab_manager"
    assert out["spec"]["approval"]["scope_digest"] == digest
    # A different scope (one more source) is a different spec, awaiting its own approval.
    extra = {"name": "c.txt", "size": 3, "sha256": hashlib.sha256(b"abc").hexdigest()}
    j2 = _ok(jc.post(base, json={"request_id": "R1", "sources": [*sources, extra]}))
    assert j2["spec"]["spec_id"] == "J2" and j2["spec"]["scope_digest"] != digest


# -- the CLI: run, interruption, resume, one committed output -----------------------------


def test_cli_resume_after_interruption_commits_each_source_once(
    jc: TestClient,
    audit: AuditLog,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    case_id = _case_in_progress(jc)
    folder = _folder(tmp_path, _files())
    spec = _submit_and_approve(jc, capsys, case_id, folder)
    sid = spec["spec_id"]

    # First run: the process is killed after the first file was sent.
    real = _api(jc)
    sent: list[str] = []

    def dies_after_one_upload(
        method: str, path: str, body: dict[str, Any] | None = None, content: bytes | None = None
    ) -> tuple[int, dict[str, Any]]:
        if method == "PUT" and sent:
            raise KeyboardInterrupt
        out = real(method, path, body=body, content=content)
        if method == "PUT":
            sent.append(path)
        return out

    run = ("run", "--case", case_id, "--spec", sid, "--wait", "0", str(folder))
    with pytest.raises(KeyboardInterrupt):
        main(list(run), api=dies_after_one_upload)
    capsys.readouterr()
    jc.app.state.intake.run_until_idle()  # type: ignore[attr-defined]
    assert len(_batches(jc, case_id)) == 1
    assert _exhibits(jc, case_id) == ["E1"]

    # Second run, same command: a resume of the same execution.
    code, out = _cli(jc, capsys, *run)
    assert out["replayed"] is True
    jc.app.state.intake.run_until_idle()  # type: ignore[attr-defined]
    code, out = _cli(jc, capsys, "status", "--case", case_id, "--spec", sid)
    assert code == 0 and out["status"] == "succeeded"
    assert out["output"]["exhibit_ids"] == ["E1", "E2"]
    assert out["output"]["n_committed"] == 2

    # Third run: nothing more to do, and still one batch, one run, two exhibits.
    code, out = _cli(jc, capsys, *run)
    assert code == 0 and out["replayed"] is True and out["status"] == "succeeded"
    jc.app.state.intake.run_until_idle()  # type: ignore[attr-defined]
    assert len(_batches(jc, case_id)) == 1
    assert _exhibits(jc, case_id) == ["E1", "E2"]
    req = _ok(jc.get(f"/v1/cases/{case_id}/lab/requests/R1"))
    assert [r["run"]["run_id"] for r in req["runs"]] == ["P1"]
    assert out["run_id"] == "P1"

    # Another key for the same spec is refused; the default key is the spec's own.
    code, out = _cli(jc, capsys, *run[:-1], "--key", "another-key-1", str(folder))
    assert code == 1 and out["code"] == "spec_already_executed"
    full = _ok(jc.get(f"/v1/cases/{case_id}/lab/job-specs/{sid}"))["spec"]
    assert full["execution"]["idempotency_key"] == default_key(full)

    events = [e["event"] for e in audit.entries() if e["event"].startswith("job_spec")]
    assert events == [
        "job_spec_submitted",
        "job_spec_approved",
        "job_spec_executed",
        "job_spec_run_linked",
        "job_spec_resumed",
        "job_spec_resumed",
    ]
    resumed = [e for e in audit.entries() if e["event"] == "job_spec_resumed"]
    assert (
        resumed[0]["idempotency_sha256"] == hashlib.sha256(default_key(full).encode()).hexdigest()
    )
    _no_marker(audit, caplog)


def test_a_key_is_one_spec_and_the_request_must_be_in_progress(
    jc: TestClient, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    case_id = _case_in_progress(jc)
    files = _files()
    first = {k: v for k, v in list(files.items())[:1]}
    second = {k: v for k, v in list(files.items())[1:]}
    d1 = _folder(tmp_path / "one", first)
    d2 = _folder(tmp_path / "two", second)
    s1 = _submit_and_approve(jc, capsys, case_id, d1)
    s2 = _submit_and_approve(jc, capsys, case_id, d2)
    key = ("--key", "shared-key-1")
    code, _ = _cli(
        jc, capsys, "run", "--case", case_id, "--spec", s1["spec_id"], *key, "--wait", "0", str(d1)
    )
    assert code in (0, 3)
    code, out = _cli(
        jc, capsys, "run", "--case", case_id, "--spec", s2["spec_id"], *key, "--wait", "0", str(d2)
    )
    assert code == 1 and out["code"] == "idempotency_key_reused"
    # A request returned to the requester runs no new job.
    req = _ok(jc.get(f"/v1/cases/{case_id}/lab/requests/R1"))["request"]
    _ok(
        jc.post(
            f"/v1/cases/{case_id}/lab/requests/R1/transitions",
            json={
                "base_revision": req["revision"],
                "to_state": "returned",
                "actor_role": "examiner",
            },
        )
    )
    code, out = _cli(
        jc, capsys, "run", "--case", case_id, "--spec", s2["spec_id"], "--wait", "0", str(d2)
    )
    assert code == 1 and out["code"] == "request_not_in_progress"


def test_resume_registers_the_run_a_stopped_process_did_not(
    jc: TestClient, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: Any
) -> None:
    case_id = _case_in_progress(jc)
    folder = _folder(tmp_path, _files())
    spec = _submit_and_approve(jc, capsys, case_id, folder)
    real = job_specs_module.create_lab_run  # type: ignore[attr-defined]

    def stops(*a: Any, **kw: Any) -> Any:
        raise RuntimeError("stopped")

    monkeypatch.setattr(job_specs_module, "create_lab_run", stops)
    run = ("run", "--case", case_id, "--spec", spec["spec_id"], "--wait", "0", str(folder))
    r = jc.post(
        f"/v1/cases/{case_id}/lab/job-specs/{spec['spec_id']}/execute",
        json={
            "idempotency_key": default_key(spec),
            "observed": [
                {"name": n, "size": len(b), "sha256": hashlib.sha256(b).hexdigest()}
                for n, b in _files().items()
            ],
        },
    )
    assert r.status_code == 500
    stored = _ok(jc.get(f"/v1/cases/{case_id}/lab/job-specs/{spec['spec_id']}"))
    assert stored["spec"]["execution"]["run_id"] is None
    monkeypatch.setattr(job_specs_module, "create_lab_run", real)
    _, out = _cli(jc, capsys, *run)
    assert out["replayed"] is True and out["run_id"] == "P1"
    jc.app.state.intake.run_until_idle()  # type: ignore[attr-defined]
    req = _ok(jc.get(f"/v1/cases/{case_id}/lab/requests/R1"))
    assert [r["run"]["run_id"] for r in req["runs"]] == ["P1"]
    assert len(_batches(jc, case_id)) == 1
    assert _exhibits(jc, case_id) == ["E1", "E2"]


def test_retry_failed_items_through_the_lab_run(
    jc: TestClient, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    case_id = _case_in_progress(jc)
    files = {**_files(), f"broken-{MARK}.json": BAD_JSON}
    folder = _folder(tmp_path, files)
    spec = _submit_and_approve(jc, capsys, case_id, folder)
    run = ("run", "--case", case_id, "--spec", spec["spec_id"], "--wait", "0", str(folder))
    _cli(jc, capsys, *run)
    jc.app.state.intake.run_until_idle()  # type: ignore[attr-defined]
    code, out = _cli(jc, capsys, "status", "--case", case_id, "--spec", spec["spec_id"])
    assert code == 2 and out["status"] == "completed_with_errors"
    assert out["output"]["n_failed"] == 1 and out["output"]["n_committed"] == 2
    code, out = _cli(jc, capsys, *run[:-1], "--retry-failed", str(folder))
    jc.app.state.intake.run_until_idle()  # type: ignore[attr-defined]
    req = _ok(jc.get(f"/v1/cases/{case_id}/lab/requests/R1"))
    attempts = req["runs"][0]["run"]["attempts"]
    assert [a["trigger"] for a in attempts] == ["initial", "retry"]
    # Retrying re-reads the failed item; the committed ones are not committed again.
    assert len(_batches(jc, case_id)) == 1
    assert _exhibits(jc, case_id) == ["E1", "E2"]


# -- invalidation on source change --------------------------------------------------------


def test_a_changed_source_invalidates_the_approval(
    jc: TestClient,
    audit: AuditLog,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    case_id = _case_in_progress(jc)
    folder = _folder(tmp_path, _files())
    spec = _submit_and_approve(jc, capsys, case_id, folder)
    name = next(iter(_files()))
    (folder / name).write_bytes(b"changed after approval")
    run = ("run", "--case", case_id, "--spec", spec["spec_id"], "--wait", "0", str(folder))
    code, out = _cli(jc, capsys, *run)
    assert code == 1 and out["code"] == "approval_invalidated"
    code, out = _cli(jc, capsys, "status", "--case", case_id, "--spec", spec["spec_id"])
    assert code == 2 and out["status"] == "invalidated"
    full = _ok(jc.get(f"/v1/cases/{case_id}/lab/job-specs/{spec['spec_id']}"))["spec"]
    assert full["invalidation"]["reason"] == "source_changed"
    assert full["invalidation"]["n_sources_affected"] == 1
    assert full["execution"] is None
    # It cannot be approved again: a changed source needs a new spec.
    r = jc.post(
        f"/v1/cases/{case_id}/lab/job-specs/{spec['spec_id']}/approve",
        json={"scope_digest": spec["scope_digest"]},
    )
    assert r.status_code == 409 and r.json()["code"] == "spec_invalidated"
    assert _batches(jc, case_id) == [] and _exhibits(jc, case_id) == []
    # The new spec over the changed folder is a new scope, awaiting approval.
    code, new = _cli(jc, capsys, "submit", "--case", case_id, "--request", "R1", str(folder))
    assert new["spec_id"] == "J2" and new["scope_digest"] != spec["scope_digest"]
    inv = [e for e in audit.entries() if e["event"] == "job_spec_invalidated"]
    assert [e["reason_code"] for e in inv] == ["source_changed"]
    _no_marker(audit, caplog)


def test_a_missing_source_invalidates_on_check(
    jc: TestClient, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    case_id = _case_in_progress(jc)
    folder = _folder(tmp_path, _files())
    spec = _submit_and_approve(jc, capsys, case_id, folder)
    code, out = _cli(jc, capsys, "check", "--case", case_id, "--spec", spec["spec_id"], str(folder))
    assert code == 0 and out["approval_state"] == "approved"
    (folder / next(iter(_files()))).unlink()
    code, out = _cli(jc, capsys, "check", "--case", case_id, "--spec", spec["spec_id"], str(folder))
    assert code == 2 and out["approval_state"] == "invalidated"
    full = _ok(jc.get(f"/v1/cases/{case_id}/lab/job-specs/{spec['spec_id']}"))["spec"]
    assert full["invalidation"]["reason"] == "source_missing"


def test_received_bytes_that_differ_invalidate_and_cancel_the_rest(
    jc: TestClient, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The runner's own check is bypassed: intake's digest check still ends the approval, and
    nothing more is committed under it."""
    case_id = _case_in_progress(jc)
    files = _files()
    folder = _folder(tmp_path, files)
    spec = _submit_and_approve(jc, capsys, case_id, folder)
    sid = spec["spec_id"]
    observed = [
        {"name": n, "size": len(b), "sha256": hashlib.sha256(b).hexdigest()}
        for n, b in files.items()
    ]
    body = {"idempotency_key": "direct-key-1", "observed": observed}
    out = _ok(jc.post(f"/v1/cases/{case_id}/lab/job-specs/{sid}/execute", json=body))
    batch = out["spec"]["execution"]["intake_batch_id"]
    size = len(next(iter(files.values())))
    r = jc.put(
        f"/v1/cases/{case_id}/intake/batches/{batch}/items/I1/content",
        content=b"x" * size,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert r.status_code == 200
    out = _ok(jc.get(f"/v1/cases/{case_id}/lab/job-specs/{sid}"))
    assert out["status"] == "invalidated"
    assert out["spec"]["invalidation"]["reason"] == "received_bytes_differ"
    # The batch is cancelled (the failed item too); the failure stays in the trail.
    assert [i["state"] for i in out["items"]] == ["cancelled", "cancelled"]
    assert out["status"] == "invalidated" and out["output"]["n_committed"] == 0
    r = jc.post(f"/v1/cases/{case_id}/lab/job-specs/{sid}/execute", json=body)
    assert r.status_code == 409 and r.json()["code"] == "approval_invalidated"
    jc.app.state.intake.run_until_idle()  # type: ignore[attr-defined]
    assert _exhibits(jc, case_id) == []


# -- lab-wide list and throughput ---------------------------------------------------------


def test_lab_lists_specs_and_reports_throughput_with_provenance(
    jc: TestClient,
    clock: FakeClock,
    audit: AuditLog,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    empty = _ok(jc.get("/v1/lab/throughput"))
    assert {s["stage"]: s["status"] for s in empty["stages"]} == {
        "upload": "unavailable",
        "check_and_commit": "unavailable",
        "end_to_end": "unavailable",
        "approval_wait": "unavailable",
    }
    assert all(s["p50_seconds"] is None for s in empty["stages"])
    rq = {m["metric"]: m for m in empty["review_queue"]}
    assert (
        rq["oldest_open_age"]["value"] is None and rq["oldest_open_age"]["status"] == "unavailable"
    )
    assert rq["queued_to_first_decision"]["value"] is None

    case_id = _case_in_progress(jc)
    folder = _folder(tmp_path, {**_files(), f"broken-{MARK}.json": BAD_JSON})
    _, spec = _cli(jc, capsys, "submit", "--case", case_id, "--request", "R1", str(folder))
    clock.advance(timedelta(minutes=5))
    _cli(
        jc,
        capsys,
        "approve",
        "--case",
        case_id,
        "--spec",
        spec["spec_id"],
        "--digest",
        spec["scope_digest"],
    )
    clock.advance(timedelta(seconds=10))

    real = _api(jc)

    def slow_uploads(
        method: str, path: str, body: dict[str, Any] | None = None, content: bytes | None = None
    ) -> tuple[int, dict[str, Any]]:
        if method == "PUT":
            clock.advance(timedelta(seconds=2))
        return real(method, path, body=body, content=content)

    main(
        ["run", "--case", case_id, "--spec", spec["spec_id"], "--wait", "0", str(folder)],
        api=slow_uploads,
    )
    capsys.readouterr()
    clock.advance(timedelta(seconds=3))
    jc.app.state.intake.run_until_idle()  # type: ignore[attr-defined]

    rows = _ok(jc.get("/v1/lab/job-specs"))
    assert rows["n_by_approval"] == {"approved": 1}
    row = rows["rows"][0]
    assert (row["spec_id"], row["run_id"], row["n_committed"], row["n_sources"]) == (
        "J1",
        "P1",
        2,
        3,
    )
    assert row["status"] == "completed_with_errors" and row["approved_by_role"] == "lab_manager"
    assert MARK not in json.dumps(rows)

    t = _ok(jc.get("/v1/lab/throughput"))
    assert t["n_cases"] == 1
    assert t["audit_head_sha256"] == audit.entries()[-1]["entry_sha256"]
    st = {s["stage"]: s for s in t["stages"]}
    # Three files sent 2 s apart after the batch opened; two committed 3 s after the last.
    assert st["upload"]["n"] == 3
    assert (st["upload"]["p50_seconds"], st["upload"]["max_seconds"]) == (4.0, 6.0)
    assert st["upload"]["status"] == "insufficient_samples" and st["upload"]["p95_seconds"] is None
    assert st["check_and_commit"]["n"] == 2 and st["end_to_end"]["n"] == 2
    assert st["end_to_end"]["max_seconds"] == 9.0
    assert st["approval_wait"]["n"] == 1 and st["approval_wait"]["p50_seconds"] == 300.0
    prov = st["upload"]["provenance"]
    assert prov["source"] == "audit_trail"
    assert prov["events"] == ["intake_batch_opened", "intake_item_stored"]
    assert prov["n_records"] == 4 and prov["n_cases"] == 1
    seqs = {
        e["seq"]
        for e in audit.entries()
        if e["event"] in ("intake_batch_opened", "intake_item_stored")
    }
    assert (prov["audit_seq_first"], prov["audit_seq_last"]) == (min(seqs), max(seqs))

    fails = {(f["kind"], f["code"]): f for f in t["failures"]}
    assert fails[("intake_failure", "invalid_json")]["n_items"] == 1
    counts = {(c["group"], c["key"]): c["n"] for c in t["counts"]}
    assert counts[("job_status", "completed_with_errors")] == 1
    assert counts[("item_state", "committed")] == 2 and counts[("item_state", "failed")] == 1
    assert counts[("approval_state", "approved")] == 1
    assert counts[("executions", "executed")] == 1 and counts[("executions", "resumed")] == 0
    rq = {m["metric"]: m for m in t["review_queue"]}
    assert rq["open"]["value"] == 0 and rq["open"]["provenance"]["source"] == "lead_reviews"
    assert MARK not in json.dumps(t)
