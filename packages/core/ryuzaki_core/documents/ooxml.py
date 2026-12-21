"""A bounded, read-only Office Open XML reader (FF04): DOCX, XLSX and PPTX, standard library only.

- DOCX: every non-empty paragraph of `word/document.xml` (tables included), in document order.
  Its number is its position among all paragraphs.
- XLSX: every non-empty cell of every worksheet, in sheet order then as stored, with the A1
  address and the value as written (shared and inline strings resolved, numbers and dates as
  stored: never reformatted). The formula is kept with the cell.
- PPTX: every slide in presentation order, with its text runs positioned at their shape's
  offset (points from the slide's top-left corner) and the slide size.
- An encrypted Office file (a compound file holding `EncryptionInfo`) is detected and listed
  as encrypted; nothing is decrypted.

The package is a ZIP: member count, sizes and the total inflated size are bounded before any
part is read. XML parts that declare a DOCTYPE or entity are refused (never expanded). A part
that fails is listed with its code and the other parts are still read.
"""

from __future__ import annotations

import io
import posixpath
import re
import zipfile
from dataclasses import dataclass
from typing import Literal
from xml.etree import ElementTree as ET

from .model import DocumentError, DocumentRead, Line, PartFailure, Unit, status_of

MEMBERS_MAX = 5000
PART_MAX = 64 * 1024 * 1024
TOTAL_MAX = 256 * 1024 * 1024
RATIO_MAX = 200
UNITS_MAX = 100_000
CELL_TEXT_MAX = 32_767
EMU_PER_POINT = 12_700

CFB_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ENCRYPTION_INFO = "EncryptionInfo".encode("utf-16-le")

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"

OoxmlKind = Literal["docx", "xlsx", "pptx"]
_MAIN = {"docx": "word/document.xml", "xlsx": "xl/workbook.xml", "pptx": "ppt/presentation.xml"}


class _PartError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def is_encrypted_office(data: bytes) -> bool:
    return data.startswith(CFB_MAGIC) and _ENCRYPTION_INFO in data


def ooxml_kind(data: bytes) -> OoxmlKind | None:
    """Which OOXML document a ZIP holds, from its main part (never the file name)."""
    if not data.startswith(b"PK\x03\x04"):
        return None
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = set(z.namelist()[:MEMBERS_MAX])
    except (zipfile.BadZipFile, ValueError, OSError):
        return None
    if "[Content_Types].xml" not in names:
        return None
    for kind, main in _MAIN.items():
        if main in names:
            return kind  # type: ignore[return-value]
    return None


@dataclass
class _Package:
    z: zipfile.ZipFile
    names: set[str]
    failures: list[PartFailure]
    total: int = 0

    def raw(self, name: str) -> bytes:
        try:
            info = self.z.getinfo(name)
        except KeyError:
            raise _PartError("part_missing") from None
        if info.file_size > PART_MAX or (
            info.compress_size and info.file_size / info.compress_size > RATIO_MAX
        ):
            raise _PartError("limit_exceeded")
        self.total += info.file_size
        if self.total > TOTAL_MAX:
            raise _PartError("limit_exceeded")
        try:
            with self.z.open(info) as f:
                data = f.read(PART_MAX + 1)
        except (zipfile.BadZipFile, OSError, ValueError, EOFError):
            raise _PartError("content_unreadable") from None
        if len(data) > PART_MAX:
            raise _PartError("limit_exceeded")
        return data

    def xml(self, name: str) -> ET.Element:
        data = self.raw(name)
        head = data[:4096]
        if b"<!DOCTYPE" in head or b"<!ENTITY" in data:
            raise _PartError("xml_doctype_refused")
        try:
            return ET.fromstring(data)
        except ET.ParseError:
            raise _PartError("malformed_xml") from None

    def fail(self, name: str, code: str) -> None:
        self.failures.append(PartFailure(name, code))

    def rels(self, part: str) -> dict[str, str]:
        """Relationship id -> target part (resolved against the part's folder)."""
        folder, base = posixpath.split(part)
        name = posixpath.join(folder, "_rels", base + ".rels")
        try:
            root = self.xml(name)
        except _PartError as e:
            self.fail(name, e.code)
            return {}
        out = {}
        for r in root.iter(REL + "Relationship"):
            rid, target = r.get("Id"), r.get("Target")
            if rid and target and r.get("TargetMode") != "External":
                path = (
                    target.lstrip("/") if target.startswith("/") else posixpath.join(folder, target)
                )
                out[rid] = posixpath.normpath(path)
        return out


def _texts(el: ET.Element, t_tag: str) -> str:
    return "".join(t.text or "" for t in el.iter(t_tag))


# -- DOCX -------------------------------------------------------------------------------------


def _docx(pkg: _Package) -> list[Unit]:
    part = "word/document.xml"
    root = pkg.xml(part)
    units: list[Unit] = []
    for n, p in enumerate(root.iter(W + "p"), start=1):
        out = []
        for el in p.iter():
            if el.tag == W + "t":
                out.append(el.text or "")
            elif el.tag == W + "tab":
                out.append("\t")
            elif el.tag in (W + "br", W + "cr"):
                out.append("\n")
        text = "".join(out)
        if not text.strip():
            continue
        if len(units) >= UNITS_MAX:
            raise _Truncated(units)
        units.append(
            Unit(
                index=len(units),
                kind="paragraph",
                number=n,
                status="text",
                part=part,
                text=text,
                n_chars=len(text),
            )
        )
    return units


class _Truncated(Exception):
    def __init__(self, units: list[Unit]) -> None:
        super().__init__("truncated")
        self.units = units


# -- XLSX -------------------------------------------------------------------------------------

_ADDRESS = re.compile(r"[A-Z]{1,3}[1-9][0-9]{0,6}")


def _shared_strings(pkg: _Package, rels: dict[str, str]) -> list[str]:
    name = next((t for t in rels.values() if t.endswith("sharedStrings.xml")), None)
    if name is None or name not in pkg.names:
        return []
    try:
        root = pkg.xml(name)
    except _PartError as e:
        pkg.fail(name, e.code)
        return []
    return [_texts(si, S + "t") for si in root.iter(S + "si")]


def _cell_value(c: ET.Element, shared: list[str]) -> str | None:
    t = c.get("t")
    if t == "inlineStr":
        is_ = c.find(S + "is")
        return None if is_ is None else _texts(is_, S + "t")
    v = c.find(S + "v")
    if v is None or v.text is None:
        return None
    if t == "s":
        try:
            return shared[int(v.text)]
        except (ValueError, IndexError):
            return None
    return v.text


def _xlsx(pkg: _Package) -> list[Unit]:
    book = "xl/workbook.xml"
    root = pkg.xml(book)
    rels = pkg.rels(book)
    shared = _shared_strings(pkg, rels)
    units: list[Unit] = []
    sheets = root.find(S + "sheets")
    for number, sh in enumerate(list(sheets) if sheets is not None else [], start=1):
        target = rels.get(sh.get(R + "id") or "")
        if target is None:
            pkg.fail(f"sheet {number}", "part_missing")
            continue
        try:
            ws = pkg.xml(target)
        except _PartError as e:
            pkg.fail(target, e.code)
            continue
        for c in ws.iter(S + "c"):
            addr = c.get("r") or ""
            value = _cell_value(c, shared)
            f = c.find(S + "f")
            formula = f.text if f is not None and f.text else None
            if (value is None or not value.strip()) and formula is None:
                continue
            if not _ADDRESS.fullmatch(addr):
                pkg.fail(target, "malformed_xml")
                continue
            if len(units) >= UNITS_MAX:
                raise _Truncated(units)
            text = (value or "")[:CELL_TEXT_MAX]
            units.append(
                Unit(
                    index=len(units),
                    kind="cell",
                    number=number,
                    status="text" if text.strip() else "empty",
                    address=addr,
                    part=target,
                    text=text,
                    formula=formula,
                    n_chars=len(text),
                )
            )
    return units


# -- PPTX -------------------------------------------------------------------------------------


def _slide_lines(root: ET.Element) -> list[Line]:
    lines: list[Line] = []
    for sp in root.iter():
        if sp.tag not in (P + "sp", P + "graphicFrame"):
            continue
        off = sp.find(f".//{A}off")
        x = int(off.get("x", "0")) / EMU_PER_POINT if off is not None else 0.0
        y = int(off.get("y", "0")) / EMU_PER_POINT if off is not None else 0.0
        for k, para in enumerate(sp.iter(A + "p")):
            text = _texts(para, A + "t")
            if not text.strip():
                continue
            size_el = next((r for r in para.iter(A + "rPr") if r.get("sz")), None)
            size = int(size_el.get("sz", "1800")) / 100 if size_el is not None else 18.0
            lines.append(Line(text, round(x, 2), round(y + k * size * 1.2, 2), size))
    return lines


def _pptx(pkg: _Package) -> list[Unit]:
    pres = "ppt/presentation.xml"
    root = pkg.xml(pres)
    rels = pkg.rels(pres)
    sz = root.find(P + "sldSz")
    width = int(sz.get("cx", "9144000")) / EMU_PER_POINT if sz is not None else 720.0
    height = int(sz.get("cy", "6858000")) / EMU_PER_POINT if sz is not None else 540.0
    lst = root.find(P + "sldIdLst")
    units: list[Unit] = []
    for number, sid in enumerate(list(lst) if lst is not None else [], start=1):
        target = rels.get(sid.get(R + "id") or "")
        base = {
            "index": len(units),
            "kind": "slide",
            "number": number,
            "width": round(width, 2),
            "height": round(height, 2),
            "part": target,
        }
        if len(units) >= UNITS_MAX:
            raise _Truncated(units)
        if target is None:
            units.append(Unit(**base, status="failed", issues=("part_missing",)))  # type: ignore[arg-type]
            continue
        try:
            lines = _slide_lines(pkg.xml(target))
        except _PartError as e:
            pkg.fail(target, e.code)
            units.append(Unit(**base, status="failed", issues=(e.code,)))  # type: ignore[arg-type]
            continue
        text = "\n".join(ln.text for ln in lines)
        units.append(
            Unit(
                **base,  # type: ignore[arg-type]
                status="text" if text.strip() else "empty",
                text=text,
                lines=tuple(lines),
                n_chars=len(text),
            )
        )
    return units


_READ = {"docx": _docx, "xlsx": _xlsx, "pptx": _pptx}


def read_ooxml(data: bytes) -> DocumentRead:
    """A DOCX, XLSX or PPTX package (or an encrypted Office file). Raises DocumentError only
    when the bytes are neither."""
    if is_encrypted_office(data):
        return DocumentRead(
            format="office_encrypted", status="encrypted", units=(), issues=("encrypted",)
        )
    kind = ooxml_kind(data)
    if kind is None:
        raise DocumentError("unusable_content", "The file is not an Office Open XML document.")
    failures: list[PartFailure] = []
    issues: list[str] = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        infos = z.infolist()
        if len(infos) > MEMBERS_MAX:
            return DocumentRead(
                format=kind, status="unreadable", units=(), issues=("limit_exceeded",)
            )
        pkg = _Package(z, {i.filename for i in infos}, failures)
        try:
            units = _READ[kind](pkg)
        except _Truncated as t:
            units = t.units
            issues.append("units_truncated")
        except _PartError as e:
            failures.append(PartFailure(_MAIN[kind], e.code))
            units = []
    for f in failures:
        if f.code not in issues:
            issues.append(f.code)
    return DocumentRead(
        format=kind,
        status=status_of(tuple(units), len(failures)),
        units=tuple(units),
        issues=tuple(issues),
        failures=tuple(failures),
    )
