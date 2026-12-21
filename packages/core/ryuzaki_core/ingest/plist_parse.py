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
_XML_HEAD = re.compile(rb"^\s*(<\?xml[^>]*\?>)?\s*(<!--.*?-->\s*)*(<!DOCTYPE\s+plist[^\[>]*(\[.*?\])?\s*>\s*)?<plist[\s>]", re.S)


def is_binary_plist(data: bytes) -> bool:
    return data.startswith(BPLIST_MAGIC)


def is_xml_plist(data: bytes) -> bool:
    return _XML_HEAD.match(data[:4096]) is not None


def _esc(key: str) -> str:
    return key.replace("~", "~0").replace("/", "~1")


# -- binary ------------------------------------------------------------------------------------


class _Binary:
    def __init__(self, data: bytes, out: Parsed) -> None:
        self.d = data
        self.out = out
        self.n = len(data)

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
            out.error("trailer_invalid", "The object count is impossible for the file size.", t + 8, 8)
            return
        if self.table < 8 or self.table + self.count * self.osz > t:
            out.error("trailer_invalid", "The offset table lies outside the file.", t + 24, 8)
            return
        if top >= self.count:
            out.error("trailer_invalid", "The top object is not in the object table.", t + 16, 8)
            return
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

    def obj(
        self, ref: int, path: str, parent: int | None, stack: tuple[int, ...], key_at: int | None
    ) -> None:
        out, d = self.out, self.d
        out.step()
        shown = path or "/"
        if ref >= self.count:
            out.error("reference_out_of_range", f"Reference {ref} is not in the object table.", self.table, entry=parent)
            return
        if ref in stack:
            out.error("reference_cycle", f"Object {ref} contains itself.", self.offset_of(ref), entry=parent)
            return
        if len(stack) >= DEPTH_MAX:
            out.error("depth_exceeded", "Nesting deeper than the parser's limit.", self.offset_of(ref), entry=parent)
            return
        o = self.offset_of(ref)
        if o < 8 or o >= self.table:
            out.error("object_offset_out_of_range", f"Object {ref} starts outside the object area.", self.table + ref * self.osz, self.osz, parent)
            return
        marker = d[o]
        hi, lo = marker >> 4, marker & 0xF
        fields: list[RawField] = [
            RawField(name="object", offset=self.table + ref * self.osz, length=self.osz, value=ref),
            raw_field("marker", d, o, 1, marker),
        ]
        if key_at is not None:
            fields.append(RawField(name="key_object_offset", offset=key_at, length=1, value=key_at))
        base = dict(parent=parent, path=shown, offset=o, fields=tuple(fields))

        def bad(code: str, msg: str) -> None:
            out.error(code, msg, o, 1, parent)

        if hi == 0x0:
            words = {0x0: ("null", "none", None), 0x8: ("false", "boolean", False), 0x9: ("true", "boolean", True), 0xF: ("fill", "none", None)}
            if lo not in words:
                return bad("unknown_marker", f"Marker 0x{marker:02x} is not defined.")
            name, vk, val = words[lo]
            out.add(**base, kind="boolean" if vk == "boolean" else name, type_name=name, length=1, value_kind=vk, value=val)
            return
        if hi in (0x1, 0x2, 0x3):
            size = 1 << lo if hi != 0x3 else 8
            if (hi == 0x3 and lo != 0x3) or (hi == 0x1 and lo > 4) or (hi == 0x2 and lo not in (2, 3)):
                return bad("unknown_marker", f"Marker 0x{marker:02x} is not defined.")
            if o + 1 + size > self.table:
                return bad("object_truncated", "The value runs into the offset table.")
            raw = d[o + 1 : o + 1 + size]
            if hi == 0x1:
                ival = int.from_bytes(raw, "big", signed=size >= 8)
                out.add(**base, kind="integer", type_name=f"int{size * 8}", length=1 + size, value_kind="integer", value=ival)
                return
            fval = struct.unpack(">f" if size == 4 else ">d", raw)[0]
            if hi == 0x2:
                out.add(**base, kind="real", type_name=f"real{size * 8}", length=1 + size, value_kind="real", value=fval)
                return
            tf = time_field("date", fval, "apple_absolute_2001_utc", apple_utc(fval), o + 1, 8)
            out.add(**base, kind="date", type_name="date", length=9, value_kind="time", value=None, times=(tf,))
            return
        if hi in (0x4, 0x5, 0x6, 0x8):
            if hi == 0x8:
                count, extra = lo + 1, 0
            else:
                try:
                    count, extra = self.length(o, lo)
                except ValueError as e:
                    return bad(str(e), "The length after the marker is not readable.")
            nbytes = count * 2 if hi == 0x6 else count
            start = o + 1 + extra
            if start + nbytes > self.table:
                return bad("object_truncated", "The value runs into the offset table.")
            raw = d[start : start + nbytes]
            if hi == 0x8:
                uid = int.from_bytes(raw, "big")
                out.add(**base, kind="uid", type_name="uid", length=1 + nbytes, value_kind="integer", value=uid)
                return
            kind = {0x4: "data", 0x5: "string", 0x6: "string"}[hi]
            tname = {0x4: "data", 0x5: "ascii_string", 0x6: "utf16be_string"}[hi]
            vk: ValueKind = "bytes" if hi == 0x4 else "text"
            idx = out.add(
                **base, kind=kind, type_name=tname, length=1 + extra + nbytes, data_offset=start,
                data_length=nbytes, value_kind=vk, value_bytes=nbytes, value_digest=digest16(raw),
            )
            if hi == 0x4:
                out.keep(idx, raw.hex(), "bytes", "data bytes in hex")
            else:
                enc = "ascii" if hi == 0x5 else "utf-16-be"
                try:
                    out.keep(idx, raw.decode(enc), "text", f"decoded as {enc}")
                except UnicodeDecodeError:
                    out.keep(idx, raw.decode(enc, "replace"), "text", f"not valid {enc}; undecodable bytes replaced")
                    out.error("string_undecodable", f"The string is not valid {enc}.", start, nbytes, idx)
            return
        if hi in (0xA, 0xD):
            try:
                count, extra = self.length(o, lo)
            except ValueError as e:
                return bad(str(e), "The length after the marker is not readable.")
            nrefs = count * (2 if hi == 0xD else 1)
            at = o + 1 + extra
            if at + nrefs * self.rsz > self.table:
                return bad("object_truncated", "The references run into the offset table.")
            kind = "array" if hi == 0xA else "dict"
            idx = out.add(**base, kind=kind, type_name=kind, length=1 + extra + nrefs * self.rsz, value_kind="container", n_children=count)
            inner = (*stack, ref)
            if hi == 0xA:
                for i, r in enumerate(self.refs(at, count)):
                    self.obj(r, f"{path}/{i}", idx, inner, None)
                return
            keys = self.refs(at, count)
            vals = self.refs(at + count * self.rsz, count)
            for i, (kr, vr) in enumerate(zip(keys, vals, strict=True)):
                name, key_at = self.key(kr, idx)
                self.obj(vr, f"{path}/{_esc(name if name is not None else f'[key {i}]')}", idx, inner, key_at)
            return
        bad("unknown_marker", f"Marker 0x{marker:02x} is not defined.")

    def key(self, ref: int, parent: int) -> tuple[str | None, int | None]:
        if ref >= self.count:
            self.out.error("reference_out_of_range", f"Key reference {ref} is not in the object table.", self.table, entry=parent)
            return None, None
        o = self.offset_of(ref)
        if o < 8 or o >= self.table:
            self.out.error("object_offset_out_of_range", f"Key object {ref} starts outside the object area.", self.table + ref * self.osz, self.osz, parent)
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


def _xml(data: bytes, out: Parsed) -> None:
    head = data[:200].lower()
    m = re.search(rb"encoding\s*=\s*[\"']([^\"']+)[\"']", head)
    enc = m.group(1).decode("ascii", "replace") if m else "utf-8"
    if data.startswith((b"\xff\xfe", b"\xfe\xff")) or enc.replace("_", "-") not in ("utf-8", "utf8"):
        out.header.append(RawField(name="encoding", offset=0, length=0, value=enc))
        out.error("unsupported_encoding", "Only UTF-8 XML property lists are read.", 0)
        return
    out.header.append(RawField(name="encoding", offset=0, length=0, value="utf-8"))
    p = expat.ParserCreate()
    p.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)

    def refuse(*_: object) -> None:
        raise _Refused

    p.EntityDeclHandler = refuse
    p.ExternalEntityRefHandler = refuse  # type: ignore[assignment]
    stack: list[_Frame] = []
    text: list[str] = []
    content_at = 0

    def tag_end(at: int) -> int:
        gt = data.find(b">", at)
        return gt + 1 if gt >= 0 else len(data)

    def place(name: str) -> tuple[str, int | None]:
        """Path and parent entry of a new value in the current container (consumes its key)."""
        if not stack or stack[-1].tag not in _CONTAINERS:
            return "/", None
        top = stack[-1]
        base = "" if top.path == "/" else top.path
        n = top.children
        top.children += 1
        if top.tag == "array":
            return f"{base}/{n}", top.entry
        key, top.key = top.key, None
        if key is None:
            out.error("value_without_key", f"A <{name}> in a dict has no <key>.", p.CurrentByteIndex, entry=top.entry)
            key = f"[no key {n}]"
        return f"{base}/{_esc(key)}", top.entry

    def start(name: str, attrs: dict[str, str]) -> None:
        nonlocal content_at
        out.step()
        at = p.CurrentByteIndex
        if len(stack) >= DEPTH_MAX:
            raise Budget
        text.clear()
        content_at = tag_end(at)
        if name == "plist":
            out.header.append(RawField(name="plist_version", offset=at, length=0, value=attrs.get("version")))
            stack.append(_Frame("plist", at))
        elif name == "key":
            if not stack or stack[-1].tag != "dict":
                out.error("unexpected_element", "A <key> outside a dict.", at)
            stack.append(_Frame("key", at))
        elif name not in _SCALARS | _CONTAINERS:
            out.error("unexpected_element", f"<{name}> is not a property list element.", at)
            stack.append(_Frame(name, at))
        else:
            path, parent = place(name)
            entry = parent
            if name in _CONTAINERS:
                entry = out.add(parent=parent, path=path, kind=name, type_name=name, offset=at, length=0, value_kind="container", n_children=0)
            stack.append(_Frame(name, at, path, entry))

    def end(name: str) -> None:
        f = stack.pop()
        at = p.CurrentByteIndex
        if data[at : at + 2] != b"</":  # an empty-element tag (<true/>): expat reports past it
            at = stop = tag_end(f.begin)
        else:
            stop = tag_end(at)
        body = "".join(text)
        text.clear()
        c0 = content_at
        clen = max(0, at - c0)
        if name == "key":
            if stack and stack[-1].tag == "dict":
                if stack[-1].key is not None:
                    out.error("key_without_value", "A <key> is followed by another <key>.", f.begin, entry=stack[-1].entry)
                stack[-1].key = body
            return
        if name in _CONTAINERS:
            if name == "dict" and f.key is not None:
                out.error("key_without_value", "The dict ends after a <key> with no value.", at, entry=f.entry)
            if f.entry is not None and f.entry < len(out.entries):
                e = out.entries[f.entry]
                out.entries[f.entry] = e.model_copy(update={"length": stop - f.begin, "n_children": f.children})
            return
        if name not in _SCALARS:
            return
        _scalar(out, name, body, f, stop, c0, clen)

    p.StartElementHandler = start
    p.EndElementHandler = end
    p.CharacterDataHandler = text.append
    try:
        p.Parse(data, True)
    except _Refused:
        out.error("entity_refused", "Entity declarations and external entities are not read.", max(0, p.CurrentByteIndex))
    except Budget:
        out.budget_exhausted = True
        out.error("budget_exhausted", "The parse stopped at its work budget.", max(0, p.CurrentByteIndex))
    except expat.ExpatError as e:
        out.error("xml_syntax", f"XML error: {expat.ErrorString(e.code)}.", max(0, p.ErrorByteIndex))


def _scalar(out: Parsed, name: str, body: str, f: _Frame, stop: int, c0: int, clen: int) -> None:
    kind = "boolean" if name in ("true", "false") else name
    common: dict[str, object] = dict(parent=f.entry, path=f.path, kind=kind, type_name=name, offset=f.begin, length=stop - f.begin)
    if name not in ("true", "false"):
        common |= {"data_offset": c0, "data_length": clen}
    raw = body.strip()
    if name in ("true", "false"):
        out.add(**common, value_kind="boolean", value=name == "true")
        return
    if name in ("integer", "real", "date"):
        common["fields"] = (RawField(name="text_as_written", offset=c0, length=clen, value=raw),)
    if name == "integer":
        try:
            out.add(**common, value_kind="integer", value=int(raw, 16) if raw.lower().startswith("0x") else int(raw))
        except ValueError:
            idx = out.add(**common, value_kind="none")
            out.error("invalid_integer", "The <integer> text is not an integer.", c0, clen, idx)
        return
    if name == "real":
        try:
            out.add(**common, value_kind="real", value=float(raw))
        except ValueError:
            idx = out.add(**common, value_kind="none")
            out.error("invalid_real", "The <real> text is not a number.", c0, clen, idx)
        return
    if name == "date":
        utc = None
        try:
            utc = datetime.strptime(raw, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).isoformat().replace("+00:00", "Z")
        except ValueError:
            pass
        idx = out.add(**common, value_kind="time", times=(time_field("date", raw, "iso8601_utc_as_written", utc, c0, clen),))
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
    _xml(data, out)
    return out
