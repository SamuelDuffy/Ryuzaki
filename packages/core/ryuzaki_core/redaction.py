"""Text and record redaction and the value matcher of the leakage checks (review platform RP10).

Pure functions; nothing here logs, stores or raises with content. Callers hold the redacted
values in memory only, for the length of one check.

- `redact_spans(text, spans)`: spans are half-open UTF-16 ranges of the audited message view
  (the browser's selection offsets). Each merged span is replaced by `PLACEHOLDER`, a fixed
  token, so the derivative tells nothing about the removed text's length.
- `redact_cells(header, cells, fields)`: every cell whose column is named is replaced.
- `count_values(haystack, values)`: how many of the values occur in a haystack, compared
  case-folded with whitespace runs collapsed, after the placeholders are blanked (so a value
  never "occurs" inside the placeholder itself).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

REDACTION_REVISION = "1"
"""Bump when the same original and instructions would give another derivative."""
PLACEHOLDER = "[REDACTED]"
_SPACE = re.compile(r"\s+")


class SpanError(ValueError):
    """A span outside the text or splitting a character. `code` is fixed text."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def utf16_to_index(text: str) -> dict[int, int]:
    """UTF-16 offset -> code point index, for every character boundary (and the end)."""
    out, units = {}, 0
    for i, ch in enumerate(text):
        out[units] = i
        units += 2 if ord(ch) > 0xFFFF else 1
    out[units] = len(text)
    return out


def merge_spans(spans: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    """Sorted, with overlapping or touching spans merged."""
    out: list[tuple[int, int]] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def redact_spans(text: str, spans: Sequence[tuple[int, int]]) -> tuple[str, list[str]]:
    """(redacted text, the removed values). Raises `SpanError("span_out_of_range")` for a span
    past the end or not on character boundaries."""
    index = utf16_to_index(text)
    cps = []
    for a, b in spans:
        if a not in index or b not in index or a >= b:
            raise SpanError("span_out_of_range")
        cps.append((index[a], index[b]))
    out, values, pos = [], [], 0
    for a, b in merge_spans(cps):
        out.append(text[pos:a])
        out.append(PLACEHOLDER)
        values.append(text[a:b])
        pos = b
    out.append(text[pos:])
    return "".join(out), values


def redact_cells(
    header: Sequence[str], cells: Sequence[str], fields: Iterable[str]
) -> tuple[list[str], list[str]]:
    """(cells with every named column replaced, the removed values)."""
    named = set(fields)
    out, values = [], []
    for j, value in enumerate(cells):
        column = header[j] if j < len(header) else ""
        if column in named:
            out.append(PLACEHOLDER)
            values.append(value)
        else:
            out.append(value)
    return out, values


def normalize(s: str) -> str:
    return _SPACE.sub(" ", s.casefold()).strip()


def checked_values(values: Iterable[str]) -> list[str]:
    """The distinct normalized values worth looking for (blank ones are dropped)."""
    return sorted({v for v in (normalize(x) for x in values) if v})


def count_values(haystack: str, values: Sequence[str]) -> int:
    """How many of the (normalized) values occur in `haystack`."""
    hay = normalize(haystack.replace(PLACEHOLDER, " "))
    return sum(1 for v in values if v in hay)


def count_in_bytes(data: bytes, values: Sequence[str]) -> int:
    """How many of the values occur in raw bytes as UTF-8 (ASCII case-insensitive)."""
    hay = data.lower()
    return sum(1 for v in values if v.encode("utf-8").lower() in hay)
