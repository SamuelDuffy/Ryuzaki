"""Source witness: a look at the original bytes of one record's start tag, independent of both
parsers. XML parsers must replace a literal newline, carriage return or tab inside an attribute
value with a space (attribute-value normalization), so both parsers hand over a changed value
and agree with each other. Only the bytes show it. This finds those characters; it reads the
tag with a quote-aware scan, not with an XML library."""

from __future__ import annotations

import re

_ATTR = re.compile(rb"([A-Za-z_][A-Za-z0-9_.:-]*)\s*=\s*(?:\"([^\"]*)\"|'([^']*)')")
_TAG_MAX = 1 << 20


def start_tag(data: bytes, offset: int) -> bytes | None:
    """The bytes of the start tag that begins at `offset`, or None when it does not end."""
    quote = 0
    for i in range(offset, min(len(data), offset + _TAG_MAX)):
        c = data[i]
        if quote:
            if c == quote:
                quote = 0
        elif c in (0x22, 0x27):
            quote = c
        elif c == 0x3E:
            return data[offset : i + 1]
    return None


def _attrs(tag: bytes) -> dict[str, int]:
    out: dict[str, int] = {}
    for m in _ATTR.finditer(tag):
        value = m.group(2) if m.group(2) is not None else m.group(3)
        n = value.count(b"\n") + value.count(b"\r") + value.count(b"\t")
        if n:
            out[m.group(1).decode("ascii")] = n
    return out


def collapsed_whitespace(data: bytes, offset: int) -> dict[str, int]:
    """Attribute name -> number of literal newline, carriage return and tab bytes in its value,
    over the record's start tag and, for an `<mms>`, the start tags of its `<part>` children
    (those up to the next `</mms>`)."""
    tag = start_tag(data, offset)
    if tag is None or not tag.startswith(b"<"):
        return {}
    out = _attrs(tag)
    if tag.startswith(b"<mms") and not tag.endswith(b"/>"):
        end = data.find(b"</mms>", offset)
        for m in re.finditer(rb"<part[\s/>]", data[offset : end if end >= 0 else len(data)]):
            part = start_tag(data, offset + m.start())
            for k, v in (_attrs(part) if part else {}).items():
                out[k] = out.get(k, 0) + v
    return out
