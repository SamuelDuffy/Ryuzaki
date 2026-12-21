"""A bounded, read-only PDF reader (FF04), standard library only.

Declared profile: PDF 1.0-1.7 files with direct objects or object streams, FlateDecode or
unfiltered content streams, simple fonts (WinAnsi, MacRoman, Standard, Differences) and any
font with a ToUnicode CMap. Per page it reads the original text layer (positioned runs), the
images it draws, the fonts it uses that are not embedded, and what failed. Pages are read on
their own: one damaged content stream fails that page only.

Not supported (stated per page or document, never guessed): decryption (an encrypted file's
pages are listed as `encrypted`), filters other than FlateDecode for content, CID fonts with no
ToUnicode map, glyph widths (runs are positioned at their start only), page rotation in the
preview. Nothing is rendered: images are extracted as stored (JPEG) or wrapped losslessly
(8-bit gray or RGB Flate) by `page_image_bytes`.
"""

from __future__ import annotations

import re
import struct
import zlib
from dataclasses import dataclass, field
from typing import Any

from .model import (
    DocumentError,
    DocumentRead,
    Line,
    PageImage,
    Unit,
    UnitStatus,
    status_of,
)

PAGES_MAX = 2000
OBJECTS_MAX = 200_000
INFLATE_MAX = 32 * 1024 * 1024
"""Per stream."""
INFLATE_TOTAL_MAX = 256 * 1024 * 1024
FORM_DEPTH_MAX = 4
TREE_DEPTH_MAX = 32
OPS_MAX = 2_000_000
IMAGE_PIXELS_MAX = 40_000_000

STANDARD_14 = frozenset(
    {
        "Times-Roman",
        "Times-Bold",
        "Times-Italic",
        "Times-BoldItalic",
        "Helvetica",
        "Helvetica-Bold",
        "Helvetica-Oblique",
        "Helvetica-BoldOblique",
        "Courier",
        "Courier-Bold",
        "Courier-Oblique",
        "Courier-BoldOblique",
        "Symbol",
        "ZapfDingbats",
    }
)
_WS = b"\x00\t\n\x0c\r "
_DELIM = b"()<>[]{}/%"
_OBJ = re.compile(rb"(?<![0-9])(\d{1,10})[ \t\r\n]+(\d{1,5})[ \t\r\n]+obj(?![A-Za-z])")


class Name(str):
    """A PDF name (`/Name`)."""


class PdfString(bytes):
    """A PDF string's bytes (literal or hex)."""


@dataclass(frozen=True)
class Ref:
    num: int
    gen: int


@dataclass(frozen=True)
class _Kw:
    word: str


class _Lexer:
    def __init__(self, data: bytes, pos: int = 0) -> None:
        self.data = data
        self.pos = pos

    def _skip(self) -> None:
        d, n = self.data, len(self.data)
        while self.pos < n:
            c = d[self.pos]
            if c in _WS:
                self.pos += 1
            elif c == 0x25:  # % comment
                while self.pos < n and d[self.pos] not in b"\r\n":
                    self.pos += 1
            else:
                return

    def token(self) -> Any:  # noqa: C901, PLR0912
        """The next token: a value (number, Name, PdfString), a delimiter string, a `_Kw`, or
        None at the end."""
        self._skip()
        d, n = self.data, len(self.data)
        if self.pos >= n:
            return None
        c = d[self.pos]
        if c == 0x2F:  # /
            self.pos += 1
            start = self.pos
            while self.pos < n and d[self.pos] not in _WS and d[self.pos] not in _DELIM:
                self.pos += 1
            raw = d[start : self.pos]
            raw = re.sub(rb"#([0-9A-Fa-f]{2})", lambda m: bytes([int(m.group(1), 16)]), raw)
            return Name(raw.decode("latin-1"))
        if c == 0x28:  # (
            return self._literal()
        if c == 0x3C:  # <
            if d[self.pos : self.pos + 2] == b"<<":
                self.pos += 2
                return "<<"
            end = d.find(b">", self.pos)
            if end < 0:
                raise ValueError("hex string")
            hexd = re.sub(rb"[^0-9A-Fa-f]", b"", d[self.pos + 1 : end])
            self.pos = end + 1
            if len(hexd) % 2:
                hexd += b"0"
            return PdfString(bytes.fromhex(hexd.decode("ascii")))
        if c == 0x3E:  # >
            if d[self.pos : self.pos + 2] == b">>":
                self.pos += 2
                return ">>"
            self.pos += 1
            return _Kw(">")
        if c in b"[]{}":
            self.pos += 1
            return chr(c)
        if c == 0x29:
            self.pos += 1
            return _Kw(")")
        start = self.pos
        while self.pos < n and d[self.pos] not in _WS and d[self.pos] not in _DELIM:
            self.pos += 1
        word = d[start : self.pos]
        if re.fullmatch(rb"[+-]?\d+", word):
            return int(word)
        if re.fullmatch(rb"[+-]?(\d+\.\d*|\.\d+|\d+\.)", word):
            return float(word)
        return _Kw(word.decode("latin-1"))

    def _literal(self) -> PdfString:  # noqa: C901
        d, n = self.data, len(self.data)
        self.pos += 1
        depth = 1
        out = bytearray()
        esc = {ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("b"): 8, ord("f"): 12}
        while self.pos < n:
            c = d[self.pos]
            self.pos += 1
            if c == 0x5C:  # backslash
                if self.pos >= n:
                    break
                e = d[self.pos]
                self.pos += 1
                if e in esc:
                    out.append(esc[e])
                elif 0x30 <= e <= 0x37:
                    digits = bytes([e])
                    while len(digits) < 3 and self.pos < n and 0x30 <= d[self.pos] <= 0x37:
                        digits += bytes([d[self.pos]])
                        self.pos += 1
                    out.append(int(digits, 8) & 0xFF)
                elif e == 0x0D:
                    if self.pos < n and d[self.pos] == 0x0A:
                        self.pos += 1
                elif e != 0x0A:
                    out.append(e)
                continue
            if c == 0x28:
                depth += 1
            elif c == 0x29:
                depth -= 1
                if depth == 0:
                    return PdfString(bytes(out))
            out.append(c)
        raise ValueError("unterminated string")

    def _array(self) -> list[Any]:
        arr: list[Any] = []
        while True:
            t = self.token()
            if t == "]":
                return arr
            if t is None:
                raise ValueError("array")
            arr.append(self.value(t))
            if len(arr) > 100_000:
                raise ValueError("array too long")

    def _dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        while True:
            t = self.token()
            if t == ">>":
                return out
            if not isinstance(t, Name):
                raise ValueError("dict key")
            out[str(t)] = self.value()

    _KEYWORDS: dict[str, Any] = {"true": True, "false": False, "null": None}  # noqa: RUF012

    def value(self, tok: Any = None) -> Any:
        """One object value (with `num gen R` references), starting at `tok` if given."""
        t = self.token() if tok is None else tok
        if t == "[":
            return self._array()
        if t == "<<":
            return self._dict()
        if isinstance(t, int) and not isinstance(t, bool):
            save = self.pos
            t2 = self.token()
            if isinstance(t2, int):
                t3 = self.token()
                if isinstance(t3, _Kw) and t3.word == "R":
                    return Ref(t, t2)
            self.pos = save
            return t
        if isinstance(t, _Kw):
            if t.word in self._KEYWORDS:
                return self._KEYWORDS[t.word]
            raise ValueError("keyword")
        if t is None:
            raise ValueError("end of data")
        return t


# -- the object table -------------------------------------------------------------------------


@dataclass
class _Obj:
    value: Any
    stream: bytes | None = None


class _Budget:
    def __init__(self) -> None:
        self.inflated = 0


@dataclass
class _Pdf:
    data: bytes
    objects: dict[int, _Obj] = field(default_factory=dict)
    trailer: dict[str, Any] = field(default_factory=dict)
    budget: _Budget = field(default_factory=_Budget)

    def get(self, v: Any, depth: int = 0) -> Any:
        while isinstance(v, Ref) and depth < 32:
            o = self.objects.get(v.num)
            v = None if o is None else o.value
            depth += 1
        return None if isinstance(v, Ref) else v

    def obj(self, v: Any) -> _Obj | None:
        return self.objects.get(v.num) if isinstance(v, Ref) else None

    def decoded(self, o: _Obj) -> bytes:
        """A stream's decoded bytes. Raises `_Undecodable(code)`."""
        if o.stream is None:
            raise _Undecodable("content_unreadable")
        d = o.value if isinstance(o.value, dict) else {}
        filters = self.get(d.get("Filter"))
        if filters is None:
            return o.stream
        names = filters if isinstance(filters, list) else [filters]
        data = o.stream
        for f in names:
            f = self.get(f)
            if f in ("FlateDecode", "Fl"):
                data = self.inflate(data)
            else:
                raise _Undecodable("filter_unsupported")
        return data

    def inflate(self, data: bytes) -> bytes:
        try:
            z = zlib.decompressobj()
            out = z.decompress(data, INFLATE_MAX)
        except zlib.error:
            raise _Undecodable("content_unreadable") from None
        if z.unconsumed_tail:
            raise _Undecodable("limit_exceeded")
        self.budget.inflated += len(out)
        if self.budget.inflated > INFLATE_TOTAL_MAX:
            raise _Undecodable("limit_exceeded")
        return out


class _Undecodable(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _stream_bytes(data: bytes, start: int, length: Any) -> tuple[bytes, int]:
    """The raw stream at `start` and where scanning resumes. A /Length that does not land on
    `endstream` is ignored and the keyword is searched for instead."""
    if isinstance(length, int) and 0 <= length <= len(data) - start:
        tail = data[start + length : start + length + 32].lstrip(_WS)
        if tail.startswith(b"endstream"):
            return data[start : start + length], start + length
    end = data.find(b"endstream", start)
    if end < 0:
        return data[start:], len(data)
    raw = data[start:end]
    if raw.endswith(b"\r\n"):
        raw = raw[:-2]
    elif raw.endswith((b"\n", b"\r")):
        raw = raw[:-1]
    return raw, end


def _parse_objects(data: bytes) -> _Pdf:
    pdf = _Pdf(data)
    pending_lengths: list[tuple[int, int, Any]] = []
    pos = 0
    while len(pdf.objects) < OBJECTS_MAX:
        m = _OBJ.search(data, pos)
        if m is None:
            break
        num = int(m.group(1))
        lex = _Lexer(data, m.end())
        try:
            value = lex.value()
        except (ValueError, RecursionError):
            pos = m.end()
            continue
        obj = _Obj(value)
        lex._skip()
        if isinstance(value, dict) and data.startswith(b"stream", lex.pos):
            start = lex.pos + 6
            if data.startswith(b"\r\n", start):
                start += 2
            elif data.startswith((b"\n", b"\r"), start):
                start += 1
            length = value.get("Length")
            if isinstance(length, Ref):
                pending_lengths.append((num, start, length))
                obj.stream, resume = _stream_bytes(data, start, None)
            else:
                obj.stream, resume = _stream_bytes(data, start, length)
            pos = resume
        else:
            pos = lex.pos
        pdf.objects[num] = obj
    for num, start, ref in pending_lengths:
        length = pdf.get(ref)
        if isinstance(length, int):
            pdf.objects[num].stream, _ = _stream_bytes(data, start, length)
    _object_streams(pdf)
    _trailer(pdf)
    return pdf


def _object_streams(pdf: _Pdf) -> None:
    for o in list(pdf.objects.values()):
        d = o.value
        if not isinstance(d, dict) or pdf.get(d.get("Type")) != "ObjStm":
            continue
        try:
            body = pdf.decoded(o)
        except _Undecodable:
            continue
        n, first = pdf.get(d.get("N")), pdf.get(d.get("First"))
        if not isinstance(n, int) or not isinstance(first, int) or n > OBJECTS_MAX:
            continue
        lex = _Lexer(body)
        pairs = []
        for _ in range(n):
            a, b = lex.token(), lex.token()
            if not isinstance(a, int) or not isinstance(b, int):
                break
            pairs.append((a, b))
        for num, off in pairs:
            if num in pdf.objects:
                continue
            try:
                pdf.objects[num] = _Obj(_Lexer(body, first + off).value())
            except (ValueError, RecursionError):
                continue


def _typed(pdf: _Pdf, kind: str, key: str) -> dict[str, Any] | None:
    """The last object of this /Type that has `key`."""
    found = None
    for o in pdf.objects.values():
        d = o.value
        if isinstance(d, dict) and pdf.get(d.get("Type")) == kind and key in d:
            found = d
    return found


def _trailer(pdf: _Pdf) -> None:
    data = pdf.data
    at = data.rfind(b"trailer")
    while at >= 0:
        try:
            t = _Lexer(data, at + 7).value()
        except (ValueError, RecursionError):
            t = None
        if isinstance(t, dict) and "Root" in t:
            pdf.trailer = t
            break
        at = data.rfind(b"trailer", 0, at)
    if "Root" not in pdf.trailer:
        pdf.trailer = _typed(pdf, "XRef", "Root") or {}
    if "Root" not in pdf.trailer:
        for num, o in pdf.objects.items():
            if isinstance(o.value, dict) and pdf.get(o.value.get("Type")) == "Catalog":
                pdf.trailer = {"Root": Ref(num, 0)}
                break
    enc = _typed(pdf, "XRef", "Encrypt")
    if "Encrypt" not in pdf.trailer and enc is not None:
        pdf.trailer = {**pdf.trailer, "Encrypt": enc["Encrypt"]}


# -- the page tree ----------------------------------------------------------------------------


@dataclass(frozen=True)
class _Page:
    obj: dict[str, Any]
    resources: dict[str, Any]
    box: tuple[float, float, float, float]


def _box(pdf: _Pdf, v: Any) -> tuple[float, float, float, float] | None:
    v = pdf.get(v)
    if not isinstance(v, list) or len(v) != 4:
        return None
    nums = [pdf.get(x) for x in v]
    if not all(isinstance(x, int | float) for x in nums):
        return None
    x0, y0, x1, y1 = (float(x) for x in nums)
    return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def _pages(pdf: _Pdf) -> tuple[list[_Page], bool]:
    """The pages in tree order (at most `PAGES_MAX`) and whether there were more."""
    root = pdf.get(pdf.trailer.get("Root"))
    out: list[_Page] = []
    more = False
    seen: set[int] = set()

    def walk(node_ref: Any, res: Any, box: Any, depth: int) -> None:
        nonlocal more
        if depth > TREE_DEPTH_MAX:
            return
        if isinstance(node_ref, Ref):
            if node_ref.num in seen:
                return
            seen.add(node_ref.num)
        node = pdf.get(node_ref)
        if not isinstance(node, dict):
            return
        res = node.get("Resources", res)
        box = _box(pdf, node.get("MediaBox")) or box
        kids = pdf.get(node.get("Kids"))
        if pdf.get(node.get("Type")) == "Pages" or isinstance(kids, list):
            for k in kids if isinstance(kids, list) else []:
                walk(k, res, box, depth + 1)
            return
        if len(out) >= PAGES_MAX:
            more = True
            return
        r = pdf.get(res)
        out.append(_Page(node, r if isinstance(r, dict) else {}, box or (0, 0, 612, 792)))

    if isinstance(root, dict):
        walk(root.get("Pages"), None, None, 0)
    return out, more


# -- fonts ------------------------------------------------------------------------------------

_GLYPHS = {
    "space": " ",
    "exclam": "!",
    "quotedbl": '"',
    "numbersign": "#",
    "dollar": "$",
    "percent": "%",
    "ampersand": "&",
    "quotesingle": "'",
    "quoteright": chr(0x2019),
    "quoteleft": chr(0x2018),
    "parenleft": "(",
    "parenright": ")",
    "asterisk": "*",
    "plus": "+",
    "comma": ",",
    "hyphen": "-",
    "period": ".",
    "slash": "/",
    "colon": ":",
    "semicolon": ";",
    "less": "<",
    "equal": "=",
    "greater": ">",
    "question": "?",
    "at": "@",
    "underscore": "_",
    "zero": "0",
    "one": "1",
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
    "eight": "8",
    "nine": "9",
    "endash": chr(0x2013),
    "emdash": chr(0x2014),
    "bullet": chr(0x2022),
    "Euro": chr(0x20AC),
    "sterling": chr(0x00A3),
}


def _glyph(name: str) -> str | None:
    if len(name) == 1 and name.isalpha():
        return name
    if name in _GLYPHS:
        return _GLYPHS[name]
    m = re.fullmatch(r"uni([0-9A-F]{4})", name)
    if m:
        return chr(int(m.group(1), 16))
    return None


@dataclass
class _Font:
    cmap: dict[bytes, str] | None
    widths: tuple[int, ...]
    single: dict[int, str] | None
    """Simple fonts: code -> text (None for a CID font with no ToUnicode map)."""
    base: str
    embedded: bool

    def decode(self, s: bytes) -> tuple[str, bool]:
        """The text and whether every code was decoded."""
        if self.cmap is not None:
            out, ok, i = [], True, 0
            while i < len(s):
                for w in self.widths:
                    got = self.cmap.get(s[i : i + w])
                    if got is not None:
                        out.append(got)
                        i += w
                        break
                else:
                    ok = False
                    i += self.widths[0]
            return "".join(out), ok
        if self.single is None:
            return "", False
        return "".join(self.single.get(b, "") for b in s), True


def _u16(b: bytes) -> str:
    return b.decode("utf-16-be", "replace")


def _bfrange(out: dict[bytes, str], lo: Any, hi: Any, dst: Any) -> int | None:
    """One `bfrange` entry into `out`; its code width, or None when it is not usable."""
    if not isinstance(lo, bytes) or not isinstance(hi, bytes) or len(lo) != len(hi):
        return None
    a, b, w = int.from_bytes(lo, "big"), int.from_bytes(hi, "big"), len(lo)
    if b < a or b - a > 65_535:
        return None
    for k, code in enumerate(range(a, b + 1)):
        key = code.to_bytes(w, "big")
        if isinstance(dst, list):
            if k < len(dst) and isinstance(dst[k], bytes):
                out[key] = _u16(dst[k])
        elif isinstance(dst, bytes) and dst:
            last = int.from_bytes(dst[-2:], "big") + k if len(dst) >= 2 else dst[-1] + k
            out[key] = _u16(dst[:-2] + (last & 0xFFFF).to_bytes(2, "big"))
    return w


_CMAP_ARITY = {"begincodespacerange": 2, "beginbfchar": 2, "beginbfrange": 3}


def _cmap_groups(body: bytes) -> list[tuple[str, list[Any]]]:
    """The (section, operands) groups of a CMap's codespace, bfchar and bfrange sections."""
    lex = _Lexer(body)
    mode = ""
    buf: list[Any] = []
    out: list[tuple[str, list[Any]]] = []
    while len(out) < 70_000:
        try:
            t = lex.token()
            if t == "[":
                t = lex.value(t)
        except ValueError:
            break
        if t is None:
            break
        if isinstance(t, _Kw):
            mode = t.word if t.word in _CMAP_ARITY else ""
            buf = []
        elif mode:
            buf.append(t)
            if len(buf) == _CMAP_ARITY[mode]:
                out.append((mode, buf))
                buf = []
    return out


def _cmap(pdf: _Pdf, o: _Obj) -> tuple[dict[bytes, str], tuple[int, ...]] | None:
    try:
        body = pdf.decoded(o)
    except _Undecodable:
        return None
    out: dict[bytes, str] = {}
    widths: set[int] = set()
    for mode, ops in _cmap_groups(body):
        w: int | None = None
        if mode == "begincodespacerange" and isinstance(ops[0], bytes):
            w = len(ops[0])
        elif mode == "beginbfchar" and isinstance(ops[0], bytes) and isinstance(ops[1], bytes):
            out[bytes(ops[0])] = _u16(ops[1])
            w = len(ops[0])
        elif mode == "beginbfrange":
            w = _bfrange(out, *ops)
        if w:
            widths.add(w)
    return out, tuple(sorted(widths or {1}))


def _font(pdf: _Pdf, ref: Any) -> _Font:
    d = pdf.get(ref)
    d = d if isinstance(d, dict) else {}
    subtype = pdf.get(d.get("Subtype"))
    base = str(pdf.get(d.get("BaseFont")) or "")
    base = base.split("+", 1)[1] if re.match(r"^[A-Z]{6}\+", base) else base
    desc_font = d
    if subtype == "Type0":
        kids = pdf.get(d.get("DescendantFonts"))
        first = pdf.get(kids[0]) if isinstance(kids, list) and kids else None
        desc_font = first if isinstance(first, dict) else {}
    fd = pdf.get(desc_font.get("FontDescriptor"))
    fd = fd if isinstance(fd, dict) else {}
    embedded = (
        subtype == "Type3"
        or any(k in fd for k in ("FontFile", "FontFile2", "FontFile3"))
        or base in STANDARD_14
    )
    tu = pdf.obj(d.get("ToUnicode"))
    if tu is not None:
        got = _cmap(pdf, tu)
        if got is not None and got[0]:
            return _Font(got[0], got[1], None, base, embedded)
    if subtype == "Type0":
        return _Font(None, (2,), None, base, embedded)
    enc = pdf.get(d.get("Encoding"))
    base_enc = enc if isinstance(enc, str) else None
    diffs: list[Any] = []
    if isinstance(enc, dict):
        be = pdf.get(enc.get("BaseEncoding"))
        base_enc = be if isinstance(be, str) else None
        diffs = pdf.get(enc.get("Differences")) or []
    codec = {"MacRomanEncoding": "mac_roman"}.get(base_enc or "", "cp1252")
    table: dict[int, str] = {}
    for b in range(32, 256):
        try:
            table[b] = bytes([b]).decode(codec)
        except UnicodeDecodeError:
            continue
    code = 0
    for item in diffs if isinstance(diffs, list) else []:
        item = pdf.get(item)
        if isinstance(item, int):
            code = item
        elif isinstance(item, str):
            g = _glyph(item)
            if g is not None and 0 <= code < 256:
                table[code] = g
            code += 1
    return _Font(None, (1,), table, base, embedded)


# -- the content interpreter ------------------------------------------------------------------

_Matrix = tuple[float, float, float, float, float, float]
_ID: _Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _mul(m: _Matrix, n: _Matrix) -> _Matrix:
    a, b, c, d, e, f = m
    a2, b2, c2, d2, e2, f2 = n
    return (
        a * a2 + b * c2,
        a * b2 + b * d2,
        c * a2 + d * c2,
        c * b2 + d * d2,
        e * a2 + f * c2 + e2,
        e * b2 + f * d2 + f2,
    )


def _apply(m: _Matrix, x: float, y: float) -> tuple[float, float]:
    return (m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5])


@dataclass
class _Run:
    parts: list[str]
    x: float
    y: float
    size: float


@dataclass
class _Content:
    """What one page's content streams draw."""

    pdf: _Pdf
    box: tuple[float, float, float, float]
    runs: list[_Run] = field(default_factory=list)
    images: list[PageImage] = field(default_factory=list)
    issues: set[str] = field(default_factory=set)
    fonts: dict[int, _Font] = field(default_factory=dict)
    missing: set[str] = field(default_factory=set)
    ops: int = 0
    moved: bool = True

    def place(self, x: float, y: float) -> tuple[float, float]:
        x0, _, _, y1 = self.box
        return (round(x - x0, 2), round(y1 - y, 2))

    def show(self, text: str, tm: _Matrix, ctm: _Matrix, size: float) -> None:
        if not text:
            return
        m = _mul(tm, ctm)
        x, y = self.place(*_apply(m, 0, 0))
        eff = abs(size * (m[3] or m[1])) or size
        last = self.runs[-1] if self.runs else None
        if last is not None and abs(last.y - y) <= max(1.0, 0.5 * eff):
            if self.moved and last.parts and not last.parts[-1].endswith(" "):
                last.parts.append(" ")
            last.parts.append(text)
        else:
            self.runs.append(_Run([text], x, y, round(eff, 2)))
        self.moved = False

    def font(self, resources: dict[str, Any], name: str) -> _Font | None:
        fonts = self.pdf.get(resources.get("Font"))
        ref = fonts.get(name) if isinstance(fonts, dict) else None
        if ref is None:
            return None
        key = ref.num if isinstance(ref, Ref) else id(ref)
        if key not in self.fonts:
            self.fonts[key] = _font(self.pdf, ref)
        f = self.fonts[key]
        if not f.embedded:
            self.missing.add(f.base or "unnamed")
        return f


def _skip_inline_image(lex: _Lexer) -> None:
    m = re.compile(rb"[\x00\t\n\x0c\r ]EI(?=[\x00\t\n\x0c\r ]|$)").search(lex.data, lex.pos)
    lex.pos = len(lex.data) if m is None else m.end()


def _run_content(  # noqa: C901, PLR0912, PLR0915
    c: _Content, data: bytes, resources: dict[str, Any], ctm0: _Matrix, depth: int
) -> None:
    lex = _Lexer(data)
    ops: list[Any] = []
    ctm = ctm0
    stack: list[_Matrix] = []
    tm = tlm = _ID
    leading = 0.0
    font: _Font | None = None
    size = 0.0

    def nums(k: int) -> list[float] | None:
        vals = ops[-k:] if len(ops) >= k else []
        if len(vals) != k or not all(isinstance(v, int | float) for v in vals):
            return None
        return [float(v) for v in vals]

    def show(s: Any) -> None:
        if font is None or not isinstance(s, bytes):
            return
        text, ok = font.decode(s)
        if not ok:
            c.issues.add("text_undecodable")
        c.show(text, tm, ctm, size)

    def newline() -> None:
        nonlocal tm, tlm
        tlm = _mul((1, 0, 0, 1, 0, -leading), tlm)
        tm = tlm
        c.moved = True

    while True:
        c.ops += 1
        if c.ops > OPS_MAX:
            c.issues.add("limit_exceeded")
            return
        try:
            t = lex.token()
        except ValueError:
            c.issues.add("content_unreadable")
            return
        if t is None:
            return
        if not isinstance(t, _Kw):
            if t in ("[", "<<"):
                try:
                    t = lex.value(t)
                except (ValueError, RecursionError):
                    c.issues.add("content_unreadable")
                    return
            ops.append(t)
            if len(ops) > 10_000:
                ops = ops[-100:]
            continue
        op = t.word
        if op == "q":
            stack.append(ctm)
        elif op == "Q":
            ctm = stack.pop() if stack else ctm0
        elif op == "cm" and (v := nums(6)):
            ctm = _mul(tuple(v), ctm)  # type: ignore[arg-type]
        elif op == "BT":
            tm = tlm = _ID
            c.moved = True
        elif op == "Tf" and len(ops) >= 2 and isinstance(ops[-2], Name):
            font = c.font(resources, str(ops[-2]))
            size = float(ops[-1]) if isinstance(ops[-1], int | float) else size
        elif op == "TL" and (v := nums(1)):
            leading = v[0]
        elif op in ("Td", "TD") and (v := nums(2)):
            if op == "TD":
                leading = -v[1]
            tlm = _mul((1, 0, 0, 1, v[0], v[1]), tlm)
            tm = tlm
            c.moved = True
        elif op == "Tm" and (v := nums(6)):
            tm = tlm = tuple(v)  # type: ignore[assignment]
            c.moved = True
        elif op == "T*":
            newline()
        elif op == "Tj" and ops:
            show(ops[-1])
        elif op in ("'", '"') and ops:
            newline()
            show(ops[-1])
        elif op == "TJ" and ops and isinstance(ops[-1], list):
            for item in ops[-1]:
                if isinstance(item, int | float) and item < -250 and c.runs:
                    c.moved = True
                else:
                    show(item)
        elif op == "Do" and ops and isinstance(ops[-1], Name):
            _draw(c, resources, str(ops[-1]), ctm, depth)
        elif op == "BI":
            _skip_inline_image(lex)
            c.issues.add("inline_image")
        ops = []


def _draw(c: _Content, resources: dict[str, Any], name: str, ctm: _Matrix, depth: int) -> None:
    pdf = c.pdf
    xo = pdf.get(resources.get("XObject"))
    ref = xo.get(name) if isinstance(xo, dict) else None
    o = pdf.obj(ref)
    if o is None or not isinstance(o.value, dict):
        return
    d = o.value
    sub = pdf.get(d.get("Subtype"))
    if sub == "Image":
        pts = [c.place(*_apply(ctm, x, y)) for x, y in ((0, 0), (1, 0), (0, 1), (1, 1))]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        w, h = pdf.get(d.get("Width")), pdf.get(d.get("Height"))
        if isinstance(w, int) and isinstance(h, int) and w > 0 and h > 0 and isinstance(ref, Ref):
            c.images.append(
                PageImage(
                    ref.num, w, h, _image_encoding(pdf, d), (min(xs), min(ys), max(xs), max(ys))
                )
            )
    elif sub == "Form" and depth < FORM_DEPTH_MAX:
        try:
            body = pdf.decoded(o)
        except _Undecodable as e:
            c.issues.add(e.code)
            return
        m = pdf.get(d.get("Matrix"))
        fm: _Matrix = (
            tuple(float(x) for x in m)  # type: ignore[assignment]
            if isinstance(m, list) and len(m) == 6 and all(isinstance(x, int | float) for x in m)
            else _ID
        )
        res = pdf.get(d.get("Resources"))
        _run_content(c, body, res if isinstance(res, dict) else resources, _mul(fm, ctm), depth + 1)


def _image_encoding(pdf: _Pdf, d: dict[str, Any]) -> str:
    f = pdf.get(d.get("Filter"))
    f = f[0] if isinstance(f, list) and len(f) == 1 else f
    f = pdf.get(f)
    if f == "DCTDecode":
        return "jpeg"
    cs = pdf.get(d.get("ColorSpace"))
    if f == "FlateDecode" and pdf.get(d.get("BitsPerComponent")) == 8:
        if cs == "DeviceGray":
            return "flate_gray"
        if cs == "DeviceRGB":
            return "flate_rgb"
    return "unsupported"


# -- pages ------------------------------------------------------------------------------------


def _page_unit(pdf: _Pdf, index: int, page: _Page, encrypted: bool) -> Unit:
    x0, y0, x1, y1 = page.box
    width, height = round(x1 - x0, 2), round(y1 - y0, 2)
    base = {"index": index, "kind": "page", "number": index + 1, "width": width, "height": height}
    if encrypted:
        return Unit(**base, status="encrypted", issues=("encrypted",))  # type: ignore[arg-type]
    c = _Content(pdf, page.box)
    contents = page.obj.get("Contents")
    items = pdf.get(contents) if not isinstance(contents, Ref) else contents
    refs = items if isinstance(items, list) else [contents] if contents is not None else []
    streams: list[bytes] = []
    for r in refs:
        o = pdf.obj(r)
        if o is None:
            c.issues.add("content_unreadable")
            continue
        try:
            streams.append(pdf.decoded(o))
        except _Undecodable as e:
            c.issues.add(e.code)
    if streams:
        _run_content(c, b"\n".join(streams), page.resources, _ID, 0)
    lines = tuple(
        Line("".join(r.parts), r.x, r.y, r.size) for r in c.runs if "".join(r.parts).strip()
    )
    text = "\n".join(ln.text for ln in lines)
    if c.missing:
        c.issues.add("font_not_embedded")
    status: UnitStatus
    if text.strip():
        status = "text"
    elif c.issues & {
        "content_unreadable",
        "filter_unsupported",
        "limit_exceeded",
        "text_undecodable",
    }:
        status = "failed"
    elif c.images:
        status = "image_only"
    else:
        status = "empty"
    return Unit(
        **base,  # type: ignore[arg-type]
        status=status,
        issues=tuple(sorted(c.issues)),
        images=tuple(c.images),
        text=text,
        lines=lines,
        n_chars=len(text),
        fonts_missing=tuple(sorted(c.missing)),
    )


def is_pdf(data: bytes) -> bool:
    return b"%PDF-" in data[:1024]


def read_pdf(data: bytes) -> DocumentRead:
    """Every page of a PDF with its status. Raises DocumentError only when the bytes are not a
    PDF at all; a damaged PDF is read with its failures."""
    if not is_pdf(data):
        raise DocumentError("unusable_content", "The file is not a PDF document.")
    pdf = _parse_objects(data)
    encrypted = "Encrypt" in pdf.trailer
    pages, more = _pages(pdf)
    units = tuple(_page_unit(pdf, i, p, encrypted) for i, p in enumerate(pages))
    issues: list[str] = []
    if encrypted:
        issues.append("encrypted")
    if more:
        issues.append("units_truncated")
    failures = 0 if units else 1
    return DocumentRead(
        format="pdf",
        status=status_of(units, failures),
        units=units,
        issues=tuple(issues),
        n_pages_declared=len(pages) + (1 if more else 0) if pages else None,
    )


# -- page images ------------------------------------------------------------------------------


def _png(width: int, height: int, color: int, rows: bytes) -> bytes:
    def chunk(kind: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body))
            + kind
            + body
            + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, color, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(rows, 6))
        + chunk(b"IEND", b"")
    )


def page_image_bytes(data: bytes, image_obj: int) -> tuple[bytes, str] | None:
    """The bytes and media type of one image a page draws: a JPEG as stored, or an 8-bit gray
    or RGB Flate image wrapped losslessly as PNG. None when it can't be extracted."""
    pdf = _parse_objects(data)
    o = pdf.objects.get(image_obj)
    if o is None or not isinstance(o.value, dict) or o.stream is None:
        return None
    d = o.value
    enc = _image_encoding(pdf, d)
    if enc == "jpeg":
        return (o.stream, "image/jpeg") if o.stream.startswith(b"\xff\xd8") else None
    if enc not in ("flate_gray", "flate_rgb"):
        return None
    w, h = pdf.get(d.get("Width")), pdf.get(d.get("Height"))
    if not isinstance(w, int) or not isinstance(h, int) or w * h > IMAGE_PIXELS_MAX:
        return None
    channels = 1 if enc == "flate_gray" else 3
    try:
        raw = pdf.inflate(o.stream)
    except _Undecodable:
        return None
    parms = pdf.get(d.get("DecodeParms"))
    predictor = pdf.get(parms.get("Predictor")) if isinstance(parms, dict) else None
    stride = w * channels
    if isinstance(predictor, int) and predictor >= 10:
        if len(raw) < (stride + 1) * h:
            return None
        rows = raw[: (stride + 1) * h]  # PNG predictors: each row already has its filter byte
    else:
        if len(raw) < stride * h:
            return None
        rows = b"".join(b"\x00" + raw[i * stride : (i + 1) * stride] for i in range(h))
    return _png(w, h, 0 if channels == 1 else 2, rows), "image/png"
