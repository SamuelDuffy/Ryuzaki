"""FF12: unified examiner report and its retained exports (`/examiner-reports`).

The case is the Harbour Dispatch demo (E1-E6), harbour_mixed (E7 PNG photo, E8 door log, E9
unsupported, E10 chat) and report_mixed (E11 MP4 clip, E12 PDF statement, E13 mail with an
attachment, E14 that attachment exported), seeded through the API. One finding cites the chat,
the photo and the clip; another the mail attachment, the mail and the PDF. Message text is read
from the fixtures, never written here. Synthetic only.
"""

from __future__ import annotations

import io
import json
import logging
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api import report_verify

from .test_exhibit_package import (
    FIX,
    NOTE,
    SEED,
    TEXTS,
    _pick,
    _row,
    app,
    audit_path,
    cc,
    store_dir,
)

__all__ = ["app", "audit_path", "cc", "store_dir"]  # fixtures re-used

ROOT = Path(__file__).resolve().parents[2]
RM = FIX / "report_mixed"
RX = json.loads((RM / "expected.json").read_text(encoding="utf-8"))
STATEMENT = "Synthetic statement: the gate photo and the chat agree on the handover time."
STATEMENT_2 = "Synthetic statement: the mailed checklist is the statement's attachment."


@pytest.fixture
def case_id(cc: TestClient) -> str:
    cid: str = SEED.seed_case(cc)
    SEED.seed_mixed(cc, cid)
    for file_id, ex in RX["exhibits"].items():
        raw = (RM / ex["filename"]).read_bytes()
        r = cc.post(
            f"/v1/cases/{cid}/exhibits",
            files={"file": (Path(ex["filename"]).name, raw, ex["media_type"])},
            data={"file_id": file_id, "reader": ex["reader"]},
        )
        assert r.status_code == 201, r.text
    return cid


def _refs(cc: TestClient, case_id: str) -> dict[str, dict[str, Any]]:
    picks = _pick(cc, case_id)
    out = {"chat": picks["E10"]["ref"], "photo": picks["E7"]["ref"]}
    for f, ex in RX["exhibits"].items():
        out[ex["role"]] = _row(cc, case_id, f)["ref"]
    return out


def _finding(cc: TestClient, case_id: str, statement: str, refs: list[dict[str, Any]]) -> str:
    r = cc.post(
        f"/v1/cases/{case_id}/findings",
        json={
            "statement": statement,
            "rationale": "Synthetic rationale: the cited records are consistent.",
            "uncertainty": "Synthetic uncertainty: the clip's clock is not declared.",
            "refs": refs,
        },
    )
    assert r.status_code == 201, r.text
    fid: str = r.json()["finding"]["finding_id"]
    return fid


def _setup(cc: TestClient, case_id: str) -> tuple[list[str], dict[str, dict[str, Any]]]:
    refs = _refs(cc, case_id)
    f1 = _finding(cc, case_id, STATEMENT, [refs["chat"], refs["photo"], refs["clip"]])
    f2 = _finding(
        cc,
        case_id,
        STATEMENT_2,
        [refs["mail_attachment"], refs["mail"], refs["pdf"], refs["photo"]],
    )
    r = cc.post(
        f"/v1/cases/{case_id}/review/notes", json={"anchor": {"ref": refs["photo"]}, "body": NOTE}
    )
    assert r.status_code in (200, 201), r.text
    r = cc.post(
        f"/v1/cases/{case_id}/review/bulk",
        json={"action": "reviewed", "items": [{"ref": refs["photo"], "expected_rev": 0}]},
    )
    assert r.status_code == 200, r.text
    return [f1, f2], refs


def _aid(ref: dict[str, Any]) -> str:
    from ryuzaki_core.schemas.artifacts import ArtifactRef

    return ArtifactRef.model_validate(ref).artifact_id()


def _issue(cc: TestClient, case_id: str, status: int = 201, **body: Any) -> dict[str, Any]:
    r = cc.post(f"/v1/cases/{case_id}/examiner-reports", json=body)
    assert r.status_code == status, r.text
    out: dict[str, Any] = r.json()
    return out


def _download(cc: TestClient, case_id: str, rid: str, part: str = "zip") -> bytes:
    r = cc.get(f"/v1/cases/{case_id}/examiner-reports/{rid}/download?part={part}")
    assert r.status_code == 200, r.text
    out: bytes = r.content
    return out


def _members(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return {n: zf.read(n) for n in zf.namelist()}


def _history(cc: TestClient, case_id: str, event: str) -> list[dict[str, Any]]:
    events = cc.get(f"/v1/cases/{case_id}/history").json()["events"]
    return [e for e in events if e["event"] == event]


def test_report_cites_each_kind_and_verifies_offline(
    cc: TestClient,
    case_id: str,
    tmp_path: Path,
    audit_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    fids, refs = _setup(cc, case_id)
    linked = [_aid(refs[k]) for k in ("photo", "clip", "pdf", "mail", "mail_attachment")]
    out = _issue(
        cc,
        case_id,
        finding_ids=fids,
        include_note_text=True,
        include_originals=linked,
        include_previews=[_aid(refs["photo"])],
    )
    rec = out["record"]
    assert all(c["ok"] for c in out["checks"]), out["checks"]
    assert (rec["n_findings"], rec["n_records"], rec["n_unavailable"]) == (2, 6, 0)
    assert (rec["n_originals"], rec["n_previews"], rec["note_text"]) == (5, 1, True)
    assert rec["contains_message_text"] is False

    data = _download(cc, case_id, rec["report_id"])
    files = _members(data)
    import hashlib

    assert hashlib.sha256(data).hexdigest() == rec["package_sha256"]
    doc = json.loads(files["report.json"])
    assert hashlib.sha256(files["report.json"]).hexdigest() == rec["report_sha256"]
    kinds = {r["ref"]["file_id"]: r["artifact_kind"] for r in doc["records"]}
    assert kinds == {
        "E10": "message",
        "E7": "image",
        "E11": "unsupported",
        "E14": "unsupported",
        "E13": "unsupported",
        "E12": "unsupported",
    }
    assert [f["record_indexes"] for f in doc["findings"]] == [[0, 1, 2], [3, 4, 5, 1]]
    photo = doc["records"][1]
    assert photo["cited_by"] == [1, 2] and photo["review"]["state"] == "reviewed"
    assert photo["review"]["notes"][0]["body"] == NOTE  # consented note text
    assert {d["kind"] for d in photo["derivatives"]} == {"preview"}
    assert doc["records"][0]["original"]["status"] == "not_requested"  # chat: reference only
    assert doc["records"][0]["opens_with"] == "evidence_message"
    assert doc["method"]["citation_contract"] == "citation-v1"
    # Every cited original byte is in the package, unchanged.
    for f, ex in RX["exhibits"].items():
        rec_ = next(r for r in doc["records"] if r["ref"]["file_id"] == f)
        assert files["exhibit/" + rec_["original"]["path"]] == (RM / ex["filename"]).read_bytes()

    # No message text anywhere, the printable page is static and links only inside the report.
    blob = b"".join(files.values()).decode("utf-8", "replace")
    assert not [t for t in TEXTS if t in blob]
    html = files["report.html"].decode()
    assert "<script" not in html and "http://" not in html and "https://" not in html
    assert STATEMENT in html and NOTE in html and "exhibit/viewer.html#item-1" in html
    assert "data:image/png;base64," in html
    for record in caplog.records:
        assert NOTE not in record.getMessage() and STATEMENT not in record.getMessage()

    # Offline: the ZIP and an extracted folder, in process and as a command.
    zpath = tmp_path / rec["file_name"]
    zpath.write_bytes(data)
    v = report_verify.verify(zpath, rec["report_sha256"], rec["package_sha256"])
    assert v["ok"], v["checks"]
    assert [c["status"] for c in v["citations"]] == ["unavailable"] + ["replayed"] * 5
    assert v["citations"][0]["reason"] == "original_not_included"
    folder = tmp_path / "x"
    folder.mkdir()
    for n, b in files.items():
        (folder / n).parent.mkdir(parents=True, exist_ok=True)
        (folder / n).write_bytes(b)
    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "ryuzaki_api.report_verify",
            str(folder),
            "--expect-report-sha256",
            rec["report_sha256"],
        ],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=False,
    )
    assert run.returncode == 0, run.stdout
    # The embedded package replays the same citations with the RP09 verifier.
    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "ryuzaki_api.exhibit_verify",
            str(folder / "exhibit"),
            "--expect-manifest-sha256",
            doc["exhibit"]["manifest_sha256"],
            "--citations",
            str(folder / "citations.json"),
        ],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=False,
    )
    replay = json.loads(run.stdout)
    assert [c["status"] for c in replay["citations"]] == ["unavailable"] + ["replayed"] * 5

    # The trail has ids, counts and hashes, never text.
    [issued] = _history(cc, case_id, "examiner_report_issued")
    assert issued["report_id"] == rec["report_id"]
    assert issued["package_sha256"] == rec["package_sha256"]
    assert issued["export_sha256"] == rec["report_sha256"]
    assert (issued["n_items"], issued["n_cited"], issued["package_includes"]) == (
        2,
        6,
        ["note_text"],
    )
    trail = audit_path.read_text(encoding="utf-8")
    assert NOTE not in trail and STATEMENT not in trail


def test_plan_lists_each_cited_record_once(cc: TestClient, case_id: str) -> None:
    fids, _ = _setup(cc, case_id)
    n_events = len(cc.get(f"/v1/cases/{case_id}/history").json()["events"])
    r = cc.post(f"/v1/cases/{case_id}/examiner-reports/plan", json={"finding_ids": fids})
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store", r.text
    plan = r.json()
    recs = plan["records"]
    assert [x["citation"]["ref"]["file_id"] for x in recs] == [
        "E10",
        "E7",
        "E11",
        "E14",
        "E13",
        "E12",
    ]
    assert [x["cited_by"] for x in recs][1] == [1, 2]
    photo = recs[1]["plan"]
    assert (photo["preview_possible"], photo["n_notes"], photo["review_state"]) == (
        True,
        1,
        "reviewed",
    )
    assert recs[0]["plan"]["original_has_message_text"] is True
    assert recs[0]["citation"]["opens_with"] == "evidence_message"
    assert plan["n_unavailable"] == 0
    assert NOTE not in r.text and STATEMENT not in r.text  # metadata only
    assert len(cc.get(f"/v1/cases/{case_id}/history").json()["events"]) == n_events


def test_note_text_and_derivatives_only_with_consent(cc: TestClient, case_id: str) -> None:
    fids, refs = _setup(cc, case_id)
    rec = _issue(cc, case_id, finding_ids=fids)["record"]
    assert (rec["note_text"], rec["n_originals"], rec["n_previews"]) == (False, 0, 0)
    files = _members(_download(cc, case_id, rec["report_id"]))
    blob = b"".join(files.values()).decode("utf-8", "replace")
    assert NOTE not in blob
    assert not [n for n in files if n.startswith(("exhibit/originals/", "exhibit/derivatives/"))]
    doc = json.loads(files["report.json"])
    note = doc["records"][1]["review"]["notes"][0]
    assert note["body"] is None and note["body_length"] == len(NOTE)
    assert "note_text" in {x["what"] for x in doc["inclusions"]["excluded"]}
    assert "Note not included" in files["report.html"].decode()
    # An included item must be cited by the report.
    r = cc.post(
        f"/v1/cases/{case_id}/examiner-reports",
        json={"finding_ids": fids[:1], "include_originals": [_aid(refs["pdf"])]},
    )
    assert r.status_code == 422 and r.json()["code"] == "include_not_cited"


def test_reopen_is_the_exact_retained_version(cc: TestClient, case_id: str) -> None:
    fids, refs = _setup(cc, case_id)
    rec = _issue(cc, case_id, finding_ids=fids, include_originals=[_aid(refs["pdf"])])["record"]
    first = _download(cc, case_id, rec["report_id"])
    # The case changes after the report was issued: a finding is edited.
    listed = cc.get(f"/v1/cases/{case_id}/findings").json()["findings"][0]
    body = {**listed["finding"]}
    for k in ("schema_version", "case_id", "finding_id", "observation_class"):
        body.pop(k)
    body["statement"] = "Synthetic statement, edited after the report."
    r = cc.put(
        f"/v1/cases/{case_id}/findings/{fids[0]}",
        json={"base_revision": listed["revision"], "finding": body},
    )
    assert r.status_code == 200, r.text

    reports = cc.get(f"/v1/cases/{case_id}/examiner-reports").json()["reports"]
    assert [x["report_id"] for x in reports] == [rec["report_id"]]
    re = cc.get(f"/v1/cases/{case_id}/examiner-reports/{rec['report_id']}").json()
    assert re["integrity"]["status"] == "verified"
    assert re["integrity"]["recorded_sha256"] == rec["package_sha256"]
    assert re["document"]["findings"][0]["finding"]["statement"] == STATEMENT
    assert json.loads(_members(first)["report.json"]) == re["document"]
    assert re["n_expired"] == 0
    assert all(c["status"] == "available" for c in re["citations_now"])
    assert _download(cc, case_id, rec["report_id"]) == first
    html = _download(cc, case_id, rec["report_id"], "html")
    assert html == _members(first)["report.html"]
    downloads = _history(cc, case_id, "examiner_report_downloaded")
    assert [d["format"] for d in downloads] == ["zip", "zip", "html"]
    assert {d["package_sha256"] for d in downloads} == {rec["package_sha256"]}


def test_expired_refs_are_explicit(cc: TestClient, case_id: str, tmp_path: Path) -> None:
    fids, refs = _setup(cc, case_id)
    rec = _issue(cc, case_id, finding_ids=fids)["record"]
    assert cc.delete(f"/v1/cases/{case_id}/files/E11").status_code in (200, 204)

    re = cc.get(f"/v1/cases/{case_id}/examiner-reports/{rec['report_id']}").json()
    assert re["integrity"]["status"] == "verified"
    assert re["n_expired"] == 1
    gone = [c for c in re["citations_now"] if c["status"] != "available"]
    assert [(c["ref"]["file_id"], c["reason"]) for c in gone] == [("E11", "source_deleted")]
    assert re["document"]["records"][2]["status"] == "available"  # as issued

    # A new report refuses an unresolvable citation unless the examiner lists it.
    r = cc.post(f"/v1/cases/{case_id}/examiner-reports", json={"finding_ids": fids})
    assert r.status_code == 409 and r.json()["code"] == "citations_unavailable"
    rec2 = _issue(
        cc,
        case_id,
        finding_ids=fids,
        accept_unavailable=True,
        include_originals=[_aid(refs["clip"]), _aid(refs["pdf"])],
    )["record"]
    assert rec2["n_unavailable"] == 1
    data = _download(cc, case_id, rec2["report_id"])
    files = _members(data)
    clip = json.loads(files["report.json"])["records"][2]
    assert (clip["status"], clip["reason"]) == ("unavailable", "source_deleted")
    assert clip["original"]["status"] == "unavailable"
    assert "Does not resolve" in files["report.html"].decode()
    path = tmp_path / "r.zip"
    path.write_bytes(data)
    v = report_verify.verify(path, None, rec2["package_sha256"])
    assert v["ok"], v["checks"]
    assert v["citations"][2]["reason"] == "item_unavailable"


def test_altered_retained_report_is_refused(
    cc: TestClient, case_id: str, store_dir: Path, tmp_path: Path
) -> None:
    fids, _ = _setup(cc, case_id)
    rec = _issue(cc, case_id, finding_ids=fids)["record"]
    data = _download(cc, case_id, rec["report_id"])
    kept = store_dir / case_id / "examiner-reports" / f"{rec['report_id']}.zip"
    kept.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    re = cc.get(f"/v1/cases/{case_id}/examiner-reports/{rec['report_id']}").json()
    assert re["integrity"]["status"] == "changed" and re["document"] is None
    r = cc.get(f"/v1/cases/{case_id}/examiner-reports/{rec['report_id']}/download")
    assert r.status_code == 409 and r.json()["code"] == "report_changed"
    kept.unlink()
    re = cc.get(f"/v1/cases/{case_id}/examiner-reports/{rec['report_id']}").json()
    assert re["integrity"]["status"] == "missing"

    # Offline: a changed file is named; a consistent rewrite fails only the recorded hash.
    files = _members(data)
    folder = tmp_path / "t"
    for n, b in files.items():
        (folder / n).parent.mkdir(parents=True, exist_ok=True)
        (folder / n).write_bytes(b)
    (folder / "report.html").write_bytes(files["report.html"] + b"<!-- x -->")
    v = report_verify.verify(folder)
    assert not v["ok"] and "report.html" in json.dumps(v["checks"])
    doc = json.loads(files["report.json"])
    doc["findings"][0]["finding"]["statement"] = "Rewritten."
    raw = json.dumps(doc, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    forged = {**files, "report.json": raw}
    import hashlib

    forged["SHA256SUMS"] = "".join(
        f"{hashlib.sha256(forged[n]).hexdigest()}  {n}\n"
        for n in sorted(forged)
        if n != "SHA256SUMS"
    ).encode()
    v = report_verify.verify_files(forged, [], rec["report_sha256"])
    bad = [c["name"] for c in v["checks"] if not c["ok"]]
    assert bad == ["recorded_report"]


def test_refusals_and_audit_failure(
    cc: TestClient, case_id: str, store_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fids, _ = _setup(cc, case_id)
    url = f"/v1/cases/{case_id}/examiner-reports"
    r = cc.post(url, json={"finding_ids": [fids[0], fids[0]]})
    assert r.status_code == 422
    r = cc.post(url, json={"finding_ids": ["0" * 32]})
    assert r.status_code == 409 and r.json()["code"] == "finding_not_found"
    assert cc.get(f"{url}/{'0' * 32}").status_code == 404
    assert cc.get(f"/v1/cases/{'0' * 32}/examiner-reports").status_code == 404

    from ryuzaki_api.cases import CaseStore

    real = CaseStore.record

    def broken(self: CaseStore, cid: str, event: str, **fields: Any) -> dict[str, Any]:
        if event == "examiner_report_issued":
            raise OSError("disk full")
        return real(self, cid, event, **fields)

    monkeypatch.setattr(CaseStore, "record", broken)
    r = cc.post(url, json={"finding_ids": fids})
    assert r.status_code == 500
    assert cc.get(url).json()["reports"] == []
    folder = store_dir / case_id / "examiner-reports"
    assert not list(folder.glob("*.zip")) if folder.exists() else True
