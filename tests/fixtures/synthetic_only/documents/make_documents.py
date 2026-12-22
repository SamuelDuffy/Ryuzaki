"""Writes the synthetic FF04 document fixture next to this file (deterministic; synthetic only).

    uv run python tests/fixtures/synthetic_only/documents/make_documents.py

- statement.pdf: four pages. 1: a text layer in Helvetica (standard). 2: a scanned page (one
  8-bit gray Flate image of block letters, no text layer). 3: text in a TrueType font that is
  not embedded (the missing-font case). 4: a corrupt content stream (fails alone).
- statement-ocr.json: the deterministic fake OCR of page 2's image (method `ocr`, engine
  `fixture-fake-ocr`): the words drawn, each with its box on the image's pixel grid. It stands
  in for a pinned local OCR engine, which this repository does not ship.
- encrypted.pdf: a one-page PDF whose trailer has /Encrypt (its content is not decrypted).
- ledger.xlsx: two sheets with shared strings, numbers and a formula.
- briefing.pptx: two slides with positioned text.
- memo.docx: four paragraphs.
- malformed.docx: `word/document.xml` is cut short (malformed XML).
- locked.docx: a compound-file header with an `EncryptionInfo` stream name (an encrypted Office
  file as detection sees it; synthetic, not a real encrypted package).
- expected.json: the truth ledger (hashes, units, statuses, issues, searchable terms).
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
import zlib
from pathlib import Path

OUT = Path(__file__).resolve().parent
ZIP_TIME = (2026, 1, 2, 3, 4, 6)

# -- a tiny block font for the scanned page ---------------------------------------------------

GLYPHS = {
    "A": ["01110", "10001", "10001", "11111", "10001", "10001", "10001"],
    "C": ["01111", "10000", "10000", "10000", "10000", "10000", "01111"],
    "D": ["11110", "10001", "10001", "10001", "10001", "10001", "11110"],
    "E": ["11111", "10000", "10000", "11110", "10000", "10000", "11111"],
    "F": ["11111", "10000", "10000", "11110", "10000", "10000", "10000"],
    "H": ["10001", "10001", "10001", "11111", "10001", "10001", "10001"],
    "I": ["11111", "00100", "00100", "00100", "00100", "00100", "11111"],
    "L": ["10000", "10000", "10000", "10000", "10000", "10000", "11111"],
    "M": ["10001", "11011", "10101", "10101", "10001", "10001", "10001"],
    "N": ["10001", "11001", "10101", "10011", "10001", "10001", "10001"],
    "O": ["01110", "10001", "10001", "10001", "10001", "10001", "01110"],
    "P": ["11110", "10001", "10001", "11110", "10000", "10000", "10000"],
    "R": ["11110", "10001", "10001", "11110", "10100", "10010", "10001"],
    "S": ["01111", "10000", "10000", "01110", "00001", "00001", "11110"],
    "T": ["11111", "00100", "00100", "00100", "00100", "00100", "00100"],
    "W": ["10001", "10001", "10001", "10101", "10101", "10101", "01010"],
    "1": ["00100", "01100", "00100", "00100", "00100", "00100", "01110"],
    "4": ["00010", "00110", "01010", "10010", "11111", "00010", "00010"],
    "7": ["11111", "00001", "00010", "00100", "01000", "01000", "01000"],
    "-": ["00000", "00000", "00000", "11111", "00000", "00000", "00000"],
}
SCALE = 6
ADVANCE = 6 * SCALE
SCAN_W, SCAN_H = 640, 240
SCAN_LINES = [(40, 50, "TRANSFER RECEIPT"), (40, 140, "HD-4471 MARLOW")]


def scanned_page() -> tuple[bytes, list[dict[str, object]]]:
    """The page image (8-bit gray rows) and the fake OCR words with their pixel boxes."""
    px = bytearray(b"\xf4" * (SCAN_W * SCAN_H))
    words: list[dict[str, object]] = []
    for x0, y0, line in SCAN_LINES:
        x = x0
        for word in line.split(" "):
            wx = x
            for ch in word:
                for r, bits in enumerate(GLYPHS[ch]):
                    for c, bit in enumerate(bits):
                        if bit == "1":
                            for dy in range(SCALE):
                                row = (y0 + r * SCALE + dy) * SCAN_W
                                for dx in range(SCALE):
                                    px[row + x + c * SCALE + dx] = 0x18
                x += ADVANCE
            x1, y1 = x - SCALE, y0 + 7 * SCALE
            words.append(
                {
                    "text": word,
                    "polygon": [
                        {"x": wx, "y": y0},
                        {"x": x1, "y": y0},
                        {"x": x1, "y": y1},
                        {"x": wx, "y": y1},
                    ],
                }
            )
            x += ADVANCE
    return bytes(px), words


# -- PDF --------------------------------------------------------------------------------------


def pdf(objects: list[bytes], trailer_extra: bytes = b"") -> bytes:
    """Objects 1..n (object 1 is the catalog) with a correct xref table."""
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R %s>>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        trailer_extra,
        xref,
    )
    return bytes(out)


def stream(body: bytes, extra: bytes = b"", flate: bool = True) -> bytes:
    data = zlib.compress(body, 9) if flate else body
    filt = b" /Filter /FlateDecode" if flate else b""
    return b"<< /Length %d%s%s >>\nstream\n" % (len(data), filt, extra) + data + b"\nendstream"


STATEMENT_P1 = [
    "Harbour Dispatch Ltd - account statement (synthetic)",
    "Account HD-4471 opening balance 1,200.00",
    "Transfer to Marlow Freight 350.00",
    "Closing balance 850.00",
]
STATEMENT_P3 = ["Signed for Marlow Freight at the north gate", "Courier reference QX-208"]


def text_ops(lines: list[str], font: bytes, x: int, y: int, size: int) -> bytes:
    def esc(s: str) -> bytes:
        return (
            s.encode("cp1252").replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
        )

    ops = b"BT %s %d Tf %d TL %d %d Td\n" % (font, size, size + 6, x, y)
    for i, line in enumerate(lines):
        ops += (b"T* " if i else b"") + b"(" + esc(line) + b") Tj\n"
    return ops + b"ET\n"


def statement() -> tuple[bytes, list[dict[str, object]]]:
    pixels, words = scanned_page()
    page_box = b"/MediaBox [0 0 612 792]"
    p1 = text_ops(STATEMENT_P1, b"/F1", 72, 720, 12)
    # The scan fills a 480 x 180 pt box near the top of page 2.
    p2 = b"q 480 0 0 180 66 560 cm /Im1 Do Q\n"
    p3 = text_ops(STATEMENT_P3, b"/F2", 72, 700, 14)
    corrupt = (
        b"<< /Length 24 /Filter /FlateDecode >>\nstream\n"
        + b"\x78\x9c"
        + b"\xff" * 22
        + b"\nendstream"
    )
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R 4 0 R 5 0 R 6 0 R] /Count 4 " + page_box + b" >>",
        b"<< /Type /Page /Parent 2 0 R /Contents 7 0 R /Resources << /Font << /F1 11 0 R >> >> >>",
        b"<< /Type /Page /Parent 2 0 R /Contents 8 0 R /Resources << /XObject << /Im1 10 0 R >> >> >>",
        b"<< /Type /Page /Parent 2 0 R /Contents 9 0 R /Resources << /Font << /F2 12 0 R >> >> >>",
        b"<< /Type /Page /Parent 2 0 R /Contents 14 0 R /Resources << >> >>",
        stream(p1),
        stream(p2),
        stream(p3),
        stream(
            pixels,
            b" /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceGray"
            b" /BitsPerComponent 8" % (SCAN_W, SCAN_H),
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /TrueType /BaseFont /HarbourSerifSynthetic /FirstChar 32"
        b" /LastChar 126 /Encoding /WinAnsiEncoding /FontDescriptor 13 0 R >>",
        b"<< /Type /FontDescriptor /FontName /HarbourSerifSynthetic /Flags 34"
        b" /FontBBox [0 -200 1000 900] /ItalicAngle 0 /Ascent 900 /Descent -200"
        b" /CapHeight 700 /StemV 80 >>",
        corrupt,
    ]
    return pdf(objs), words


def encrypted_pdf() -> bytes:
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 /MediaBox [0 0 612 792] >>",
        b"<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>",
        stream(b"\x13\x37 synthetic ciphertext stand-in \x00\x01", flate=False),
        b"<< /Filter /Standard /V 2 /R 3 /Length 128 /O <00> /U <00> /P -4 >>",
    ]
    return pdf(
        objs,
        b"/Encrypt 5 0 R /ID [<00112233445566778899aabbccddeeff> <00112233445566778899aabbccddeeff>] ",
    )


# -- OOXML ------------------------------------------------------------------------------------

CT = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
RELS_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
DOC_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def package(parts: dict[str, str | bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, body in parts.items():
            info = zipfile.ZipInfo(name, ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, body.encode() if isinstance(body, str) else body)
    return buf.getvalue()


def rels(items: list[tuple[str, str, str]]) -> str:
    body = "".join(f'<Relationship Id="{i}" Type="{t}" Target="{g}"/>' for i, t, g in items)
    return CT + f'<Relationships xmlns="{RELS_NS}">{body}</Relationships>'


def content_types(overrides: dict[str, str]) -> str:
    o = "".join(f'<Override PartName="/{p}" ContentType="{c}"/>' for p, c in overrides.items())
    return (
        CT
        + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        + '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        + '<Default Extension="xml" ContentType="application/xml"/>'
        + o
        + "</Types>"
    )


MEMO = [
    "Memo: dock rota for the week (synthetic)",
    "",
    "Marlow Freight collects the HD-4471 consignment on Tuesday.",
    "The north gate log is kept by the night supervisor.",
    "Questions go to the harbour office.",
]
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def docx(paragraphs: list[str], truncate: bool = False) -> bytes:
    body = "".join(f'<w:p><w:r><w:t xml:space="preserve">{p}</w:t></w:r></w:p>' for p in paragraphs)
    doc = CT + f'<w:document xmlns:w="{W_NS}"><w:body>{body}</w:body></w:document>'
    if truncate:
        doc = doc[: len(doc) // 2]
    return package(
        {
            "[Content_Types].xml": content_types(
                {
                    "word/document.xml": "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
                }
            ),
            "_rels/.rels": rels([("rId1", DOC_REL + "/officeDocument", "word/document.xml")]),
            "word/document.xml": doc,
        }
    )


S_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
LEDGER_STRINGS = ["Date", "Payee", "Amount", "Marlow Freight", "HD-4471 deposit", "Total"]
LEDGER: list[tuple[int, str, str, int | str, str | None]] = [
    # (sheet, address, kind, value, formula)
    (1, "A1", "s", 0, None),
    (1, "B1", "s", 1, None),
    (1, "C1", "s", 2, None),
    (1, "A2", "n", "46023", None),
    (1, "B2", "s", 3, None),
    (1, "C2", "n", "350", None),
    (1, "A3", "n", "46024", None),
    (1, "B3", "s", 4, None),
    (1, "C3", "n", "1200.5", None),
    (1, "B4", "s", 5, None),
    (1, "C4", "n", "1550.5", "SUM(C2:C3)"),
    (2, "A1", "inline", "Checked against the HD-4471 statement", None),
]


def xlsx() -> bytes:
    sheets: dict[int, list[str]] = {1: [], 2: []}
    for sheet, addr, kind, value, formula in LEDGER:
        f = f"<f>{formula}</f>" if formula else ""
        if kind == "s":
            sheets[sheet].append(f'<c r="{addr}" t="s"><v>{value}</v></c>')
        elif kind == "inline":
            sheets[sheet].append(f'<c r="{addr}" t="inlineStr"><is><t>{value}</t></is></c>')
        else:
            sheets[sheet].append(f'<c r="{addr}">{f}<v>{value}</v></c>')

    def ws(cells: list[str]) -> str:
        return (
            CT
            + f'<worksheet xmlns="{S_NS}"><sheetData><row>{"".join(cells)}</row></sheetData></worksheet>'
        )

    sst = "".join(f"<si><t>{s}</t></si>" for s in LEDGER_STRINGS)
    return package(
        {
            "[Content_Types].xml": content_types(
                {
                    "xl/workbook.xml": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
                }
            ),
            "_rels/.rels": rels([("rId1", DOC_REL + "/officeDocument", "xl/workbook.xml")]),
            "xl/workbook.xml": CT
            + f'<workbook xmlns="{S_NS}" xmlns:r="{DOC_REL}"><sheets>'
            + '<sheet name="Ledger" sheetId="1" r:id="rId1"/><sheet name="Checks" sheetId="2" r:id="rId2"/>'
            + "</sheets></workbook>",
            "xl/_rels/workbook.xml.rels": rels(
                [
                    ("rId1", DOC_REL + "/worksheet", "worksheets/sheet1.xml"),
                    ("rId2", DOC_REL + "/worksheet", "worksheets/sheet2.xml"),
                    ("rId3", DOC_REL + "/sharedStrings", "sharedStrings.xml"),
                ]
            ),
            "xl/worksheets/sheet1.xml": ws(sheets[1]),
            "xl/worksheets/sheet2.xml": ws(sheets[2]),
            "xl/sharedStrings.xml": CT + f'<sst xmlns="{S_NS}">{sst}</sst>',
        }
    )


P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
SLIDES = [
    [
        ("Night shift briefing (synthetic)", 457200, 457200, 3200),
        ("North gate closes at 02:00", 457200, 1828800, 2000),
    ],
    [
        ("Collections", 457200, 457200, 3200),
        ("Marlow Freight: HD-4471 on Tuesday", 457200, 1828800, 2000),
    ],
]


def pptx() -> bytes:
    def slide(shapes: list[tuple[str, int, int, int]]) -> str:
        sps = "".join(
            f'<p:sp><p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="8000000" cy="900000"/></a:xfrm></p:spPr>'
            f'<p:txBody><a:p><a:r><a:rPr sz="{sz}"/><a:t>{t}</a:t></a:r></a:p></p:txBody></p:sp>'
            for t, x, y, sz in shapes
        )
        return (
            CT
            + f'<p:sld xmlns:p="{P_NS}" xmlns:a="{A_NS}"><p:cSld><p:spTree>{sps}</p:spTree></p:cSld></p:sld>'
        )

    parts: dict[str, str | bytes] = {
        "[Content_Types].xml": content_types(
            {
                "ppt/presentation.xml": "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"
            }
        ),
        "_rels/.rels": rels([("rId1", DOC_REL + "/officeDocument", "ppt/presentation.xml")]),
        "ppt/presentation.xml": CT
        + f'<p:presentation xmlns:p="{P_NS}" xmlns:r="{DOC_REL}"><p:sldIdLst>'
        + '<p:sldId id="256" r:id="rId2"/><p:sldId id="257" r:id="rId3"/>'
        + '</p:sldIdLst><p:sldSz cx="9144000" cy="5143500"/></p:presentation>',
        "ppt/_rels/presentation.xml.rels": rels(
            [
                ("rId2", DOC_REL + "/slide", "slides/slide1.xml"),
                ("rId3", DOC_REL + "/slide", "slides/slide2.xml"),
            ]
        ),
    }
    for i, s in enumerate(SLIDES, start=1):
        parts[f"ppt/slides/slide{i}.xml"] = slide(s)
    return package(parts)


def locked_office() -> bytes:
    header = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 16 + b"\x3e\x00\x03\x00\xfe\xff"
    body = header.ljust(512, b"\x00")
    entry = "EncryptionInfo".encode("utf-16-le").ljust(64, b"\x00")
    return body + entry.ljust(512, b"\x00") + b"\x00" * 512


def sha(d: bytes) -> str:
    return hashlib.sha256(d).hexdigest()


def main() -> None:
    statement_pdf, words = statement()
    files = {
        "statement.pdf": statement_pdf,
        "encrypted.pdf": encrypted_pdf(),
        "ledger.xlsx": xlsx(),
        "briefing.pptx": pptx(),
        "memo.docx": docx(MEMO),
        "malformed.docx": docx(MEMO, truncate=True),
        "locked.docx": locked_office(),
    }
    sidecar = {
        "source": {"file_sha256": sha(statement_pdf), "width": SCAN_W, "height": SCAN_H},
        "method": "ocr",
        "engine": "fixture-fake-ocr",
        "engine_version": "1",
        "words": words,
    }
    files["statement-ocr.json"] = (json.dumps(sidecar, indent=1) + "\n").encode()
    for name, data in files.items():
        (OUT / name).write_bytes(data)
    expected = {
        "fixture_version": "ff04-documents-1",
        "files": {
            name: {"sha256": sha(data), "n_bytes": len(data)}
            for name, data in sorted(files.items())
        },
        "statement.pdf": {
            "status": "partial",
            "pages": [
                {"status": "text", "issues": [], "lines": STATEMENT_P1},
                {"status": "image_only", "issues": [], "image": [SCAN_W, SCAN_H]},
                {
                    "status": "text",
                    "issues": ["font_not_embedded"],
                    "lines": STATEMENT_P3,
                    "fonts_missing": ["HarbourSerifSynthetic"],
                },
                {"status": "failed", "issues": ["content_unreadable"]},
            ],
            "ocr_page_index": 1,
            "ocr_words": [w["text"] for w in words],
        },
        "encrypted.pdf": {"status": "encrypted", "pages": 1},
        "ledger.xlsx": {
            "status": "read",
            "cells": [
                {
                    "sheet": s,
                    "address": a,
                    "text": LEDGER_STRINGS[int(v)] if k == "s" else v,
                    "formula": f,
                }
                for s, a, k, v, f in LEDGER
            ],
        },
        "briefing.pptx": {
            "status": "read",
            "slides": [[t for t, *_ in s] for s in SLIDES],
            "size": [720.0, 405.0],
        },
        "memo.docx": {
            "status": "read",
            "paragraphs": [[n, p] for n, p in enumerate(MEMO, start=1) if p],
        },
        "malformed.docx": {
            "status": "unreadable",
            "failure": ["word/document.xml", "malformed_xml"],
        },
        "locked.docx": {"status": "encrypted", "format": "office_encrypted"},
        "search_terms": {
            "Marlow": [
                "statement.pdf p1",
                "statement.pdf p3",
                "ledger.xlsx 1!B2",
                "briefing.pptx s2",
                "memo.docx p3",
                "statement.pdf p2 (OCR)",
            ]
        },
    }
    (OUT / "expected.json").write_text(json.dumps(expected, indent=1) + "\n")


if __name__ == "__main__":
    main()
