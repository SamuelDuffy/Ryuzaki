"""FF11 portable case backup and restore onto a clean store. Synthetic only.

The source and target are two apps with their own case folders and audit trails (a different
storage path, as on another machine). Case name, notes, hold reference and custody entries use
marker strings that must never reach either audit trail or the logs.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api import backup_verify
from ryuzaki_api.audit import AuditLog, verify_entries
from ryuzaki_api.settings import Settings
from ryuzaki_core.lifecycle import scope_digest
from ryuzaki_core.schemas.lifecycle import ManifestFile

from .conftest import FakeClock, make_chat

CASE_NAME = "Backup case QZB-NAME (synthetic)"
NOTES = "Examiner note QZB-NOTE"
HOLD_REF = "Order QZB-HOLDREF 9"
DESC = "Phone QZB-DESC"
MARKERS = ("QZB-NAME", "QZB-NOTE", "QZB-HOLDREF", "QZB-DESC", "soup turned")


def _ok(r: Any, code: int = 200) -> dict[str, Any]:
    assert r.status_code == code, r.text
    out: dict[str, Any] = r.json()
    return out


@pytest.fixture
def src_audit(clock: FakeClock) -> AuditLog:
    return AuditLog(clock)


@pytest.fixture
def dst_audit(clock: FakeClock) -> AuditLog:
    return AuditLog(clock)


@pytest.fixture
def src(make_client: Callable[..., TestClient], tmp_path: Path, src_audit: AuditLog) -> TestClient:
    s = Settings(cases_dir=tmp_path / "machine-a" / "cases", intake_worker=False)
    return make_client(settings=s, audit=src_audit)


@pytest.fixture
def dst(make_client: Callable[..., TestClient], tmp_path: Path, dst_audit: AuditLog) -> TestClient:
    s = Settings(
        cases_dir=tmp_path / "elsewhere" / "store-b",
        intake_worker=False,
        max_case_retention_days=90,
    )
    return make_client(settings=s, audit=dst_audit)


def _seed(c: TestClient) -> str:
    case_id: str = _ok(c.post("/v1/cases", json={"name": CASE_NAME}), 201)["case_id"]
    chat = make_chat({"Alpha Synth": 8, "Beta Synth": 8})
    _ok(c.post(f"/v1/cases/{case_id}/files", files={"file": ("c.txt", chat, "text/plain")}), 201)
    _ok(c.patch(f"/v1/cases/{case_id}", json={"notes": NOTES}))
    run = _ok(c.post(f"/v1/cases/{case_id}/search", json={"query": "soup"}))
    _ok(c.post(f"/v1/cases/{case_id}/search/saved", json={"search_id": run["search_id"]}), 201)
    rows = _ok(c.get(f"/v1/cases/{case_id}/artifacts?file_id=E1&limit=2"))["rows"]
    items = [{"ref": r["ref"], "expected_rev": 0} for r in rows]
    _ok(c.post(f"/v1/cases/{case_id}/review/bulk", json={"action": "reviewed", "items": items}))
    _ok(
        c.post(
            f"/v1/cases/{case_id}/custody/items",
            json={
                "base_seq": 0,
                "actor_role": "custodian",
                "description": DESC,
                "item_kind": "device",
                "exhibit_ids": ["E1"],
                "to_party": "Store QZB-DESC",
                "location": "Shelf QZB-DESC",
                "condition": "sealed_intact",
            },
        ),
        201,
    )
    _ok(
        c.post(
            f"/v1/cases/{case_id}/holds",
            json={
                "base_seq": 0,
                "actor_role": "lab_manager",
                "basis": "court_order",
                "reference": HOLD_REF,
            },
        ),
        201,
    )
    return case_id


def _backup(c: TestClient, case_id: str, **kw: Any) -> tuple[dict[str, Any], bytes]:
    body = {"confirm_name": CASE_NAME, "actor_role": "custodian", "reason": "before_transfer", **kw}
    made = _ok(c.post(f"/v1/cases/{case_id}/backups", json=body), 201)
    r = c.get(f"/v1/cases/{case_id}/backups/{made['backup_id']}/content")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    return made, r.content


def _upload(c: TestClient, data: bytes) -> dict[str, Any]:
    return _ok(
        c.post("/v1/lab/backups/uploads", files={"file": ("b.zip", data, "application/zip")}), 201
    )


def _restore(c: TestClient, up: dict[str, Any], **kw: Any) -> Any:
    body = {"confirm_name": CASE_NAME, "actor_role": "custodian", **kw}
    return c.post(f"/v1/lab/backups/uploads/{up['upload_id']}/restore", json=body)


def _rezip(data: bytes, edit: Callable[[dict[str, bytes]], dict[str, bytes]]) -> bytes:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        files = {i.filename: zf.read(i) for i in zf.infolist()}
    files = edit(files)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        for n, b in files.items():
            zf.writestr(n, b)
    return out.getvalue()


def _resum(files: dict[str, bytes]) -> dict[str, bytes]:
    """Rewrite SHA256SUMS consistently (an attacker able to edit the package can do this)."""
    files = {n: b for n, b in files.items() if n != "SHA256SUMS"}
    sums = "".join(f"{hashlib.sha256(b).hexdigest()}  {n}\n" for n, b in sorted(files.items()))
    return {**files, "SHA256SUMS": sums.encode()}


def _store_state(root: Path) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*")) if root.exists() else []


# -- tests ------------------------------------------------------------------------------------


def test_backup_restores_onto_a_clean_store_with_refs_records_and_trail(
    src: TestClient,
    dst: TestClient,
    src_audit: AuditLog,
    dst_audit: AuditLog,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    case_id = _seed(src)
    scope = _ok(src.get(f"/v1/cases/{case_id}/backups"))["scope"]
    assert scope["n_files"] > 3 and scope["contains_message_text"] is True
    # The name is typed again; the export is recorded with its manifest hash.
    r = src.post(
        f"/v1/cases/{case_id}/backups",
        json={"confirm_name": "wrong", "actor_role": "custodian", "reason": "routine"},
    )
    assert (r.status_code, r.json()["code"]) == (422, "confirmation_mismatch")
    made, data = _backup(src, case_id)
    assert all(c["ok"] for c in made["checks"])
    assert hashlib.sha256(data).hexdigest() == made["package_sha256"]
    hist = _ok(src.get(f"/v1/cases/{case_id}/history"))["events"]
    created = [e for e in hist if e["event"] == "case_backup_created"]
    assert created[0]["export_sha256"] == made["manifest_sha256"]
    assert any(e["event"] == "case_backup_downloaded" for e in hist)

    # Offline: the stdlib verifier passes on the ZIP and on an extracted folder.
    path = tmp_path / "backup.zip"
    path.write_bytes(data)
    assert backup_verify.verify(path, made["manifest_sha256"])["ok"]
    ex = tmp_path / "x"
    zipfile.ZipFile(path).extractall(ex)
    assert backup_verify.verify(ex)["ok"]
    assert backup_verify.main([str(path), "--expect-manifest-sha256", made["manifest_sha256"]]) == 0
    m = json.loads(zipfile.ZipFile(path).read("backup.json"))
    assert m["protection"]["encrypted"] is False and m["protection"]["contains_message_text"]
    assert m["summary"]["n_saved_searches"] == 1 and m["summary"]["n_review_items"] == 2
    assert not any(f["path"].startswith("backups/") for f in m["files"])
    assert not any(f["path"].endswith(("-wal", "-shm")) for f in m["files"])
    # No absolute path of the source machine in the manifest.
    assert "machine-a" not in json.dumps(m)

    # Restore on the clean store, after the check.
    up = _upload(dst, data)
    assert up["ok"] and up["case_id"] == case_id and up["case_name"] == CASE_NAME
    assert up["refusal_codes"] == []
    r = _restore(dst, up, confirm_name="nope")
    assert (r.status_code, r.json()["code"]) == (422, "confirmation_mismatch")
    out = _ok(_restore(dst, up, expect_manifest_sha256=made["manifest_sha256"]))
    assert out["restored"] is True and out["case_id"] == case_id
    assert {c["name"]: c["ok"] for c in out["verified"]} == {
        "files": True,
        "evidence_refs": True,
        "records": True,
        "chains": True,
        "audit_continuity": True,
    }
    # Same case id, same exhibit labels and bytes, notes, saved search, review, hold.
    case = _ok(dst.get(f"/v1/cases/{case_id}"))
    assert case["notes"] == NOTES and [f["file_id"] for f in case["files"]] == ["E1"]
    orig = src.get(f"/v1/cases/{case_id}/files/E1/content").content
    assert dst.get(f"/v1/cases/{case_id}/files/E1/content").content == orig
    assert len(_ok(dst.get(f"/v1/cases/{case_id}/search/saved"))["saved"]) == 1
    holds = _ok(dst.get(f"/v1/cases/{case_id}/holds"))
    assert holds["n_active"] == 1 and holds["chain_intact"]
    assert [e["kind"] for e in holds["events"]][-1] == "restored"
    # The held case still refuses deletion on the new store.
    assert dst.delete(f"/v1/cases/{case_id}").json()["code"] == "legal_hold_active"
    # Audit continuity: the prior trail is kept and checked; the new trail records the restore.
    b = _ok(dst.get(f"/v1/cases/{case_id}/backups"))
    prior = b["prior_trails"][0]
    assert prior["intact"] and prior["manifest_sha256"] == made["manifest_sha256"]
    assert prior["head_sha256"] == m["trail"]["head_sha256"]
    ev = [e for e in _ok(dst.get(f"/v1/cases/{case_id}/history"))["events"]]
    restored = [e for e in ev if e["event"] == "case_backup_restored"]
    assert restored[0]["prior_head_sha256"] == m["trail"]["head_sha256"]
    assert restored[0]["export_sha256"] == made["manifest_sha256"]
    # The staging area is empty and the upload is gone.
    assert _store_state(tmp_path / "elsewhere" / "store-b" / "_restoring") == []
    lab = _ok(dst.get("/v1/lab/backups"))
    assert lab["rows"][0]["restored_from_backup"] is True
    # A second backup from the new store carries the prior trail too (continuity across hops).
    _made2, data2 = _backup(dst, case_id)
    with zipfile.ZipFile(io.BytesIO(data2)) as zf:
        assert f"case/lab/prior_trails/{made['manifest_sha256']}.jsonl" in zf.namelist()
    # Nothing sensitive in either trail or the logs; both chains intact.
    for a in (src_audit, dst_audit):
        trail = json.dumps(a.entries())
        assert not verify_entries(a.entries())
        for mark in MARKERS:
            assert mark not in trail and mark not in caplog.text, mark


def _refuse(dst: TestClient, data: bytes, code: str, tmp_path: Path, **kw: Any) -> dict[str, Any]:
    root = tmp_path / "elsewhere" / "store-b"
    before = [p for p in _store_state(root) if not p.startswith("_restoring")]
    up = _upload(dst, data)
    assert not up["ok"] and code in up["refusal_codes"], (code, up["refusal_codes"], up["checks"])
    out = _ok(_restore(dst, up, **kw))
    assert out["restored"] is False and code in out["refusal_codes"]
    after = [p for p in _store_state(root) if not p.startswith("_restoring")]
    assert after == before, "a refused restore leaves no partial state"
    assert not [p for p in _store_state(root / "_restoring") if p.endswith(".d")]
    return out


def test_altered_incomplete_and_rewritten_backups_are_refused_atomically(
    src: TestClient, dst: TestClient, dst_audit: AuditLog, tmp_path: Path
) -> None:
    case_id = _seed(src)
    made, data = _backup(src, case_id)

    def flip(files: dict[str, bytes]) -> dict[str, bytes]:
        b = bytearray(files["case/files/E1.bin"])
        b[5] ^= 1
        return {**files, "case/files/E1.bin": bytes(b)}

    # Changed original bytes.
    _refuse(dst, _rezip(data, flip), "altered", tmp_path)
    # Changed and SHA256SUMS rewritten: the manifest's file list still catches it.
    _refuse(dst, _rezip(data, lambda f: _resum(flip(f))), "altered", tmp_path)
    # A missing file (consistently removed from the sums): incomplete.
    _refuse(
        dst,
        _rezip(data, lambda f: _resum({n: b for n, b in f.items() if n != "case/files/E1.bin"})),
        "incomplete",
        tmp_path,
    )
    # A truncated archive.
    _refuse(dst, data[: len(data) // 2], "incomplete", tmp_path)

    # A manifest rewritten consistently passes every internal check except the recorded hash.
    def rewrite(files: dict[str, bytes]) -> dict[str, bytes]:
        m = json.loads(files["backup.json"])
        m["reason"] = "other"
        files["backup.json"] = backup_verify.canonical(m).encode()
        return _resum(files)

    forged = _rezip(data, rewrite)
    up = _upload(dst, forged)
    assert up["ok"]
    assert dst.delete(f"/v1/lab/backups/uploads/{up['upload_id']}").status_code == 204
    up2 = _upload(dst, forged)
    r = _ok(_restore(dst, up2, expect_manifest_sha256=made["manifest_sha256"]))
    assert r["restored"] is False and r["refusal_codes"] == ["not_recorded"]
    refused = [e for e in dst_audit.entries() if e["event"] == "case_backup_restore_refused"]
    assert len(refused) == 5 and all(e["refusal_codes"] for e in refused)
    assert not (tmp_path / "elsewhere" / "store-b" / case_id).exists()
    # The original still restores afterwards.
    assert _ok(_restore(dst, _upload(dst, data)))["restored"] is True


def test_moved_prefix_duplicate_id_version_and_policy_are_refused(
    src: TestClient, dst: TestClient, tmp_path: Path
) -> None:
    case_id = _seed(src)
    _, data = _backup(src, case_id)
    # Payload moved under another prefix (sums rewritten to match).
    moved = _rezip(
        data,
        lambda f: _resum(
            {("cases/" + n[5:] if n.startswith("case/") else n): b for n, b in f.items()}
        ),
    )
    _refuse(dst, moved, "moved_prefix", tmp_path)

    # case.json of another case under this manifest.
    def other(files: dict[str, bytes]) -> dict[str, bytes]:
        c = json.loads(files["case/case.json"])
        c["case_id"] = "f" * 32
        files["case/case.json"] = json.dumps(c).encode()
        return files

    _refuse(dst, _rezip(data, other), "moved_prefix", tmp_path)

    # Repeated exhibit ids.
    def dup(files: dict[str, bytes]) -> dict[str, bytes]:
        c = json.loads(files["case/case.json"])
        c["files"].append(dict(c["files"][0]))
        files["case/case.json"] = json.dumps(c).encode()
        return files

    _refuse(dst, _rezip(data, dup), "duplicate_id", tmp_path)

    # Unsupported version.
    def ver(files: dict[str, bytes]) -> dict[str, bytes]:
        m = json.loads(files["backup.json"])
        m["schema_version"] = "case-backup-v9"
        files["backup.json"] = backup_verify.canonical(m).encode()
        return _resum(files)

    _refuse(dst, _rezip(data, ver), "unsupported_version", tmp_path)

    # Out of the target's policy: retention longer than it allows (90 days here).
    def long(files: dict[str, bytes]) -> dict[str, bytes]:
        m = json.loads(files["backup.json"])
        m["summary"]["retention_days"] = 365
        files["backup.json"] = backup_verify.canonical(m).encode()
        return _resum(files)

    _refuse(dst, _rezip(data, long), "out_of_policy", tmp_path)

    # A duplicate case id: the case is already in the target store.
    assert _ok(_restore(dst, _upload(dst, data)))["restored"] is True
    _refuse(dst, data, "duplicate_id", tmp_path)
    # ... and in the source store itself.
    up = _upload(src, data)
    assert "duplicate_id" in up["refusal_codes"]


def test_backup_options_refusals_and_verifier_parity(src: TestClient, tmp_path: Path) -> None:
    case_id = _seed(src)
    # Without previews: recorded as left out with its effect.
    made, data = _backup(src, case_id, include_previews=False)
    m = json.loads(zipfile.ZipFile(io.BytesIO(data)).read("backup.json"))
    assert m["optional"][0]["item"] == "previews" and m["optional"][0]["included"] is False
    assert made["previews_included"] is False
    # Kept backups are listed, newest first, and are never nested into a later one.
    made2, data2 = _backup(src, case_id)
    listed = _ok(src.get(f"/v1/cases/{case_id}/backups"))["backups"]
    assert next(b["backup_id"] for b in listed) == made2["backup_id"] and len(listed) == 2
    assert not any(
        n.startswith("case/backups/") for n in zipfile.ZipFile(io.BytesIO(data2)).namelist()
    )
    m2 = json.loads(zipfile.ZipFile(io.BytesIO(data2)).read("backup.json"))
    assert {e["rule"] for e in m2["excluded"]} >= {"earlier_backups"}
    # The stdlib scope digest is LE03's.
    files = [ManifestFile.model_validate(f) for f in m2["files"]]
    assert backup_verify.scope_digest([(f.path, f.size, f.sha256) for f in files]) == scope_digest(
        files
    )
    assert scope_digest(files) == m2["scope_sha256"]
    # Unknown backup and upload ids.
    assert src.get(f"/v1/cases/{case_id}/backups/{'0' * 16}/content").status_code == 404
    assert (
        src.post(
            "/v1/lab/backups/uploads/zz/restore",
            json={"confirm_name": "x", "actor_role": "custodian"},
        ).status_code
        == 404
    )
    # Not a ZIP at all.
    up = _upload(src, b"not a zip")
    assert not up["ok"] and up["refusal_codes"] == ["incomplete"]
