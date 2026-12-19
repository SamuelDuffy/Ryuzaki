"""Parser B: a DOM reader (ElementTree, the whole tree in memory).

The file is parsed to a tree and each child of the root is read as a row. Rows are known by
their ordinal among the root's children; this parser does not know byte offsets. A syntax error
rejects the whole document, so recovery is by cutting: the tree is rebuilt from the longest
prefix that closes cleanly, and everything after the damaged place is reported as one unparsed
remainder (it is not guessed at). Its field policies differ from parser A's on purpose where
the format is ambiguous: a time written with no zone is read as UTC (declared), and whitespace
inside an address is removed (declared).
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta

from .model import Issue, Parsed, Read, Row

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MS_MAX = 4_102_444_800_000
_CUTS = re.compile(rb"/>|</sms>|</mms>")
_TRIES = 200
_KNOWN = frozenset(
    re.findall(
        r"\S+",
        "_id protocol address date type subject body toa sc_toa service_center read status locked "
        "date_sent readable_date contact_name msg_box m_id m_type sub sub_cs ct_t ct_l exp pri rr "
        "rpt_a resp_st st tr_id retr_st retr_txt retr_txt_cs read_status ct_cls resp_txt d_tm "
        "d_rpt "
        "seen text_only v callback_set reserved sim_slot creator app_id msg_id",
    )
)


def _is_int(raw: str) -> bool:
    return raw.isascii() and raw.lstrip("-").isdigit() and len(raw) <= 19


def _number(raw: str | None) -> Read:
    if raw is None:
        return Read("absent")
    return Read("ok", int(raw), raw) if _is_int(raw) else Read("unreadable", None, raw)


def _time(raw: str | None) -> Read:
    if raw is None:
        return Read("absent")
    if _is_int(raw):
        ms = int(raw)
        return Read("ok", ms, raw) if 0 <= ms <= _MS_MAX else Read("unreadable", None, raw)
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return Read("unreadable", None, raw)
    rule = "iso_offset_to_epoch_ms"
    if dt.tzinfo is None:
        dt, rule = dt.replace(tzinfo=UTC), "naive_assumed_utc"
    ms = (dt - _EPOCH) // timedelta(milliseconds=1)
    if not 0 <= ms <= _MS_MAX:
        return Read("unreadable", None, raw)
    return Read("ok", ms, raw, rule)


def _address(raw: str | None) -> Read:
    if raw is None:
        return Read("absent")
    squeezed = "".join(raw.split())
    return Read("ok", squeezed, raw, "address_whitespace_stripped" if squeezed != raw else None)


def _text(raw: str | None) -> Read:
    return Read("absent") if raw is None else Read("ok", raw, raw)


def _row(ordinal: int, e: ET.Element) -> Row:
    a = e.attrib
    n_unread = 0
    texts: list[str] = []
    if e.tag == "mms":
        for part in e.findall("./parts/part"):
            if part.get("ct") == "text/plain" and part.get("text") is not None:
                texts.append(part.get("text", ""))
            else:
                n_unread += 1
        body = Read("ok", "".join(texts), "".join(texts)) if texts else Read("absent")
    else:
        body = _text(a.get("body"))
    fields = {
        "native_id": _text(a["_id"] if "_id" in a else a.get("m_id")),
        "address": _address(a.get("address")),
        "time": _time(a.get("date")),
        "direction": _number(a.get("type") if e.tag == "sms" else a.get("msg_box")),
        "body": body,
        "read": _number(a.get("read")),
    }
    unknown = tuple(sorted(set(a) - _KNOWN))
    return Row(ordinal, e.tag, None, None, fields, unknown, n_unread)


def _offset(data: bytes, line: int, col: int) -> int:
    starts = [0]
    for m in re.finditer(rb"\n", data):
        starts.append(m.end())
    return min(starts[min(line, len(starts)) - 1] + col, len(data))


def _tree(data: bytes) -> tuple[ET.Element | None, ET.ParseError | None]:
    try:
        return ET.fromstring(data), None
    except ET.ParseError as e:
        return None, e


def _line(e: ET.ParseError) -> tuple[int, int]:
    pos = getattr(e, "position", (1, 0))
    return int(pos[0]), int(pos[1])


def parse(data: bytes) -> Parsed:
    out = Parsed()
    root, err = _tree(data)
    if root is None and err is not None:
        line, col = _line(err)
        err_off = _offset(data, line, col)
        code = str(err.args[0]).split(":")[0].strip()[:60] if err.args else "xml_error"
        # Rebuild from the longest prefix that closes cleanly.
        cuts = [m.end() for m in _CUTS.finditer(data, 0, err_off + 1)]
        for cut in reversed(cuts[-_TRIES:]):
            root, _retry = _tree(data[:cut] + b"</smses>")
            if root is not None:
                break
        else:
            root = None
        out.stopped_early = True
        n_kept = len(list(root)) if root is not None else 0
        if b"<" not in data[err_off + 1 :]:
            out.issues.append(Issue("unterminated_document", None, err_off, line, code))
        else:
            out.issues.append(Issue("unparsed_remainder", n_kept, err_off, line, code))
    if root is None:
        return out
    count = root.get("count")
    out.declared_count = int(count) if count is not None and _is_int(count) else None
    for ordinal, child in enumerate(root):
        if child.tag in ("sms", "mms"):
            out.rows.append(_row(ordinal, child))
        else:
            out.issues.append(Issue("unknown_element", ordinal, None, None, "unknown_element"))
    return out
