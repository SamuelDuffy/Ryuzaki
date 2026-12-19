"""Parser A: a streaming reader (expat events, no tree).

Bytes go in chunks to expat; each `<sms>` or `<mms>` is turned into a row at its end tag, so
memory does not grow with the export and every row keeps the byte offset and line of its start
tag. A syntax error stops expat for good, so recovery is by restart: the unreadable record is
reported, the next record start tag is found in the bytes, and a fresh parser reads from there
inside a synthetic root. Rows after a damaged record are therefore still read.
"""

from __future__ import annotations

import re
from calendar import timegm
from typing import Any
from xml.parsers import expat

from .model import Issue, Parsed, Read, Row

_CHUNK = 64 * 1024
_ROOT = b"<smses>"
_START = re.compile(rb"<(?:sms|mms)[\s/>]")
_INT = re.compile(r"-?[0-9]{1,18}")
_ISO = re.compile(
    r"([0-9]{4})-([0-9]{2})-([0-9]{2})[T ]([0-9]{2}):([0-9]{2}):([0-9]{2})"
    r"(?:\.([0-9]{1,6}))?(Z|[+-][0-9]{2}:?[0-9]{2})?"
)
_MS_MAX = 4_102_444_800_000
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


def _time(raw: str | None) -> Read:
    if raw is None:
        return Read("absent")
    if _INT.fullmatch(raw):
        ms = int(raw)
        return Read("ok", ms, raw) if 0 <= ms <= _MS_MAX else Read("unreadable", None, raw)
    m = _ISO.fullmatch(raw)
    if m is None:
        return Read("unreadable", None, raw)
    y, mo, d, h, mi, s = (int(m.group(i)) for i in range(1, 7))
    if not (1 <= mo <= 12 and 1 <= d <= 31 and h < 24 and mi < 60 and s < 61):
        return Read("unreadable", None, raw)
    zone = m.group(8)
    if zone is None:
        return Read("unplaced", None, raw)
    frac = int((m.group(7) or "0").ljust(6, "0")[:3])
    ms = timegm((y, mo, d, h, mi, s)) * 1000 + frac
    if zone != "Z":
        digits = zone[1:].replace(":", "")
        shift = (int(digits[:2]) * 60 + int(digits[2:])) * 60_000
        ms -= shift if zone[0] == "+" else -shift
    return (
        Read("ok", ms, raw, "iso_offset_to_epoch_ms")
        if 0 <= ms <= _MS_MAX
        else Read("unreadable", None, raw)
    )


def _number(raw: str | None) -> Read:
    if raw is None:
        return Read("absent")
    return Read("ok", int(raw), raw) if _INT.fullmatch(raw) else Read("unreadable", None, raw)


def _text(raw: str | None) -> Read:
    return Read("absent") if raw is None else Read("ok", raw, raw)


class _Open:
    def __init__(
        self, ordinal: int, tag: str, offset: int, line: int | None, attrs: dict[str, str]
    ):
        self.ordinal, self.tag, self.offset, self.line, self.attrs = (
            ordinal,
            tag,
            offset,
            line,
            attrs,
        )
        self.texts: list[str] = []
        self.n_unread = 0


class _Pass:
    """One expat parser over `data[start:]` (the whole file when `first`)."""

    def __init__(self, data: bytes, start: int, ordinal: int, first: bool) -> None:
        self.data, self.start, self.first = data, start, first
        self.base = 0 if first else start - len(_ROOT)
        self.ordinal = ordinal
        self.rows: list[Row] = []
        self.issues: list[Issue] = []
        self.declared: int | None = None
        self.stack: list[str] = []
        self.cur: _Open | None = None
        self.last_start = -1
        self.error: tuple[int, str, bool] | None = None
        self.p = expat.ParserCreate()
        self.p.StartElementHandler = self._start
        self.p.EndElementHandler = self._end

    def _start(self, name: str, attrs: dict[str, str]) -> None:
        depth = len(self.stack)
        self.stack.append(name)
        if depth == 0:
            if self.first and "count" in attrs and _INT.fullmatch(attrs["count"]):
                self.declared = int(attrs["count"])
        elif depth == 1:
            offset = self.p.CurrentByteIndex + self.base
            line = self.p.CurrentLineNumber if self.first else None
            if name in ("sms", "mms"):
                self.cur = _Open(self.ordinal, name, offset, line, attrs)
                self.last_start = offset
            else:
                self.issues.append(
                    Issue("unknown_element", self.ordinal, offset, line, "unknown_element")
                )
            self.ordinal += 1
        elif self.cur is not None and depth == 3 and name == "part" and self.stack[2] == "parts":
            if attrs.get("ct") == "text/plain" and "text" in attrs:
                self.cur.texts.append(attrs["text"])
            else:
                self.cur.n_unread += 1

    def _end(self, _name: str) -> None:
        self.stack.pop()
        if len(self.stack) == 1 and self.cur is not None:
            self.rows.append(self._row(self.cur))
            self.cur = None

    @staticmethod
    def _row(o: _Open) -> Row:
        a = o.attrs
        nid = _text(a.get("_id", a.get("m_id")))
        body = (
            _text(a.get("body"))
            if o.tag == "sms"
            else (Read("ok", "".join(o.texts), "".join(o.texts)) if o.texts else Read("absent"))
        )
        fields = {
            "native_id": nid,
            "address": _text(a.get("address")),
            "time": _time(a.get("date")),
            "direction": _number(a.get("type" if o.tag == "sms" else "msg_box")),
            "body": body,
            "read": _number(a.get("read")),
        }
        unknown = tuple(sorted(k for k in a if k not in _KNOWN))
        return Row(o.ordinal, o.tag, o.offset, o.line, fields, unknown, o.n_unread)

    def run(self) -> None:
        feed: list[Any] = [] if self.first else [_ROOT]
        body = self.data[self.start :]
        feed += [body[i : i + _CHUNK] for i in range(0, len(body), _CHUNK)]
        final = False
        try:
            for chunk in feed:
                self.p.Parse(chunk, False)
            final = True
            self.p.Parse(b"", True)
        except expat.ExpatError as e:
            self.error = (self.p.ErrorByteIndex + self.base, expat.ErrorString(e.code), final)


def parse(data: bytes) -> Parsed:
    out = Parsed()
    start, ordinal, first = 0, 0, True
    while True:
        st = _Pass(data, start, ordinal, first)
        st.run()
        out.rows += st.rows
        out.issues += st.issues
        ordinal = st.ordinal
        if first:
            out.declared_count = st.declared
        if st.error is None:
            return out
        err_off, code, at_eof = st.error
        err_off = max(err_off, 0)
        if st.cur is not None:
            out.issues.append(
                Issue("unreadable_row", st.cur.ordinal, st.cur.offset, st.cur.line, code)
            )
            bad = st.cur.offset
        else:
            bad = -1
            for m in _START.finditer(data, max(st.last_start + 1, start)):
                if m.start() > err_off:
                    break
                bad = m.start()
            if bad >= 0:
                out.issues.append(Issue("unreadable_row", ordinal, bad, None, code))
                ordinal += 1
        if at_eof:
            out.issues.append(Issue("unterminated_document", None, err_off, None, code))
            out.stopped_early = True
            return out
        nxt = _START.search(data, max(err_off, bad + 1))
        if nxt is None:
            out.issues.append(Issue("unparsed_remainder", None, err_off, None, code))
            out.stopped_early = True
            return out
        start, first = nxt.start(), False
