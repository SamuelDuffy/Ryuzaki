"""Read-only Apple property list parser with byte offsets (version `plist-parse-1`).

Binary (`bplist00`): the 32-byte trailer, the offset table and every object reached from the
top object, following Apple's published layout (CFBinaryPList.c): marker nibbles, length
continuation integers, big-endian integers (8-byte signed, 16-byte as two's complement), reals,
dates (seconds since 2001-01-01 UTC, kept as the stored double), data, ASCII and UTF-16BE
strings, UIDs, arrays and dictionaries. Shared objects are listed at every place they are
referenced; a reference back into the current path is a `reference_cycle` error. Objects
outside the object area are errors at their offset.

XML: parsed with expat directly so every element keeps its byte offset. Entity declarations,
external entities and DTD loading are refused (no expansion), only UTF-8 is supported, and the
first syntax error stops the parse with the byte index expat reports. Values keep the text as
written beside the typed value.

The listing withholds text and data values (byte count and digest); `Parsed.decoded` holds them
for the audited byte view.
"""

from __future__ import annotations

import base64
import binascii
import re
import struct
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from xml.parsers import expat

from ..schemas.exported_artifacts import RawField, ValueKind
from .exported_common import (
    DEPTH_MAX,
    Budget,
    Parsed,
    apple_utc,
    digest16,
    raw_field,
    time_field,
)

PLIST_PARSE_VERSION = "plist-parse-1"
BPLIST_MAGIC = b"bplist00"
_XML_HEAD = re.compile(
    rb"^\s*(<\?xml[^>]*\?>)?\s*(<!--.*?-->\s*)*(<!DOCTYPE\s+plist[^\[>]*(\[.*?\])?\s*>\s*)?<plist[\s>]",
    re.S,
)


def is_binary_plist(data: bytes) -> bool:
    return data.startswith(BPLIST_MAGIC)


def is_xml_plist(data: bytes) -> bool:
    return _XML_HEAD.match(data[:4096]) is not None


def _esc(key: str) -> str:
    return key.replace("~", "~0").replace("/", "~1")


# -- binary ------------------------------------------------------------------------------------


class _Bad(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(code)
        self.code = code
        self.message = message


_WORDS: dict[int, tuple[str, ValueKind, bool | None]] = {
    0x0: ("null", "none", None),
    0x8: ("false", "boolean", False),
    0x9: ("true", "boolean", True),
    0xF: ("fill", "none", None),
}
_BLOBS: dict[int, tuple[str, str, str | None]] = {
    0x4: ("data", "data", None),
    0x5: ("string", "ascii_string", "ascii"),
    0x6: ("string", "utf16be_string", "utf-16-be"),
}


class _Binary:
    def __init__(self, data: bytes, out: Parsed) -> None:
        self.d = data
        self.out = out
        self.n = len(data)
        self.visits = 0
        self.visit_cap = 0

    def run(self) -> None:
        d, out, n = self.d, self.out, self.n
        out.header.append(raw_field("magic", d, 0, 8, "bplist00"))
        if n < 8 + 32:
            out.error("truncated", "The file ends before the 32-byte trailer.", n)
            return
        t = n - 32
        sort_version = d[t + 5]
        self.osz = d[t + 6]
        self.rsz = d[t + 7]
        self.count = int.from_bytes(d[t + 8 : t + 16], "big")
        top = int.from_bytes(d[t + 16 : t + 24], "big")
        self.table = int.from_bytes(d[t + 24 : t + 32], "big")
        out.header += [
            raw_field("trailer_sort_version", d, t + 5, 1, sort_version),
            raw_field("offset_int_size", d, t + 6, 1, self.osz),
            raw_field("object_ref_size", d, t + 7, 1, self.rsz),
            raw_field("num_objects", d, t + 8, 8, self.count),
            raw_field("top_object", d, t + 16, 8, top),
            raw_field("offset_table_offset", d, t + 24, 8, self.table),
        ]
        if not (1 <= self.osz <= 8 and 1 <= self.rsz <= 8):
            out.error("trailer_invalid", "Offset or reference size is not 1 to 8 bytes.", t + 6, 2)
            return
        if self.count == 0 or self.count > n:
            out.error(
                "trailer_invalid", "The object count is impossible for the file size.", t + 8, 8
            )
            return
        if self.table < 8 or self.table + self.count * self.osz > t:
            out.error("trailer_invalid", "The offset table lies outside the file.", t + 24, 8)
            return
        if top >= self.count:
            out.error("trailer_invalid", "The top object is not in the object table.", t + 16, 8)
            return
        # Shared objects are listed where referenced; this caps the visits sharing allows.
        self.visit_cap = max(10 * self.count, 100_000)
        try:
            self.obj(top, "", None, (), None)
        except Budget:
            out.budget_exhausted = True
            out.error("budget_exhausted", "The parse stopped at its work budget.", 0)

    def offset_of(self, ref: int) -> int:
        at = self.table + ref * self.osz
        return int.from_bytes(self.d[at : at + self.osz], "big")

    def length(self, o: int, lo: int) -> tuple[int, int]:
        """(count, bytes used after the marker) for a marker's length nibble."""
        if lo != 0xF:
            return lo, 0
        if o + 1 >= self.table:
            raise ValueError("length_truncated")
        m = self.d[o + 1]
        if m >> 4 != 0x1 or (m & 0xF) > 3:
            raise ValueError("length_invalid")
        size = 1 << (m & 0xF)
        if o + 2 + size > self.table:
            raise ValueError("length_truncated")
        return int.from_bytes(self.d[o + 2 : o + 2 + size], "big"), 1 + size

    def refs(self, at: int, k: int) -> list[int]:
        r = self.rsz
        return [int.from_bytes(self.d[at + i * r : at + (i + 1) * r], "big") for i in range(k)]

    def locate(self, ref: int, parent: int | None, stack: tuple[int, ...]) -> int | None:
        """The object's offset, or None after recording why it can't be read."""
        out = self.out
        if ref >= self.count:
            msg = f"Reference {ref} is not in the object table."
            out.error("reference_out_of_range", msg, self.table, entry=parent)
            return None
        o = self.offset_of(ref)
        if ref in stack:
            out.error("reference_cycle", f"Object {ref} contains itself.", o, entry=parent)
            return None
        if len(stack) >= DEPTH_MAX:
            out.error("depth_exceeded", "Nesting deeper than the parser's limit.", o, entry=parent)
            return None
        if o < 8 or o >= self.table:
            at = self.table + ref * self.osz
            msg = f"Object {ref} starts outside the object area."
            out.error("object_offset_out_of_range", msg, at, self.osz, parent)
            return None
        return o

    def obj(
        self, ref: int, path: str, parent: int | None, stack: tuple[int, ...], key_at: int | None
    ) -> None:
        self.out.step()
        self.visits += 1
        if self.visits > self.visit_cap:
            raise Budget
        o = self.locate(ref, parent, stack)
        if o is None:
            return
        marker = self.d[o]
        fields: list[RawField] = [
            RawField(name="object", offset=self.table + ref * self.osz, length=self.osz, value=ref),
            raw_field("marker", self.d, o, 1, marker),
        ]
        if key_at is not None:
            fields.append(RawField(name="key_object_offset", offset=key_at, length=1, value=key_at))
        base: dict[str, Any] = dict(parent=parent, path=path or "/", offset=o, fields=tuple(fields))
        hi = marker >> 4
        try:
            if hi == 0x0:
                self.simple(o, base)
            elif hi in (0x1, 0x2, 0x3):
                self.number(o, base)
            elif hi in (0x4, 0x5, 0x6, 0x8):
                self.blob(o, base)
            elif hi in (0xA, 0xD):
                self.container(o, base, path, (*stack, ref))
            else:
                raise _Bad("unknown_marker", f"Marker 0x{marker:02x} is not defined.")
        except _Bad as e:
            self.out.error(e.code, e.message, o, 1, parent)

    def simple(self, o: int, base: dict[str, Any]) -> None:
        lo = self.d[o] & 0xF
        if lo not in _WORDS:
            raise _Bad("unknown_marker", f"Marker 0x{self.d[o]:02x} is not defined.")
        name, vk, val = _WORDS[lo]
        kind = "boolean" if vk == "boolean" else name
        self.out.add(**base, kind=kind, type_name=name, length=1, value_kind=vk, value=val)

    def number(self, o: int, base: dict[str, Any]) -> None:
        hi, lo = self.d[o] >> 4, self.d[o] & 0xF
        if (hi == 0x3 and lo != 0x3) or (hi == 0x1 and lo > 4) or (hi == 0x2 and lo not in (2, 3)):
            raise _Bad("unknown_marker", f"Marker 0x{self.d[o]:02x} is not defined.")
        size = 1 << lo if hi != 0x3 else 8
        if o + 1 + size > self.table:
            raise _Bad("object_truncated", "The value runs into the offset table.")
        raw = self.d[o + 1 : o + 1 + size]
        common = dict(base, length=1 + size)
        if hi == 0x1:
            ival = int.from_bytes(raw, "big", signed=size >= 8)
            self.out.add(
                **common,
                kind="integer",
                type_name=f"int{size * 8}",
                value_kind="integer",
                value=ival,
            )
            return
        fval = struct.unpack(">f" if size == 4 else ">d", raw)[0]
        if hi == 0x2:
            self.out.add(
                **common, kind="real", type_name=f"real{size * 8}", value_kind="real", value=fval
            )
            return
        tf = time_field("date", fval, "apple_absolute_2001_utc", apple_utc(fval), o + 1, 8)
        self.out.add(**common, kind="date", type_name="date", value_kind="time", times=(tf,))

    def counted(self, o: int) -> tuple[int, int]:
        try:
            return self.length(o, self.d[o] & 0xF)
        except ValueError as e:
            raise _Bad(str(e), "The length after the marker is not readable.") from None

    def blob(self, o: int, base: dict[str, Any]) -> None:
        out, hi = self.out, self.d[o] >> 4
        count, extra = ((self.d[o] & 0xF) + 1, 0) if hi == 0x8 else self.counted(o)
        nbytes = count * 2 if hi == 0x6 else count
        start = o + 1 + extra
        if start + nbytes > self.table:
            raise _Bad("object_truncated", "The value runs into the offset table.")
        raw = self.d[start : start + nbytes]
        if hi == 0x8:
            uid = int.from_bytes(raw, "big")
            out.add(
                **base,
                kind="uid",
                type_name="uid",
                length=1 + nbytes,
                value_kind="integer",
                value=uid,
            )
            return
        kind, tname, enc = _BLOBS[hi]
        idx = out.add(
            **base,
            kind=kind,
            type_name=tname,
            length=1 + extra + nbytes,
            data_offset=start,
            data_length=nbytes,
            value_kind="bytes" if enc is None else "text",
            value_bytes=nbytes,
            value_digest=digest16(raw),
        )
        if enc is None:
            out.keep(idx, raw.hex(), "bytes", "data bytes in hex")
            return
        try:
            out.keep(idx, raw.decode(enc), "text", f"decoded as {enc}")
        except UnicodeDecodeError:
            note = f"not valid {enc}; undecodable bytes replaced"
            out.keep(idx, raw.decode(enc, "replace"), "text", note)
            out.error("string_undecodable", f"The string is not valid {enc}.", start, nbytes, idx)

    def container(self, o: int, base: dict[str, Any], path: str, inner: tuple[int, ...]) -> None:
        is_dict = self.d[o] >> 4 == 0xD
        count, extra = self.counted(o)
        nrefs = count * (2 if is_dict else 1)
        at = o + 1 + extra
        if at + nrefs * self.rsz > self.table:
            raise _Bad("object_truncated", "The references run into the offset table.")
        kind = "dict" if is_dict else "array"
        idx = self.out.add(
            **base,
            kind=kind,
            type_name=kind,
            length=1 + extra + nrefs * self.rsz,
            value_kind="container",
            n_children=count,
        )
        if not is_dict:
            for i, r in enumerate(self.refs(at, count)):
                self.obj(r, f"{path}/{i}", idx, inner, None)
            return
        keys = self.refs(at, count)
        vals = self.refs(at + count * self.rsz, count)
        for i, (kr, vr) in enumerate(zip(keys, vals, strict=True)):
            name, key_at = self.key(kr, idx)
            label = _esc(name) if name is not None else f"[key {i}]"
            self.obj(vr, f"{path}/{label}", idx, inner, key_at)

    def key(self, ref: int, parent: int) -> tuple[str | None, int | None]:
        if ref >= self.count:
            self.out.error(
                "reference_out_of_range",
                f"Key reference {ref} is not in the object table.",
                self.table,
                entry=parent,
            )
            return None, None
        o = self.offset_of(ref)
        if o < 8 or o >= self.table:
            self.out.error(
                "object_offset_out_of_range",
                f"Key object {ref} starts outside the object area.",
                self.table + ref * self.osz,
                self.osz,
                parent,
            )
            return None, None
        m = self.d[o]
        if m >> 4 not in (0x5, 0x6):
            self.out.error("key_not_string", "A dictionary key is not a string.", o, 1, parent)
            return None, o
        try:
            count, extra = self.length(o, m & 0xF)
        except ValueError:
            self.out.error("length_invalid", "The key's length is not readable.", o, 1, parent)
            return None, o
        nb = count * (2 if m >> 4 == 0x6 else 1)
        raw = self.d[o + 1 + extra : o + 1 + extra + nb]
        return raw.decode("ascii" if m >> 4 == 0x5 else "utf-16-be", "replace"), o


# -- XML ---------------------------------------------------------------------------------------

_SCALARS = {"string", "integer", "real", "true", "false", "date", "data"}
_CONTAINERS = {"dict", "array"}


class _Refused(Exception):
    pass


@dataclass
class _Frame:
    tag: str
    begin: int
    path: str = "/"
    entry: int | None = None
    """The container's entry, or the parent entry of a scalar."""
    key: str | None = None
    children: int = 0


def _utf8_only(data: bytes, out: Parsed) -> bool:
    m = re.search(rb"encoding\s*=\s*[\"']([^\"']+)[\"']", data[:200].lower())
    enc = m.group(1).decode("ascii", "replace") if m else "utf-8"
    ok = not data.startswith((b"\xff\xfe", b"\xfe\xff")) and enc.replace("_", "-") in (
        "utf-8",
        "utf8",
    )
    out.header.append(RawField(name="encoding", offset=0, length=0, value=enc))
    if not ok:
        out.error("unsupported_encoding", "Only UTF-8 XML property lists are read.", 0)
    return ok


def _refuse(*_: object) -> None:
    raise _Refused


class _Xml:
    def __init__(self, data: bytes, out: Parsed) -> None:
        self.d = data
        self.out = out
        self.stack: list[_Frame] = []
        self.text: list[str] = []
        self.content_at = 0
        self.p = expat.ParserCreate()
        self.p.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
        self.p.EntityDeclHandler = _refuse
        self.p.ExternalEntityRefHandler = _refuse  # type: ignore[assignment]
        self.p.StartElementHandler = self.start
        self.p.EndElementHandler = self.end
        self.p.CharacterDataHandler = self.text.append

    def run(self) -> None:
        out, p = self.out, self.p
        try:
            p.Parse(self.d, True)
        except _Refused:
            msg = "Entity declarations and external entities are not read."
            out.error("entity_refused", msg, max(0, p.CurrentByteIndex))
        except Budget:
            out.budget_exhausted = True
            msg = "The parse stopped at its work budget."
            out.error("budget_exhausted", msg, max(0, p.CurrentByteIndex))
        except expat.ExpatError as e:
            msg = f"XML error: {expat.ErrorString(e.code)}."
            out.error("xml_syntax", msg, max(0, p.ErrorByteIndex))

    def tag_end(self, at: int) -> int:
        gt = self.d.find(b">", at)
        return gt + 1 if gt >= 0 else len(self.d)

    def place(self, name: str) -> tuple[str, int | None]:
        """Path and parent entry of a new value in the current container (consumes its key)."""
        if not self.stack or self.stack[-1].tag not in _CONTAINERS:
            return "/", None
        top = self.stack[-1]
        base = "" if top.path == "/" else top.path
        n = top.children
        top.children += 1
        if top.tag == "array":
            return f"{base}/{n}", top.entry
        key, top.key = top.key, None
        if key is None:
            msg = f"A <{name}> in a dict has no <key>."
            self.out.error("value_without_key", msg, self.p.CurrentByteIndex, entry=top.entry)
            key = f"[no key {n}]"
        return f"{base}/{_esc(key)}", top.entry

    def start(self, name: str, attrs: dict[str, str]) -> None:
        out, stack = self.out, self.stack
        out.step()
        at = self.p.CurrentByteIndex
        if len(stack) >= DEPTH_MAX:
            raise Budget
        self.text.clear()
        self.content_at = self.tag_end(at)
        if name == "plist":
            version = attrs.get("version")
            out.header.append(RawField(name="plist_version", offset=at, length=0, value=version))
            stack.append(_Frame("plist", at))
            return
        if name not in _SCALARS | _CONTAINERS | {"key"}:
            out.error("unexpected_element", f"<{name}> is not a property list element.", at)
        elif name == "key" and (not stack or stack[-1].tag != "dict"):
            out.error("unexpected_element", "A <key> outside a dict.", at)
        if name == "key" or name not in _SCALARS | _CONTAINERS:
            stack.append(_Frame(name, at))
            return
        path, entry = self.place(name)
        if name in _CONTAINERS:
            entry = out.add(
                parent=entry,
                path=path,
                kind=name,
                type_name=name,
                offset=at,
                length=0,
                value_kind="container",
                n_children=0,
            )
        stack.append(_Frame(name, at, path, entry))

    def end(self, name: str) -> None:
        f = self.stack.pop()
        at = self.p.CurrentByteIndex
        if self.d[at : at + 2] != b"</":  # an empty-element tag (<true/>): expat reports past it
            at = stop = self.tag_end(f.begin)
        else:
            stop = self.tag_end(at)
        body = "".join(self.text)
        self.text.clear()
        if name == "key":
            self.end_key(f, body)
        elif name in _CONTAINERS:
            self.end_container(f, at, stop)
        elif name in _SCALARS:
            c0 = self.content_at
            _scalar(self.out, name, body, f, stop, c0, max(0, at - c0))

    def end_key(self, f: _Frame, body: str) -> None:
        if not self.stack or self.stack[-1].tag != "dict":
            return
        top = self.stack[-1]
        if top.key is not None:
            msg = "A <key> is followed by another <key>."
            self.out.error("key_without_value", msg, f.begin, entry=top.entry)
        top.key = body

    def end_container(self, f: _Frame, at: int, stop: int) -> None:
        out = self.out
        if f.tag == "dict" and f.key is not None:
            msg = "The dict ends after a <key> with no value."
            out.error("key_without_value", msg, at, entry=f.entry)
        if f.entry is not None and f.entry < len(out.entries):
            e = out.entries[f.entry]
            update = {"length": stop - f.begin, "n_children": f.children}
            out.entries[f.entry] = e.model_copy(update=update)


def _xml_date(raw: str) -> str | None:
    try:
        dt = datetime.strptime(raw, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None
    return dt.isoformat().replace("+00:00", "Z")


def _number(out: Parsed, name: str, raw: str, common: dict[str, Any], c0: int, clen: int) -> None:
    try:
        if name == "integer":
            value: int | float = int(raw, 16) if raw.lower().startswith("0x") else int(raw)
        else:
            value = float(raw)
    except ValueError:
        idx = out.add(**common, value_kind="none")
        out.error(f"invalid_{name}", f"The <{name}> text is not a number.", c0, clen, idx)
        return
    out.add(**common, value_kind=name, value=value)


def _scalar(out: Parsed, name: str, body: str, f: _Frame, stop: int, c0: int, clen: int) -> None:
    common: dict[str, Any] = dict(
        parent=f.entry,
        path=f.path,
        kind=name,
        type_name=name,
        offset=f.begin,
        length=stop - f.begin,
    )
    if name in ("true", "false"):
        out.add(**(common | {"kind": "boolean"}), value_kind="boolean", value=name == "true")
        return
    common |= {"data_offset": c0, "data_length": clen}
    raw = body.strip()
    if name in ("integer", "real", "date"):
        common["fields"] = (RawField(name="text_as_written", offset=c0, length=clen, value=raw),)
    if name in ("integer", "real"):
        _number(out, name, raw, common, c0, clen)
        return
    if name == "date":
        utc = _xml_date(raw)
        tf = time_field("date", raw, "iso8601_utc_as_written", utc, c0, clen)
        idx = out.add(**common, value_kind="time", times=(tf,))
        if utc is None:
            out.error("invalid_date", "The <date> text is not YYYY-MM-DDTHH:MM:SSZ.", c0, clen, idx)
        return
    if name == "string":
        b = body.encode("utf-8")
        idx = out.add(**common, value_kind="text", value_bytes=len(b), value_digest=digest16(b))
        out.keep(idx, body, "text", "XML text as UTF-8, entities resolved")
        return
    try:
        blob = base64.b64decode(re.sub(r"\s+", "", body), validate=True)
    except (binascii.Error, ValueError):
        idx = out.add(**common, value_kind="none")
        out.error("invalid_base64", "The <data> text is not base64.", c0, clen, idx)
        return
    idx = out.add(**common, value_kind="bytes", value_bytes=len(blob), value_digest=digest16(blob))
    out.keep(idx, blob.hex(), "bytes", "base64 decoded, shown in hex")


def parse_plist(data: bytes) -> Parsed:
    if is_binary_plist(data):
        out = Parsed("plist_binary", "plist_parse", PLIST_PARSE_VERSION)
        _Binary(data, out).run()
        return out
    out = Parsed("plist_xml", "plist_parse", PLIST_PARSE_VERSION)
    if _utf8_only(data, out):
        _Xml(data, out).run()
    return out
