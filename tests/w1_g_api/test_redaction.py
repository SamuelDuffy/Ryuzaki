"""RP10: redacted derivatives and leakage checks.

The case is the Harbour Dispatch demo (E1-E6) plus harbour_mixed (E7 PNG with its OCR sidecar,
E8 device log, E9 unsupported, E10 chat), seeded through the API. The planted secrets are read
from the fixture: a phrase of one E10 message, the badge of one E8 record and the OCR word box
of one E7 word. E11 (built here, synthetic) holds a contact value twice, for an incomplete text
redaction. Synthetic only.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import logging
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings
from textstyle_core.ingest.image_redact import chunk_types

from .conftest import FakeClock

ROOT = Path(__file__).resolve().parents[2]
MIXED = ROOT / "tests" / "fixtures" / "synthetic_only" / "harbour_mixed"
EXPECTED: dict[str, Any] = json.loads((MIXED / "expected.json").read_text(encoding="utf-8"))
OCR_BYTES = (MIXED / "E7-ocr.json").read_bytes()
OCR = json.loads(OCR_BYTES)
CHAT = json.loads((MIXED / "E10-dispatch-notes.json").read_text(encoding="utf-8"))
CSV_ROWS = [
    line.split(",")
    for line in (MIXED / "E8-door-controller.csv").read_text(encoding="utf-8").splitlines()
]

# The planted secrets, taken from the fixture.
TEXT_MSG = next(m for m in CHAT["messages"] if "Skerrin berth" in m["content"])
TEXT_SECRET = "Skerrin berth"
RECORD_INDEX = 2  # DC-0003
BADGE = CSV_ROWS[0].index("badge")
RECORD_SECRET = CSV_ROWS[1 + RECORD_INDEX][BADGE]
WORD = OCR["words"][0]
IMAGE_SECRET = WORD["text"]
WORD_BOX = [{"x": p["x"], "y": p["y"]} for p in WORD["polygon"]]
CONTACT = "+1-555-0142"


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
def audit_path(tmp_path: Path) -> Path:
    return tmp_path / "audit.jsonl"


@pytest.fixture
def app(
    make_client: Callable[..., TestClient], store_dir: Path, audit_path: Path, clock: FakeClock
) -> Callable[[], TestClient]:
    def factory() -> TestClient:
        return make_client(
            settings=Settings(cases_dir=store_dir), audit=AuditLog(clock, audit_path)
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


def _view(cc: TestClient, case_id: str, ref: dict[str, Any]) -> dict[str, Any]:
    r = cc.post(f"/v1/cases/{case_id}/artifacts/view", json={"ref": ref})
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def _message(cc: TestClient, case_id: str, file_id: str, needle: str) -> tuple[Any, Any]:
    for row in _rows(cc, case_id, file_id):
        if row["kind"] != "message":
            continue
        view = _view(cc, case_id, row["ref"])["message"]
        if needle in view["text"]:
            return row["ref"], view
    raise AssertionError("message not found")


def _span(view: dict[str, Any], value: str, nth: int = 0) -> dict[str, Any]:
    text: str = view["text"]
    at = -1
    for _ in range(nth + 1):
        at = text.index(value, at + 1)
    return {"view_sha256": view["view_sha256"], "start": at, "end": at + len(value)}


def _record_ref(cc: TestClient, case_id: str) -> dict[str, Any]:
    rows = [r for r in _rows(cc, case_id, "E8") if r["kind"] == "record"]
    ref: dict[str, Any] = next(
        r["ref"] for r in rows if r["ref"]["locator"]["record_index"] == RECORD_INDEX
    )
    return ref


def _image_ref(cc: TestClient, case_id: str) -> dict[str, Any]:
    ref: dict[str, Any] = _rows(cc, case_id, "E7")[0]["ref"]
    return ref


def _ocr(cc: TestClient, case_id: str) -> None:
    r = cc.post(
        f"/v1/cases/{case_id}/artifacts/derivatives",
        files={"file": ("sidecar.json", OCR_BYTES, "application/json")},
        data={"ref": json.dumps(_image_ref(cc, case_id))},
    )
    assert r.status_code == 201, r.text
    did = r.json()["derivative_id"]
    assert cc.post(f"/v1/cases/{case_id}/artifacts/derivatives/{did}/approve").status_code == 200


def _redact(cc: TestClient, case_id: str, body: dict[str, Any], status: int = 201) -> Any:
    r = cc.post(f"/v1/cases/{case_id}/redactions", json=body)
    assert r.status_code == status, r.text
    if status == 201:
        assert r.headers["cache-control"] == "no-store"
    return r.json()


def _approve(cc: TestClient, case_id: str, did: str) -> Any:
    return cc.post(f"/v1/cases/{case_id}/artifacts/derivatives/{did}/approve")


def _export(cc: TestClient, case_id: str, did: str) -> Any:
    return cc.post(f"/v1/cases/{case_id}/redactions/{did}/export")


def _checks(red: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {c["check_id"]: c for c in red["report"]["checks"]}


def _search_hits(cc: TestClient, case_id: str, query: str) -> list[dict[str, Any]]:
    r = cc.post(f"/v1/cases/{case_id}/search", json={"query": f'"{query}"'})
    assert r.status_code == 200, r.text
    hits: list[dict[str, Any]] = r.json()["hits"]
    return hits


def _add_chat(cc: TestClient, case_id: str, file_id: str, content: str) -> None:
    chat = copy.deepcopy(CHAT)
    chat["messages"] = [{**CHAT["messages"][0], "content": content}]
    raw = json.dumps(chat).encode()
    r = cc.post(
        f"/v1/cases/{case_id}/files",
        files={"file": (f"{file_id}.json", raw, "application/json")},
        data={"file_id": file_id},
    )
    assert r.status_code == 201, r.text


# -- the three kinds, end to end --------------------------------------------------------------


def test_text_redaction_is_absent_from_copy_export_and_search(
    cc: TestClient, case_id: str, store_dir: Path
) -> None:
    original = (store_dir / case_id / "files" / "E10.bin").read_bytes()
    ref, view = _message(cc, case_id, "E10", TEXT_SECRET)
    red = _redact(cc, case_id, {"ref": ref, "spans": [_span(view, TEXT_SECRET)]})
    d = red["derivative"]
    assert d["kind"] == "redacted" and d["status"] == "pending" and red["target"] == "message"
    assert red["report"]["passed"] is True and red["report"]["n_values"] == 1
    checks = _checks(red)
    for c in ("content", "bytes", "metadata", "alt_text", "file_names", "search_words"):
        assert checks[c]["status"] == "pass" and checks[c]["n_checked"] == 1, c
    assert checks["case_index"]["n_found"] == 0
    assert TEXT_SECRET.lower() not in json.dumps(red).lower()

    content = cc.post(f"/v1/cases/{case_id}/redactions/{d['derivative_id']}/content").json()
    assert TEXT_SECRET.lower() not in content["text"].lower()
    assert "[REDACTED]" in content["text"]
    assert content["text"].replace("[REDACTED]", TEXT_SECRET) == view["text"]

    # Not exported before approval; approved, the export holds no secret.
    assert _export(cc, case_id, d["derivative_id"]).status_code == 409
    assert _approve(cc, case_id, d["derivative_id"]).status_code == 200
    r = _export(cc, case_id, d["derivative_id"])
    assert r.status_code == 200, r.text
    assert TEXT_SECRET.lower() not in r.text.lower()
    assert "attachment" in r.headers["content-disposition"]
    pkg = r.json()
    assert pkg["source"]["file_sha256"] == hashlib.sha256(original).hexdigest()
    assert pkg["derivative"]["approved_seq"] is not None
    assert pkg["leakage_report"]["passed"] is True

    # Search: the original still matches; nothing points into the copy.
    hits = _search_hits(cc, case_id, TEXT_SECRET)
    assert hits and all(
        (h.get("derivative") or {}).get("derivative_id") != d["derivative_id"] for h in hits
    )
    assert all((h["ref"].get("derivative") or {}).get("kind") != "redacted" for h in hits)
    # The original is never written to.
    assert (store_dir / case_id / "files" / "E10.bin").read_bytes() == original


def test_record_field_redaction(cc: TestClient, case_id: str) -> None:
    ref = _record_ref(cc, case_id)
    red = _redact(cc, case_id, {"ref": ref, "fields": ["badge"]})
    assert red["report"]["passed"] is True and red["target"] == "record"
    did = red["derivative"]["derivative_id"]
    content = cc.post(f"/v1/cases/{case_id}/redactions/{did}/content").json()
    cells = {c["column"]: c["value"] for c in content["cells"]}
    assert cells["badge"] == "[REDACTED]"
    assert RECORD_SECRET not in json.dumps(content)
    assert _approve(cc, case_id, did).status_code == 200
    r = _export(cc, case_id, did)
    assert r.status_code == 200 and RECORD_SECRET not in r.text
    # The native record id stays out of the package (only the ordinal is kept).
    assert "native_record_id" not in r.text


def test_image_region_redaction(cc: TestClient, case_id: str, store_dir: Path) -> None:
    _ocr(cc, case_id)
    red = _redact(cc, case_id, {"ref": _image_ref(cc, case_id), "regions": [{"points": WORD_BOX}]})
    checks = _checks(red)
    assert red["report"]["passed"] is True, checks
    assert red["report"]["n_values"] == 1  # the one OCR word the region covers
    assert checks["pixels"]["status"] == "pass" and checks["pixels"]["n_checked"] > 0
    assert checks["png_chunks"]["n_found"] == 0
    assert checks["ocr_words"]["n_checked"] == 1 and checks["ocr_words"]["n_found"] == 0
    did = red["derivative"]["derivative_id"]
    png = cc.post(f"/v1/cases/{case_id}/redactions/{did}/image")
    assert png.status_code == 200 and png.headers["content-type"] == "image/png"
    assert png.headers["content-security-policy"] == "sandbox"
    # The original's EXIF chunk is gone from the copy.
    original = (store_dir / case_id / "files" / "E7.bin").read_bytes()
    assert "eXIf" in chunk_types(original)
    assert chunk_types(png.content) == ["IHDR", "IDAT", "IEND"]
    assert _approve(cc, case_id, did).status_code == 200
    r = _export(cc, case_id, did)
    assert r.status_code == 200
    pkg = r.json()
    pkg["content"].pop("png_base64")
    assert IMAGE_SECRET.lower() not in json.dumps(pkg).lower()


# -- incomplete redactions fail and can't be approved -----------------------------------------


def test_incomplete_text_redaction_fails_and_is_not_approved(cc: TestClient, case_id: str) -> None:
    _add_chat(cc, case_id, "E11", f"Call {CONTACT} now, or {CONTACT} after nine.")
    ref, view = _message(cc, case_id, "E11", CONTACT)
    red = _redact(cc, case_id, {"ref": ref, "spans": [_span(view, CONTACT)]})
    checks = _checks(red)
    assert red["report"]["passed"] is False
    assert checks["content"]["status"] == "fail" and checks["content"]["n_found"] == 1
    assert checks["search_words"]["status"] == "fail"
    assert checks["search_substring"]["status"] == "fail"
    assert CONTACT not in json.dumps(red)
    did = red["derivative"]["derivative_id"]
    r = _approve(cc, case_id, did)
    assert r.status_code == 409 and r.json()["code"] == "leakage_check_failed"
    listed = cc.get(f"/v1/cases/{case_id}/redactions").json()["redactions"]
    assert (
        next(x for x in listed if x["derivative"]["derivative_id"] == did)["derivative"]["status"]
        == "pending"
    )
    assert _export(cc, case_id, did).status_code == 409
    # Both occurrences redacted: it passes.
    full = _redact(
        cc, case_id, {"ref": ref, "spans": [_span(view, CONTACT), _span(view, CONTACT, 1)]}
    )
    assert full["report"]["passed"] is True
    assert _approve(cc, case_id, full["derivative"]["derivative_id"]).status_code == 200


def test_incomplete_image_region_fails(cc: TestClient, case_id: str) -> None:
    _ocr(cc, case_id)
    half = [{"x": WORD_BOX[0]["x"], "y": WORD_BOX[0]["y"]}, {"x": 60, "y": WORD_BOX[0]["y"]}]
    half += [{"x": 60, "y": WORD_BOX[2]["y"]}, {"x": WORD_BOX[0]["x"], "y": WORD_BOX[2]["y"]}]
    red = _redact(cc, case_id, {"ref": _image_ref(cc, case_id), "regions": [{"points": half}]})
    checks = _checks(red)
    assert red["report"]["passed"] is False
    assert checks["ocr_words"]["status"] == "fail" and checks["ocr_words"]["n_found"] == 1
    assert checks["pixels"]["status"] == "pass"
    did = red["derivative"]["derivative_id"]
    assert _approve(cc, case_id, did).json()["code"] == "leakage_check_failed"


def test_tampered_copy_fails_the_recheck(cc: TestClient, case_id: str, store_dir: Path) -> None:
    ref, view = _message(cc, case_id, "E10", TEXT_SECRET)
    red = _redact(cc, case_id, {"ref": ref, "spans": [_span(view, TEXT_SECRET)]})
    did = red["derivative"]["derivative_id"]
    (path,) = (store_dir / case_id / "derivatives" / "redacted" / "E10").glob(f"{did}.bin")
    path.write_bytes(view["text"].encode())  # the unredacted text
    again = cc.post(f"/v1/cases/{case_id}/redactions/{did}/check").json()
    checks = _checks(again)
    assert again["report"]["passed"] is False
    assert checks["derivative_matches"]["status"] == "fail"
    assert checks["content"]["status"] == "fail" and checks["bytes"]["status"] == "fail"
    assert _approve(cc, case_id, did).status_code == 409


# -- revoke, determinism, deletion ------------------------------------------------------------


def test_revoke_removes_the_copy(cc: TestClient, case_id: str, store_dir: Path) -> None:
    ref = _record_ref(cc, case_id)
    red = _redact(cc, case_id, {"ref": ref, "fields": ["badge"]})
    did = red["derivative"]["derivative_id"]
    assert _approve(cc, case_id, did).status_code == 200
    r = cc.post(f"/v1/cases/{case_id}/artifacts/derivatives/{did}/revoke")
    assert r.status_code == 200 and r.json()["status"] == "revoked"
    assert not list((store_dir / case_id / "derivatives" / "redacted" / "E8").glob(f"{did}*"))
    (listed,) = cc.get(f"/v1/cases/{case_id}/redactions").json()["redactions"]
    assert listed["available"] is False and listed["derivative"]["revoked_seq"] is not None
    assert cc.post(f"/v1/cases/{case_id}/redactions/{did}/content").status_code == 409
    assert _export(cc, case_id, did).status_code == 409
    events = [e["event"] for e in cc.get(f"/v1/cases/{case_id}/history").json()["events"]]
    assert {"derivative_added", "derivative_approved", "derivative_revoked"} <= set(events)
    # The same instructions make a new copy (another id, the same bytes).
    again = _redact(cc, case_id, {"ref": ref, "fields": ["badge"]})
    assert again["derivative"]["derivative_id"] != did
    assert again["derivative"]["derivative_sha256"] == red["derivative"]["derivative_sha256"]
    # A live copy with the same instructions is refused.
    _redact(cc, case_id, {"ref": ref, "fields": ["badge"]}, status=409)


def test_report_is_deterministic(
    app: Callable[[], TestClient], cc: TestClient, case_id: str
) -> None:
    _ocr(cc, case_id)
    red = _redact(cc, case_id, {"ref": _image_ref(cc, case_id), "regions": [{"points": WORD_BOX}]})
    did = red["derivative"]["derivative_id"]
    again = app().post(f"/v1/cases/{case_id}/redactions/{did}/check").json()
    assert again["report"] == red["report"]
    assert again["report"]["check_revision"] == "1"


def test_copy_goes_with_its_exhibit_and_case(cc: TestClient, case_id: str, store_dir: Path) -> None:
    red = _redact(cc, case_id, {"ref": _record_ref(cc, case_id), "fields": ["badge"]})
    did = red["derivative"]["derivative_id"]
    assert cc.delete(f"/v1/cases/{case_id}/files/E8").status_code in (200, 204)
    assert not (store_dir / case_id / "derivatives" / "redacted" / "E8").exists()
    checked = cc.post(f"/v1/cases/{case_id}/redactions/{did}/check").json()
    assert checked["report"]["passed"] is False and checked["available"] is False
    assert _approve(cc, case_id, did).status_code == 409
    assert cc.delete(f"/v1/cases/{case_id}").status_code in (200, 204)
    assert not (store_dir / case_id).exists()


# -- refusals ---------------------------------------------------------------------------------


def test_refusals(cc: TestClient, case_id: str) -> None:
    ref, view = _message(cc, case_id, "E10", TEXT_SECRET)
    span = _span(view, TEXT_SECRET)

    def code(body: dict[str, Any], status: int) -> str:
        r = cc.post(f"/v1/cases/{case_id}/redactions", json=body)
        assert r.status_code == status, r.text
        assert TEXT_SECRET not in r.text
        c: str = r.json()["code"]
        return c

    assert code({"ref": ref, "spans": [{**span, "view_sha256": "0" * 64}]}, 409) == "view_changed"
    assert code({"ref": ref, "spans": [{**span, "end": 10_000}]}, 422) == "span_out_of_range"
    assert code({"ref": ref, "fields": ["badge"]}, 422) == "instructions_unsupported"
    assert code({"ref": ref}, 422) == "instructions_unsupported"
    rec = _record_ref(cc, case_id)
    assert code({"ref": rec, "fields": ["nope"]}, 422) == "field_unknown"
    img = _image_ref(cc, case_id)
    far = [{"x": 0, "y": 0}, {"x": 9999, "y": 0}, {"x": 0, "y": 10}]
    assert code({"ref": img, "regions": [{"points": far}]}, 422) == "region_out_of_range"
    assert code({"ref": {**ref, "case_id": "c" * 32}, "spans": [span]}, 422) == "ref_other_case"
    other = _rows(cc, case_id, "E9")[0]["ref"]
    assert code({"ref": other, "regions": [{"points": WORD_BOX}]}, 422) == "locator_unsupported"


def test_no_secret_in_logs_trail_or_metadata(
    cc: TestClient,
    case_id: str,
    store_dir: Path,
    audit_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    _ocr(cc, case_id)
    ref, view = _message(cc, case_id, "E10", TEXT_SECRET)
    made = [
        _redact(cc, case_id, {"ref": ref, "spans": [_span(view, TEXT_SECRET)]}),
        _redact(cc, case_id, {"ref": _record_ref(cc, case_id), "fields": ["badge"]}),
        _redact(cc, case_id, {"ref": _image_ref(cc, case_id), "regions": [{"points": WORD_BOX}]}),
    ]
    for red in made:
        did = red["derivative"]["derivative_id"]
        assert _approve(cc, case_id, did).status_code == 200
        assert _export(cc, case_id, did).status_code == 200
    logs = "\n".join(r.getMessage() for r in caplog.records).lower()
    trail = audit_path.read_text(encoding="utf-8").lower()
    listed = cc.get(f"/v1/cases/{case_id}/redactions").text.lower()
    meta = "\n".join(
        p.read_text(encoding="utf-8").lower()
        for p in (store_dir / case_id / "derivatives").glob("*.redaction.json")
    )
    for secret in (TEXT_SECRET, RECORD_SECRET):
        for where in (logs, trail, listed, meta):
            assert secret.lower() not in where
    # The OCR word is only in the OCR sidecar, never in redaction metadata.
    assert IMAGE_SECRET.lower() not in meta and IMAGE_SECRET.lower() not in listed
