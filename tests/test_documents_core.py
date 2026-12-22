"""FF04: the stdlib document readers against the synthetic fixture's truth ledger, plus the
refusals and bounds that never need a fixture file. Synthetic only."""

from __future__ import annotations

import importlib.util
import io
import json
import zipfile
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from ryuzaki_core.documents import (
    DocumentError,
    is_document,
    page_image_bytes,
    read_document,
)
from ryuzaki_core.ingest import artifact_readers

DOCS = Path(__file__).resolve().parent / "fixtures" / "synthetic_only" / "documents"
EXP: dict[str, Any] = json.loads((DOCS / "expected.json").read_text(encoding="utf-8"))


def _make() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ff04_make", DOCS / "make_documents.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _read(name: str) -> Any:
    return read_document((DOCS / name).read_bytes())


def test_fixture_is_deterministic_and_committed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mod = _make()
    monkeypatch.setattr(mod, "OUT", tmp_path)
    mod.main()
    for name in [*EXP["files"], "expected.json"]:
        assert (tmp_path / name).read_bytes() == (DOCS / name).read_bytes(), name


def test_statement_pdf_pages() -> None:
    doc = _read("statement.pdf")
    want = EXP["statement.pdf"]
    assert doc.status == want["status"]
    for u, w in zip(doc.units, want["pages"], strict=True):
        assert (u.kind, u.status, list(u.issues)) == ("page", w["status"], w["issues"])
        if "lines" in w:
            assert [ln.text for ln in u.lines] == w["lines"]
        assert list(u.fonts_missing) == w.get("fonts_missing", [])
    img = doc.units[want["ocr_page_index"]].primary_image()
    assert img is not None and [img.width, img.height] == want["pages"][1]["image"]
    got = page_image_bytes((DOCS / "statement.pdf").read_bytes(), img.obj)
    assert got is not None and got[1] == "image/png"
    # Structure carries no text.
    assert all(u.text == "" and not u.lines for u in doc.structure().units)


def test_ooxml_and_encrypted() -> None:
    cells = _read("ledger.xlsx").units
    assert [(u.number, u.address, u.text, u.formula) for u in cells] == [
        (c["sheet"], c["address"], c["text"], c["formula"]) for c in EXP["ledger.xlsx"]["cells"]
    ]
    slides = _read("briefing.pptx").units
    assert [[ln.text for ln in u.lines] for u in slides] == EXP["briefing.pptx"]["slides"]
    assert [slides[0].width, slides[0].height] == EXP["briefing.pptx"]["size"]
    paras = _read("memo.docx").units
    assert [[u.number, u.text] for u in paras] == EXP["memo.docx"]["paragraphs"]
    assert _read("encrypted.pdf").status == "encrypted"
    locked = _read("locked.docx")
    assert (locked.format, locked.status) == ("office_encrypted", "encrypted")
    bad = _read("malformed.docx")
    assert bad.status == "unreadable"
    assert [[f.part, f.code] for f in bad.failures] == [EXP["malformed.docx"]["failure"]]


def _zip(parts: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for k, v in parts.items():
            z.writestr(k, v)
    return buf.getvalue()


def test_doctype_is_refused_not_expanded() -> None:
    evil = (
        b'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]>'
        b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        b"<w:body><w:p><w:r><w:t>&b;</w:t></w:r></w:p></w:body></w:document>"
    )
    doc = read_document(_zip({"[Content_Types].xml": b"<Types/>", "word/document.xml": evil}))
    assert doc.status == "unreadable"
    assert [f.code for f in doc.failures] == ["xml_doctype_refused"]


def test_inflation_ratio_is_bounded() -> None:
    huge = b"<x>" + b"a" * (8 * 1024 * 1024) + b"</x>"
    doc = read_document(_zip({"[Content_Types].xml": b"<Types/>", "word/document.xml": huge}))
    assert [f.code for f in doc.failures] == ["limit_exceeded"]


def test_one_bad_slide_leaves_the_others() -> None:
    data = (DOCS / "briefing.pptx").read_bytes()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        parts = {n: z.read(n) for n in z.namelist()}
    parts["ppt/slides/slide1.xml"] = parts["ppt/slides/slide1.xml"][:40]
    doc = read_document(_zip(parts))
    assert doc.status == "partial"
    assert [u.status for u in doc.units] == ["failed", "text"]
    assert doc.units[0].issues == ("malformed_xml",)


def test_non_documents_are_refused_and_detection_is_by_magic() -> None:
    assert not is_document(b"PK\x03\x04 not really a zip")
    assert not is_document(_zip({"readme.txt": b"hello"}))
    with pytest.raises(DocumentError):
        read_document(_zip({"readme.txt": b"hello"}))
    assert (
        artifact_readers.detect_reader((DOCS / "statement.pdf").read_bytes()).name == "document_pdf"
    )
    assert (
        artifact_readers.detect_reader((DOCS / "locked.docx").read_bytes()).name == "document_ooxml"
    )
    assert artifact_readers.detect_reader(_zip({"a.txt": b"x"})).name == "unsupported"


def test_truncated_pdf_still_reads_what_it_can() -> None:
    data = (DOCS / "statement.pdf").read_bytes()
    doc = read_document(data[: len(data) // 2])
    assert doc.format == "pdf"
    assert doc.status in ("partial", "unreadable", "read")
    garbage = read_document(b"%PDF-1.4\n" + bytes(range(256)) * 4)
    assert garbage.status == "unreadable" and garbage.units == ()
