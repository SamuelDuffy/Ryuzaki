"""RP09 with RP10: approved redacted copies in exhibit packages.

The case is the Harbour Dispatch demo plus harbour_mixed (E7 PNG with its OCR sidecar, E8 door
log, E10 chat), seeded through the API. The planted secrets are read from the fixtures: a phrase
of one E10 message, the badge of one E8 record and the OCR word of E7. Synthetic only.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import io
import json
import zipfile
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api import exhibit_verify
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings

from .conftest import FakeClock

ROOT = Path(__file__).resolve().parents[2]
MIXED = ROOT / "tests" / "fixtures" / "synthetic_only" / "harbour_mixed"
OCR_BYTES = (MIXED / "E7-ocr.json").read_bytes()
OCR = json.loads(OCR_BYTES)
CHAT = json.loads((MIXED / "E10-dispatch-notes.json").read_text(encoding="utf-8"))
CSV_ROWS = [
    line.split(",")
    for line in (MIXED / "E8-door-controller.csv").read_text(encoding="utf-8").splitlines()
]
TEXT_SECRET = "Skerrin berth"
RECORD_INDEX = 2
RECORD_SECRET = CSV_ROWS[1 + RECORD_INDEX][CSV_ROWS[0].index("badge")]
WORD = OCR["words"][0]
IMAGE_SECRET = WORD["text"]
WORD_BOX = [{"x": p["x"], "y": p["y"]} for p in WORD["polygon"]]
LABEL = "Redacted copy — not the original"
SECRETS = (TEXT_SECRET, RECORD_SECRET, IMAGE_SECRET)


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SEED = _script("seed_demo_case")


@pytest.fixture
def store_dir(tmp_path: Path) -> Path:
    return tmp_path / "store"


@pytest.fixture
def app(
    make_client: Callable[..., TestClient], store_dir: Path, tmp_path: Path, clock: FakeClock
) -> Callable[[], TestClient]:
    def factory() -> TestClient:
        return make_client(
            settings=Settings(cases_dir=store_dir), audit=AuditLog(clock, tmp_path / "audit.jsonl")
        )

    return factory


@pytest.fixture
def cc(app: Callable[[], TestClient]) -> TestClient:
    return app()


@pytest.fixture
def case_id(cc: TestClient) -> str:
    cid: str = SEED.seed_case(cc)
    SEED.seed_mixed(cc, cid)
    return cid


def _rows(cc: TestClient, case_id: str, file_id: str) -> list[dict[str, Any]]:
    r = cc.get(f"/v1/cases/{case_id}/artifacts?file_id={file_id}&limit=200")
    assert r.status_code == 200, r.text
    rows: list[dict[str, Any]] = r.json()["rows"]
    return rows


def _snapshot(cc: TestClient, case_id: str) -> str:
    r = cc.get(f"/v1/cases/{case_id}/artifacts?limit=1")
    sid: str = r.json()["snapshot"]["snapshot_id"]
    return sid


def _message(cc: TestClient, case_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    for row in _rows(cc, case_id, "E10"):
        if row["kind"] != "message":
            continue
        r = cc.post(f"/v1/cases/{case_id}/artifacts/view", json={"ref": row["ref"]})
        view: dict[str, Any] = r.json()["message"]
        if TEXT_SECRET in view["text"]:
            return row, view
    raise AssertionError("message not found")


def _record(cc: TestClient, case_id: str) -> dict[str, Any]:
    return next(
        r
        for r in _rows(cc, case_id, "E8")
        if r["kind"] == "record" and r["ref"]["locator"]["record_index"] == RECORD_INDEX
    )


def _image(cc: TestClient, case_id: str) -> dict[str, Any]:
    return _rows(cc, case_id, "E7")[0]


def _ocr(cc: TestClient, case_id: str) -> None:
    r = cc.post(
        f"/v1/cases/{case_id}/artifacts/derivatives",
        files={"file": ("sidecar.json", OCR_BYTES, "application/json")},
        data={"ref": json.dumps(_image(cc, case_id)["ref"])},
    )
    assert r.status_code == 201, r.text
    did = r.json()["derivative_id"]
    assert cc.post(f"/v1/cases/{case_id}/artifacts/derivatives/{did}/approve").status_code == 200


def _copy(cc: TestClient, case_id: str, body: dict[str, Any], approve: bool = True) -> str:
    r = cc.post(f"/v1/cases/{case_id}/redactions", json=body)
    assert r.status_code == 201, r.text
    assert r.json()["report"]["passed"] is True
    did: str = r.json()["derivative"]["derivative_id"]
    if approve:
        a = cc.post(f"/v1/cases/{case_id}/artifacts/derivatives/{did}/approve")
        assert a.status_code == 200, a.text
    return did


class Case:
    """The three approved copies (text, record, image) and their rows."""

    def __init__(self, cc: TestClient, case_id: str) -> None:
        _ocr(cc, case_id)
        self.msg, view = _message(cc, case_id)
        self.rec = _record(cc, case_id)
        self.img = _image(cc, case_id)
        at = view["text"].index(TEXT_SECRET)
        span = {"view_sha256": view["view_sha256"], "start": at, "end": at + len(TEXT_SECRET)}
        self.text_id = _copy(cc, case_id, {"ref": self.msg["ref"], "spans": [span]})
        self.rec_id = _copy(cc, case_id, {"ref": self.rec["ref"], "fields": ["badge"]})
        self.img_id = _copy(
            cc, case_id, {"ref": self.img["ref"], "regions": [{"points": WORD_BOX}]}
        )
        self.rows = [self.msg, self.rec, self.img]
        self.ids = [self.text_id, self.rec_id, self.img_id]


def _body(cc: TestClient, case_id: str, c: Case, **more: Any) -> dict[str, Any]:
    return {
        "snapshot_id": _snapshot(cc, case_id),
        "items": [r["ref"] for r in c.rows],
        "include_redacted": c.ids,
        **more,
    }


def _build(cc: TestClient, case_id: str, body: dict[str, Any]) -> dict[str, Any]:
    r = cc.post(f"/v1/cases/{case_id}/exhibit-packages", json=body)
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


def _files(out: dict[str, Any]) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(out["package_base64"]))) as zf:
        return {n: zf.read(n) for n in zf.namelist()}


def test_plan_offers_only_approved_redacted_copies(cc: TestClient, case_id: str) -> None:
    c = Case(cc, case_id)
    pending = _copy(cc, case_id, {"ref": c.rec["ref"], "fields": ["badge", "door"]}, approve=False)
    body = {"snapshot_id": _snapshot(cc, case_id), "items": [r["ref"] for r in c.rows]}
    r = cc.post(f"/v1/cases/{case_id}/exhibit-packages/plan", json=body)
    assert r.status_code == 200, r.text
    got = {x["ref"]["file_id"]: x["redacted_copies"] for x in r.json()["items"]}
    assert [x["derivative_id"] for x in got["E10"]] == [c.text_id]
    assert [x["derivative_id"] for x in got["E8"]] == [c.rec_id]
    assert [x["target"] for x in got["E7"]] == ["image"]
    assert pending not in r.text
    assert all(s not in r.text for s in SECRETS)
    # Revoked: no longer offered.
    assert (
        cc.post(f"/v1/cases/{case_id}/artifacts/derivatives/{c.rec_id}/revoke").status_code == 200
    )
    again = cc.post(f"/v1/cases/{case_id}/exhibit-packages/plan", json=body).json()
    assert [x["redacted_copies"] for x in again["items"] if x["ref"]["file_id"] == "E8"] == [[]]


def test_package_holds_redacted_copies_and_no_secret(
    cc: TestClient, case_id: str, tmp_path: Path
) -> None:
    c = Case(cc, case_id)
    out = _build(cc, case_id, _body(cc, case_id, c))
    assert all(x["ok"] for x in out["checks"]) and "redacted" in {x["name"] for x in out["checks"]}
    files = _files(out)
    assert not [n for n in files if n.startswith("originals/")]
    copies = sorted(n for n in files if n.startswith("derivatives/") and "-redacted-" in n)
    assert len(copies) == 6  # three copies, each with its instructions file
    manifest = json.loads(files["manifest.json"])
    assert manifest["policy"]["n_redacted"] == 3 and manifest["policy"]["n_originals"] == 0
    assert manifest["policy"]["contains_message_text"] is False
    by_target = {}
    for it in manifest["items"]:
        (d,) = [x for x in it["derivatives"] if x["kind"] == "redacted"]
        red = d["redaction"]
        assert red["label"] == LABEL and LABEL in d["label"] and red["passed"] is True
        assert red["original_file_sha256"] == it["ref"]["file_sha256"]
        assert it["original"]["status"] == "not_requested"
        assert red["approval_audit"]["event"] == "derivative_approved"
        assert hashlib.sha256(files[d["path"]]).hexdigest() == d["derivative_sha256"]
        side = json.loads(files[red["sidecar_path"]])
        assert side["original"]["file_sha256"] == it["ref"]["file_sha256"]
        assert side["instructions"] and side["leakage_report"]["passed"] is True
        assert side["leakage_report"]["report_sha256"] == red["report_sha256"]
        assert side["approval_audit"] == red["approval_audit"]
        assert "content" not in side and side["label"] == LABEL
        by_target[red["target"]] = d["path"]
    assert by_target["message"].endswith(".txt") and by_target["image"].endswith(".png")
    assert b"[REDACTED]" in files[by_target["message"]]
    assert b"[REDACTED]" in files[by_target["record"]]
    # The planted secrets are in no file of the package, nor in the whole ZIP.
    zipped = base64.b64decode(out["package_base64"])
    for s in SECRETS:
        for name, data in {**files, "<zip>": zipped}.items():
            assert s.lower().encode() not in data.lower(), (s, name)
    # The viewer shows the copies, labelled, and never the original.
    viewer = files["viewer.html"].decode()
    assert LABEL.replace("—", "&mdash;") in viewer or LABEL in viewer
    assert "[REDACTED]" in viewer and "data:image/png" in viewer
    assert "<script" not in viewer
    # The offline verifier covers the new files, with the recorded hash.
    pkg = tmp_path / out["file_name"]
    pkg.write_bytes(zipped)
    res = exhibit_verify.verify(pkg, out["manifest_sha256"])
    assert res["ok"], res
    red_check = next(x for x in res["checks"] if x["name"] == "redacted")
    assert "3 redacted copies" in red_check["detail"]
    # Recorded with its count.
    ev = [
        e
        for e in cc.get(f"/v1/cases/{case_id}/history").json()["events"]
        if e["event"] == "exhibit_package_created"
    ]
    assert ev[-1]["n_redacted"] == 3 and ev[-1]["n_originals"] == 0


def test_rebuild_is_byte_identical(
    app: Callable[[], TestClient], cc: TestClient, case_id: str
) -> None:
    c = Case(cc, case_id)
    body = _body(cc, case_id, c)
    a = _build(cc, case_id, body)
    b = _build(app(), case_id, body)  # a fresh app over the same case
    assert a["package_base64"] == b["package_base64"]
    assert a["manifest_sha256"] == b["manifest_sha256"]


def test_original_only_when_separately_opted_in(
    cc: TestClient, case_id: str, tmp_path: Path
) -> None:
    c = Case(cc, case_id)
    body = _body(cc, case_id, c, include_originals=[c.img["artifact_id"]])
    out = _build(cc, case_id, body)
    files = _files(out)
    originals = [n for n in files if n.startswith("originals/")]
    assert len(originals) == 1 and originals[0].startswith("originals/E7-")
    # Only the image's original; the message and record originals stay out.
    manifest = json.loads(files["manifest.json"])
    status = {it["ref"]["file_id"]: it["original"]["status"] for it in manifest["items"]}
    assert status == {"E10": "not_requested", "E8": "not_requested", "E7": "included"}
    viewer = files["viewer.html"].decode()
    assert "Original exhibit bytes" in viewer and viewer.count("data:image/png") == 2
    pkg = tmp_path / "p.zip"
    pkg.write_bytes(base64.b64decode(out["package_base64"]))
    assert exhibit_verify.verify(pkg, out["manifest_sha256"])["ok"]
    # An original that nobody opted in to fails the offline check.
    extra = {**files, "originals/E10-abcdef123456.bin": b"x"}
    bad = exhibit_verify.verify_files(extra, [], None)
    assert not bad["ok"]
    assert (
        "original not opted in"
        in next(x for x in bad["checks"] if x["name"] == "redacted")["detail"]
    )


def test_failed_check_blocks_inclusion_with_its_reason(
    cc: TestClient, case_id: str, store_dir: Path
) -> None:
    c = Case(cc, case_id)
    url = f"/v1/cases/{case_id}/exhibit-packages"
    # The copy's instructions no longer give the kept bytes: its checks fail again at build.
    meta = store_dir / case_id / "derivatives" / f"{c.text_id}.redaction.json"
    raw = json.loads(meta.read_bytes())
    raw["instructions"]["spans"] = []
    meta.write_bytes(json.dumps(raw).encode())
    r = cc.post(url, json=_body(cc, case_id, c))
    assert r.status_code == 409, r.text
    err = r.json()
    assert err["code"] == "redacted_check_failed" and c.text_id[:12] in err["message"]
    assert "leakage checks failed" in err["message"] and TEXT_SECRET not in r.text
    # A copy whose bytes changed is refused too, with its reason.
    (path,) = (store_dir / case_id / "derivatives" / "redacted" / "E8").glob(f"{c.rec_id}.bin")
    path.write_bytes(b"{}")
    r = cc.post(url, json={**_body(cc, case_id, c), "include_redacted": [c.rec_id]})
    assert r.status_code == 409 and "changed" in r.json()["message"]
    # Nothing was recorded for a blocked build.
    events = cc.get(f"/v1/cases/{case_id}/history").json()["events"]
    assert not [e for e in events if e["event"] == "exhibit_package_created"]
    # Without the failing copies the build goes ahead.
    ok = _build(cc, case_id, {**_body(cc, case_id, c), "include_redacted": [c.img_id]})
    assert ok["n_items"] == 3


def test_refusals(cc: TestClient, case_id: str) -> None:
    c = Case(cc, case_id)
    pending = _copy(cc, case_id, {"ref": c.rec["ref"], "fields": ["badge", "door"]}, approve=False)
    url = f"/v1/cases/{case_id}/exhibit-packages"
    r = cc.post(url, json={**_body(cc, case_id, c), "include_redacted": [pending]})
    assert r.status_code == 409 and r.json()["code"] in (
        "redacted_not_included",
        "redacted_check_failed",
    )
    # A copy of an item that is not in the selection.
    only_image = {
        "snapshot_id": _snapshot(cc, case_id),
        "items": [c.img["ref"]],
        "include_redacted": [c.text_id],
    }
    r = cc.post(url, json=only_image)
    assert r.status_code == 422 and r.json()["code"] == "include_not_selected"
    r = cc.post(url, json={**only_image, "include_redacted": ["0" * 32]})
    assert r.status_code == 409 and r.json()["code"] == "redacted_not_included"
    r = cc.post(url, json={**only_image, "include_redacted": ["nope"]})
    assert r.status_code == 400


def test_verifier_names_a_changed_redacted_file(cc: TestClient, case_id: str) -> None:
    c = Case(cc, case_id)
    files = _files(_build(cc, case_id, _body(cc, case_id, c)))
    sidecar = next(n for n in files if n.endswith(".redaction.json"))
    changed = {**files, sidecar: files[sidecar] + b" "}
    res = exhibit_verify.verify_files(changed, [], None)
    assert not res["ok"]
    assert any(not x["ok"] and x["name"] in ("checksums", "payload") for x in res["checks"])
    # A consistent rewrite (sums and manifest file entry updated) still fails the redacted check.
    manifest = json.loads(files["manifest.json"])
    new = files[sidecar].replace(b'"passed":true', b'"passed":false')
    assert new != files[sidecar]
    for f in manifest["files"]:
        if f["path"] == sidecar:
            f["sha256"], f["n_bytes"] = hashlib.sha256(new).hexdigest(), len(new)
    rewritten = {**files, sidecar: new}
    rewritten["manifest.json"] = json.dumps(
        manifest, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode()
    rewritten["SHA256SUMS"] = "".join(
        f"{hashlib.sha256(rewritten[n]).hexdigest()}  {n}\n"
        for n in sorted(rewritten)
        if n != "SHA256SUMS"
    ).encode()
    res = exhibit_verify.verify_files(rewritten, [], None)
    assert not res["ok"]
    assert [x["name"] for x in res["checks"] if not x["ok"]] == ["redacted"]
