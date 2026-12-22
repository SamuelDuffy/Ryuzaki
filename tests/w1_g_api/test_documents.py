"""FF04: documents, previews and OCR through the API.

The fixture is `tests/fixtures/synthetic_only/documents` (written by its make_documents.py); every
expected value is read from its `expected.json`, never from the API. The OCR sidecar is the
fixture's deterministic fake OCR (this repository ships no OCR engine), uploaded and approved
through the RP04 derivative store against the scanned page's ref. Synthetic only.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.settings import Settings

from .conftest import FakeClock

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "tests" / "fixtures" / "synthetic_only" / "documents"
EXP: dict[str, Any] = json.loads((DOCS / "expected.json").read_text(encoding="utf-8"))
OCR = (DOCS / "statement-ocr.json").read_bytes()
FILES = {
    "E1": "statement.pdf",
    "E2": "ledger.xlsx",
    "E3": "briefing.pptx",
    "E4": "memo.docx",
    "E5": "encrypted.pdf",
    "E6": "malformed.docx",
    "E7": "locked.docx",
}
SCANNED = EXP["statement.pdf"]["ocr_page_index"]


@pytest.fixture
def audit_path(tmp_path: Path) -> Path:
    return tmp_path / "audit.jsonl"


@pytest.fixture
def cc(
    make_client: Callable[..., TestClient], tmp_path: Path, audit_path: Path, clock: FakeClock
) -> TestClient:
    return make_client(
        settings=Settings(cases_dir=tmp_path / "store"), audit=AuditLog(clock, audit_path)
    )


@pytest.fixture
def case_id(cc: TestClient) -> str:
    r = cc.post("/v1/cases", json={"name": "Documents (synthetic)"})
    assert r.status_code == 201, r.text
    cid: str = r.json()["case_id"]
    for file_id, name in FILES.items():
        r = cc.post(
            f"/v1/cases/{cid}/exhibits",
            files={"file": (name, (DOCS / name).read_bytes(), "application/octet-stream")},
            data={"file_id": file_id},
        )
        assert r.status_code == 201, (name, r.text)
    return cid


def _rows(cc: TestClient, case_id: str, file_id: str) -> list[dict[str, Any]]:
    r = cc.get(f"/v1/cases/{case_id}/artifacts?file_id={file_id}&limit=200")
    assert r.status_code == 200, r.text
    rows: list[dict[str, Any]] = r.json()["rows"]
    return rows


def _structure(cc: TestClient, case_id: str, file_id: str) -> dict[str, Any]:
    r = cc.get(f"/v1/cases/{case_id}/documents/{file_id}/structure")
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def _ocr(cc: TestClient, case_id: str, approve: bool = True) -> dict[str, Any]:
    ref = _rows(cc, case_id, "E1")[SCANNED]["ref"]
    r = cc.post(
        f"/v1/cases/{case_id}/artifacts/derivatives",
        files={"file": ("ocr.json", OCR, "application/json")},
        data={"ref": json.dumps(ref)},
    )
    assert r.status_code == 201, r.text
    d: dict[str, Any] = r.json()
    if approve:
        a = cc.post(f"/v1/cases/{case_id}/artifacts/derivatives/{d['derivative_id']}/approve")
        assert a.status_code == 200, a.text
    return d


def _audit(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


# -- manifest and rows ------------------------------------------------------------------------


def test_documents_are_detected_and_kept_byte_for_byte(cc: TestClient, case_id: str) -> None:
    m = cc.get(f"/v1/cases/{case_id}/manifest").json()
    by = {x["source"]["file_id"]: x for x in m["exhibits"]}
    for file_id, name in FILES.items():
        x = by[file_id]
        assert x["artifact_kind"] == "document", name
        assert x["state"] == "readable", name
        assert x["source"]["file_sha256"] == EXP["files"][name]["sha256"]
        assert x["n_bytes"] == EXP["files"][name]["n_bytes"]
    assert by["E1"]["capabilities"]["reader"] == "document_pdf"
    assert by["E2"]["capabilities"]["reader"] == "document_ooxml"
    assert by["E1"]["n_artifacts"] == len(EXP["statement.pdf"]["pages"])


def test_pdf_pages_carry_their_own_status(cc: TestClient, case_id: str) -> None:
    rows = _rows(cc, case_id, "E1")
    want = EXP["statement.pdf"]["pages"]
    assert [r["ref"]["locator"] for r in rows] == [
        {"kind": "page", "page_index": i, "region": None} for i in range(len(want))
    ]
    for r, w in zip(rows, want, strict=True):
        assert r["kind"] == "document"
        assert r["document"]["status"] == w["status"]
        assert r["document"]["issues"] == w["issues"]
        assert r["document"]["document_status"] == EXP["statement.pdf"]["status"]
    s = _structure(cc, case_id, "E1")
    assert s["status"] == EXP["statement.pdf"]["status"]
    page = s["units"][SCANNED]
    assert [page["image"]["width"], page["image"]["height"]] == want[SCANNED]["image"]
    assert page["ocr"] == "none"
    assert {t["code"] for t in s["issue_text"]} == {c for w in want for c in w["issues"]}


def test_workbook_cells_slides_and_paragraphs(cc: TestClient, case_id: str) -> None:
    cells = _rows(cc, case_id, "E2")
    want = EXP["ledger.xlsx"]["cells"]
    assert [r["document"]["address"] for r in cells] == [c["address"] for c in want]
    assert [r["ref"]["locator"]["native_record_id"] for r in cells] == [
        f"{c['sheet']}!{c['address']}" for c in want
    ]
    slides = _rows(cc, case_id, "E3")
    assert [r["document"]["unit"] for r in slides] == ["slide"] * len(
        EXP["briefing.pptx"]["slides"]
    )
    paras = _rows(cc, case_id, "E4")
    assert [r["document"]["number"] for r in paras] == [
        n for n, _ in EXP["memo.docx"]["paragraphs"]
    ]


def test_encrypted_and_malformed_keep_their_original(cc: TestClient, case_id: str) -> None:
    enc = _rows(cc, case_id, "E5")
    assert [r["document"]["status"] for r in enc] == ["encrypted"] * EXP["encrypted.pdf"]["pages"]
    bad = _rows(cc, case_id, "E6")
    assert len(bad) == 1 and bad[0]["ref"]["locator"] == {"kind": "whole"}
    assert bad[0]["document"]["status"] == "unreadable"
    s = _structure(cc, case_id, "E6")
    assert [[f["part"], f["code"]] for f in s["failures"]] == [EXP["malformed.docx"]["failure"]]
    locked = _rows(cc, case_id, "E7")
    assert locked[0]["document"]["status"] == "encrypted"
    assert locked[0]["document"]["format"] == EXP["locked.docx"]["format"]
    for file_id in ("E5", "E6", "E7"):
        r = cc.post(
            f"/v1/cases/{case_id}/documents/original",
            json={"ref": _rows(cc, case_id, file_id)[0]["ref"]},
        )
        assert r.status_code == 200
        assert r.content == (DOCS / FILES[file_id]).read_bytes()
        assert r.headers["cache-control"] == "no-store"
        assert "attachment" in r.headers["content-disposition"]


# -- audited content --------------------------------------------------------------------------


def test_text_layer_view_is_audited_and_original(
    cc: TestClient, case_id: str, audit_path: Path
) -> None:
    rows = _rows(cc, case_id, "E1")
    r = cc.post(f"/v1/cases/{case_id}/documents/view", json={"ref": rows[0]["ref"]})
    assert r.status_code == 200, r.text
    v = r.json()
    assert v["source"] == "original_text_layer"
    assert [ln["text"] for ln in v["lines"]] == EXP["statement.pdf"]["pages"][0]["lines"]
    assert r.headers["cache-control"] == "no-store"
    third = cc.post(f"/v1/cases/{case_id}/documents/view", json={"ref": rows[2]["ref"]}).json()
    assert third["fonts_missing"] == EXP["statement.pdf"]["pages"][2]["fonts_missing"]
    viewed = [e for e in _audit(audit_path) if e.get("event") == "content_viewed"]
    assert [e["kind"] for e in viewed] == ["document_text", "document_text"]
    assert all(e["artifact_id"] for e in viewed)
    # The audit holds ids and hashes only: no line of the page.
    text = audit_path.read_text()
    assert not any(line in text for line in EXP["statement.pdf"]["pages"][0]["lines"])
    cell = _rows(cc, case_id, "E2")[10]
    got = cc.post(f"/v1/cases/{case_id}/documents/view", json={"ref": cell["ref"]}).json()
    assert got["formula"] == EXP["ledger.xlsx"]["cells"][10]["formula"]
    assert got["text"] == EXP["ledger.xlsx"]["cells"][10]["text"]


def test_page_image_and_failed_page(cc: TestClient, case_id: str, audit_path: Path) -> None:
    rows = _rows(cc, case_id, "E1")
    r = cc.post(f"/v1/cases/{case_id}/documents/page-image", json={"ref": rows[SCANNED]["ref"]})
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert r.headers["content-security-policy"] == "sandbox"
    assert r.content.startswith(b"\x89PNG")
    kinds = [e["kind"] for e in _audit(audit_path) if e.get("event") == "content_viewed"]
    assert kinds == ["document_page_image"]
    # A text page draws no image; a failed page has no text layer but its original remains.
    assert (
        cc.post(
            f"/v1/cases/{case_id}/documents/page-image", json={"ref": rows[0]["ref"]}
        ).status_code
        == 422
    )
    failed = cc.post(f"/v1/cases/{case_id}/documents/view", json={"ref": rows[3]["ref"]}).json()
    assert failed["status"] == "failed" and failed["text"] == ""
    orig = cc.post(f"/v1/cases/{case_id}/documents/original", json={"ref": rows[3]["ref"]})
    assert orig.content == (DOCS / FILES["E1"]).read_bytes()


def test_refs_out_of_range_and_other_cases(cc: TestClient, case_id: str) -> None:
    ref = _rows(cc, case_id, "E1")[0]["ref"]
    for loc, code in (
        ({"kind": "page", "page_index": 99}, "ref_not_found"),
        ({"kind": "record", "record_index": 0}, "locator_unsupported"),
        ({"kind": "image"}, "locator_unsupported"),
    ):
        r = cc.post(f"/v1/cases/{case_id}/documents/view", json={"ref": {**ref, "locator": loc}})
        assert r.json()["code"] == code, loc
    cell = _rows(cc, case_id, "E2")[4]["ref"]
    wrong = {**cell, "locator": {**cell["locator"], "native_record_id": "2!B2"}}
    assert cc.post(f"/v1/cases/{case_id}/artifacts/resolve", json={"ref": wrong}).status_code == 404
    region = [{"x": 0, "y": 0}, {"x": 10, "y": 0}, {"x": 10, "y": 10}]
    ok = {**ref, "locator": {"kind": "page", "page_index": SCANNED, "region": {"points": region}}}
    assert cc.post(f"/v1/cases/{case_id}/artifacts/resolve", json={"ref": ok}).status_code == 200
    no_image = {**ok, "locator": {**ok["locator"], "page_index": 0}}
    assert (
        cc.post(f"/v1/cases/{case_id}/artifacts/resolve", json={"ref": no_image}).status_code == 404
    )


# -- OCR derivative and search enrollment -----------------------------------------------------


def test_page_ocr_is_a_separate_gated_derivative(
    cc: TestClient, case_id: str, audit_path: Path
) -> None:
    d = _ocr(cc, case_id, approve=False)
    assert d["page_index"] == SCANNED and d["status"] == "pending"
    assert _structure(cc, case_id, "E1")["units"][SCANNED]["ocr"] == "pending"
    term = EXP["statement.pdf"]["ocr_words"][-1]
    hits = cc.post(f"/v1/cases/{case_id}/search", json={"query": term}).json()["hits"]
    assert all(h["match_source"] != "derivative:text_ocr" for h in hits), "pending is not searched"
    cc.post(f"/v1/cases/{case_id}/artifacts/derivatives/{d['derivative_id']}/approve")
    view = cc.post(
        f"/v1/cases/{case_id}/documents/ocr", json={"ref": _rows(cc, case_id, "E1")[SCANNED]["ref"]}
    ).json()
    assert view["source"] == "derivative_ocr"
    assert [w["text"] for w in view["words"]] == EXP["statement.pdf"]["ocr_words"]
    assert view["engine"] == json.loads(OCR)["engine"]
    # The original text layer of the scanned page stays empty: OCR never becomes original text.
    orig = cc.post(
        f"/v1/cases/{case_id}/documents/view",
        json={"ref": _rows(cc, case_id, "E1")[SCANNED]["ref"]},
    ).json()
    assert orig["text"] == "" and orig["status"] == "image_only"


def test_search_opens_exact_page_cell_and_distinguishes_ocr(
    cc: TestClient, case_id: str, audit_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    _ocr(cc, case_id)
    caplog.set_level(logging.INFO)
    term = "Marlow"
    r = cc.post(f"/v1/cases/{case_id}/search", json={"query": term})
    assert r.status_code == 200, r.text
    hits = r.json()["hits"]
    got = {
        (h["ref"]["file_id"], json.dumps(h["ref"]["locator"], sort_keys=True), h["match_source"])
        for h in hits
    }
    rows = {f: _rows(cc, case_id, f) for f in ("E1", "E2", "E3", "E4")}

    def loc(file_id: str, i: int) -> str:
        return json.dumps(rows[file_id][i]["ref"]["locator"], sort_keys=True)

    cell_i = next(i for i, c in enumerate(EXP["ledger.xlsx"]["cells"]) if term in str(c["text"]))
    para_i = next(i for i, (_, p) in enumerate(EXP["memo.docx"]["paragraphs"]) if term in p)
    slide_i = next(
        i for i, s in enumerate(EXP["briefing.pptx"]["slides"]) if any(term in t for t in s)
    )
    pages = [
        i
        for i, p in enumerate(EXP["statement.pdf"]["pages"])
        if any(term in ln for ln in p.get("lines", []))
    ]
    want = {("E1", loc("E1", i), "original:text") for i in pages}
    want |= {
        ("E2", loc("E2", cell_i), "original:text"),
        ("E3", loc("E3", slide_i), "original:text"),
        ("E4", loc("E4", para_i), "original:text"),
        ("E1", loc("E1", SCANNED), "derivative:text_ocr"),
    }
    assert got == want
    ocr_hit = next(h for h in hits if h["match_source"] == "derivative:text_ocr")
    assert ocr_hit["derivative"]["engine"] == json.loads(OCR)["engine"]
    assert ocr_hit["regions"][0]["kind"] == "page"
    assert ocr_hit["regions"][0]["page_index"] == SCANNED
    # The hit's region resolves against the page (the scanned image's grid).
    region_ref = {**ocr_hit["ref"], "locator": ocr_hit["regions"][0]}
    assert (
        cc.post(f"/v1/cases/{case_id}/artifacts/resolve", json={"ref": region_ref}).status_code
        == 200
    )
    # Context is audited and returns the original text for original hits.
    ctx = cc.post(
        f"/v1/cases/{case_id}/search/context",
        json={
            "search_id": r.json()["search_id"],
            "artifact_id": next(h for h in hits if h["ref"]["file_id"] == "E2")["artifact_id"],
        },
    )
    assert ctx.status_code == 200, ctx.text
    assert ctx.json()["units"][0]["text"] == EXP["ledger.xlsx"]["cells"][cell_i]["text"]
    assert term not in caplog.text


def test_revoked_page_ocr_leaves_search(cc: TestClient, case_id: str) -> None:
    d = _ocr(cc, case_id)
    term = EXP["statement.pdf"]["ocr_words"][0]
    before = cc.post(f"/v1/cases/{case_id}/search", json={"query": term}).json()["hits"]
    assert any(h["match_source"] == "derivative:text_ocr" for h in before)
    assert (
        cc.post(
            f"/v1/cases/{case_id}/artifacts/derivatives/{d['derivative_id']}/revoke"
        ).status_code
        == 200
    )
    after = cc.post(f"/v1/cases/{case_id}/search", json={"query": term}).json()["hits"]
    assert not any(h["match_source"] == "derivative:text_ocr" for h in after)
    assert _structure(cc, case_id, "E1")["units"][SCANNED]["ocr"] == "none"


def test_ocr_refused_on_text_page_and_wrong_grid(cc: TestClient, case_id: str) -> None:
    rows = _rows(cc, case_id, "E1")
    r = cc.post(
        f"/v1/cases/{case_id}/artifacts/derivatives",
        files={"file": ("ocr.json", OCR, "application/json")},
        data={"ref": json.dumps(rows[0]["ref"])},
    )
    assert r.json()["code"] == "locator_unsupported"
    sc = json.loads(OCR)
    sc["source"]["width"] += 1
    r = cc.post(
        f"/v1/cases/{case_id}/artifacts/derivatives",
        files={"file": ("ocr.json", json.dumps(sc).encode(), "application/json")},
        data={"ref": json.dumps(rows[SCANNED]["ref"])},
    )
    assert r.json()["code"] == "derivative_source_mismatch"


def test_timeline_and_files_views_keep_documents(cc: TestClient, case_id: str) -> None:
    r = cc.get(f"/v1/cases/{case_id}/artifacts?kind=document&limit=200")
    assert r.status_code == 200
    page = r.json()
    n_units = (
        len(EXP["statement.pdf"]["pages"])
        + len(EXP["ledger.xlsx"]["cells"])
        + len(EXP["briefing.pptx"]["slides"])
        + len(EXP["memo.docx"]["paragraphs"])
        + EXP["encrypted.pdf"]["pages"]
        + 2
    )
    assert len(page["rows"]) == n_units
    assert all(r["time_status"] == "not_read" for r in page["rows"])
