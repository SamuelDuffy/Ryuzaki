"""Where every line of a WhatsApp text export went (import check, M1).

`scan_whatsapp(data)` classifies each source line of an export the way `import_whatsapp` reads
it, and keeps the line's position in the stored bytes:

- ``message_start``: a header with a sender; it starts message `row_index`;
- ``continuation``: any other line after a message header (blank or not), joined to that
  message's text by the importer;
- ``system_notice``: a header with no ``Name:`` part (encryption notice, joins, leaves): skipped;
- ``unrecognised``: a non-blank line before the first header: skipped;
- ``blank``: a blank line before the first header.

It also lists what the importer does silently: a message header whose date or time does not
exist (``unreadable_timestamp``; the message is kept with no time) and a continuation line
that begins like a header but is not one (``damaged_header``; its text is joined to the
previous message). These are observations for the examiner, not corrections: nothing here
changes what the importer reads.

Lines are split exactly as the style view splits them (CRLF, lone CR and LF each end a line;
NFC never adds or removes one), so line N here is line N of the importer's view. Byte offsets
are of the stored bytes: exact for UTF-8 (with or without BOM); a UTF-16 export keeps line
numbers but has no byte offsets. The empty remainder after a final line break is not a line.

The scan uses the importer's own header and sender patterns and day-order rule;
`agrees_with_importer` checks that rebuilding every message from its lines gives exactly the
importer's messages.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

from .importers import _WA_SPEAKER, _wa_header, _wa_time
from .parsers import ParseConfig, ParseResult, decode_input

LineKind = Literal["message_start", "continuation", "system_notice", "unrecognised", "blank"]
ObservationKind = Literal["unreadable_timestamp", "damaged_header"]

SCAN_REVISION = "whatsapp-lines-v1"

# A line that opens like a WhatsApp header (a d/m/y date, optionally after "[" or U+200E) but
# does not match one: the importer treats it as message text.
_HEADER_LIKE = re.compile(r"^‎?\[?\d{1,2}/\d{1,2}/\d{2,4}")
_BREAK = re.compile(rb"\r\n|\r|\n")


@dataclass(frozen=True)
class SourceLine:
    number: int
    """1-based line number."""
    kind: LineKind
    byte_start: int | None
    """Offset of the line's first byte in the stored file (None for UTF-16)."""
    byte_end: int | None
    """Offset just past the line's last byte, line break excluded."""
    row_index: int | None = None
    """The message the line belongs to (message_start and continuation)."""


@dataclass(frozen=True)
class Observation:
    kind: ObservationKind
    line: int
    row_index: int


@dataclass(frozen=True)
class WhatsAppLineMap:
    lines: tuple[SourceLine, ...]
    observations: tuple[Observation, ...]
    day_first: bool
    """The importer's day-order rule: day-first when any header's first field is over 12."""
    byte_offsets: bool
    """False when the file is UTF-16 (line numbers only)."""

    def message_lines(self, row_index: int) -> tuple[SourceLine, ...]:
        return tuple(x for x in self.lines if x.row_index == row_index)

    @property
    def n_messages(self) -> int:
        return sum(1 for x in self.lines if x.kind == "message_start")


def _view_lines(text: str) -> list[str]:
    view = text.split("\n")
    if view[-1] == "":  # the remainder after a final line break (or an empty file)
        view.pop()
    return view


def _utf8_spans(data: bytes) -> list[tuple[int, int]]:
    start = 3 if data.startswith(b"\xef\xbb\xbf") else 0
    spans: list[tuple[int, int]] = []
    pos = start
    for m in _BREAK.finditer(data, start):
        spans.append((pos, m.start()))
        pos = m.end()
    if pos < len(data):
        spans.append((pos, len(data)))
    return spans


def scan_whatsapp(data: bytes, config: ParseConfig | None = None) -> WhatsAppLineMap:
    """Classify every line of a WhatsApp export (module docstring). Raises ParseError for bytes
    the importer refuses (size, encoding, NUL), with the same messages."""
    text = decode_input(data, config)  # the importer's view: validates exactly as it does
    view = _view_lines(text)
    utf16 = data.startswith((b"\xff\xfe", b"\xfe\xff"))
    spans: list[tuple[int, int]] | list[tuple[None, None]]
    spans = [(None, None)] * len(view) if utf16 else _utf8_spans(data)
    if len(spans) != len(view):  # cannot happen for valid UTF-8; never guess an offset
        spans = [(None, None)] * len(view)
    headers = [m for line in view if (m := _wa_header(line))]
    day_first = any(int(m.group(1)) > 12 for m in headers)

    out: list[SourceLine] = []
    obs: list[Observation] = []
    row: int | None = None
    n_rows = 0
    for number, (line, (b0, b1)) in enumerate(zip(view, spans, strict=True), start=1):
        m = _wa_header(line)
        if m is None:
            if row is not None:
                out.append(SourceLine(number, "continuation", b0, b1, row))
                if _HEADER_LIKE.match(line):
                    obs.append(Observation("damaged_header", number, row))
            else:
                kind: LineKind = "unrecognised" if line.strip() else "blank"
                out.append(SourceLine(number, kind, b0, b1))
            continue
        if _WA_SPEAKER.match(m.group(8)) is None:
            row = None
            out.append(SourceLine(number, "system_notice", b0, b1))
            continue
        row = n_rows
        n_rows += 1
        out.append(SourceLine(number, "message_start", b0, b1, row))
        if _wa_time(m, day_first) is None:
            obs.append(Observation("unreadable_timestamp", number, row))
    return WhatsAppLineMap(tuple(out), tuple(obs), day_first, not utf16)


def _message_text(view: list[str], lines: tuple[SourceLine, ...]) -> str:
    parts: list[str] = []
    for x in lines:
        line = view[x.number - 1]
        if x.kind == "message_start":
            m = _wa_header(line)
            sm = _WA_SPEAKER.match(m.group(8)) if m else None
            parts.append(sm.group(2) if sm else "")
        else:
            parts.append(line)
    return "\n".join(parts)


def agrees_with_importer(
    data: bytes, line_map: WhatsAppLineMap, parsed: ParseResult, config: ParseConfig | None = None
) -> bool:
    """True when rebuilding every message from its lines gives exactly the importer's messages
    (count, order, sender, time and text) and the skipped lines equal its unparsed count.

    The importer also joins the empty remainder after a final line break to the last message
    (its text then ends with a line break); that remainder is not a source line here."""
    text = decode_input(data, config)
    view = _view_lines(text)
    by_row: dict[int, list[SourceLine]] = {}
    for x in line_map.lines:
        if x.row_index is not None:
            by_row.setdefault(x.row_index, []).append(x)
    if len(by_row) != len(parsed.messages):
        return False
    skipped = sum(1 for x in line_map.lines if x.kind in ("system_notice", "unrecognised"))
    if skipped != parsed.n_unparsed_lines:
        return False
    last = line_map.lines[-1] if line_map.lines else None
    tail_joined = text.endswith("\n") and last is not None and last.row_index is not None
    for raw in parsed.messages:
        rows = by_row.get(raw.index)
        if rows is None:
            return False
        rebuilt = _message_text(view, tuple(rows))
        if tail_joined and last is not None and raw.index == last.row_index:
            rebuilt += "\n"
        m = _wa_header(view[rows[0].number - 1])
        sm = _WA_SPEAKER.match(m.group(8)) if m else None
        if m is None or sm is None or rebuilt != raw.text or sm.group(1).strip() != raw.speaker:
            return False
        if _wa_time(m, line_map.day_first) != raw.timestamp_utc:
            return False
    return True


def nfc_differs(raw: str) -> bool:
    """True when the stored text is not already in NFC (the parsed view then differs)."""
    return unicodedata.normalize("NFC", raw) != raw
