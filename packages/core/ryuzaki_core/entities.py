"""Deterministic mention extraction and review folding (roadmap optional 11, first slice).

Pure functions, no I/O and nothing logged: the caller holds the text and never passes a value
anywhere else.

Extractor `structured-mentions` (`EXTRACTOR_VERSION`):

- **email**: an ASCII address `local@domain.tld`. The local part starts and ends with a letter
  or digit and has no `..`; every domain label starts and ends with a letter or digit; the top
  level is 2-24 letters. Nothing that touches the match on the left (a letter, digit, `.`,
  `_`, `%`, `+`, `-`, `@`) or on the right (a letter, digit, `-`, `_`, `@`, or a combining mark
  that would join its last letter) is allowed, so `.ana@x.example`, `ana@@x.example` and
  `ana@localhost` give nothing. Internationalised addresses are not found (a known limit).
- **handle**: `@` at the start of a token, then letters, digits (any script), `_`, `.` and
  combining marks; trailing dots are dropped. The body has 2-30 code points, at least one
  letter or `_`, and is not followed by `@`. A combining mark stays inside the span, so a
  highlight never splits a character. An emoji ends a handle.
- `in_quote`: the span's line starts (after spaces) with `>`.

Spans are half-open code-point intervals of the parsed message text. `utf16_span` gives the
same bounds in UTF-16 code units for web display (one tested helper, as Phase 01 asks).
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .reuse.text import utf16_offset

EXTRACTOR = "structured-mentions"
EXTRACTOR_VERSION = "1"
HANDLE_MIN, HANDLE_MAX = 2, 30

_EMAIL = re.compile(
    r"(?<![A-Za-z0-9._%+\-@])"
    r"[A-Za-z0-9](?:[A-Za-z0-9._%+\-]*[A-Za-z0-9])?"
    r"@"
    r"[A-Za-z0-9](?:[A-Za-z0-9\-]*[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9\-]*[A-Za-z0-9])?)*"
    r"\.[A-Za-z]{2,24}"
    r"(?![A-Za-z0-9\-_@])",
    re.ASCII,
)


@dataclass(frozen=True)
class Found:
    """One extracted span: type, half-open code-point bounds, quoted line or not."""

    type: str
    start: int
    end: int
    in_quote: bool


def _is_mark(ch: str) -> bool:
    return unicodedata.category(ch).startswith("M")


def _handle_char(ch: str) -> bool:
    return ch.isalnum() or ch in "_." or _is_mark(ch)


def _quoted(text: str, at: int) -> bool:
    line_start = text.rfind("\n", 0, at) + 1
    return text[line_start:at].lstrip().startswith(">")


def _emails(text: str) -> list[Found]:
    out = []
    for m in _EMAIL.finditer(text):
        local = m.group().split("@", 1)[0]
        if ".." in local:
            continue
        if m.end() < len(text) and _is_mark(text[m.end()]):
            continue  # the next character would join the address's last letter
        out.append(Found("email", m.start(), m.end(), _quoted(text, m.start())))
    return out


def _handles(text: str, taken: Sequence[tuple[int, int]]) -> list[Found]:
    out = []
    i = text.find("@")
    while i != -1:
        prev = text[i - 1] if i > 0 else ""
        inside = any(a <= i < b for a, b in taken)
        if not inside and not (prev and (_handle_char(prev) or prev == "@")):
            j = i + 1
            while j < len(text) and _handle_char(text[j]):
                j += 1
            while j > i + 1 and text[j - 1] == ".":
                j -= 1
            body = text[i + 1 : j]
            letters = any(c.isalpha() or c == "_" for c in body)
            followed = j < len(text) and text[j] == "@"
            if HANDLE_MIN <= len(body) <= HANDLE_MAX and letters and not followed:
                out.append(Found("handle", i, j, _quoted(text, i)))
        i = text.find("@", i + 1)
    return out


def extract(text: str) -> list[Found]:
    """Every email address and handle in `text`, in order of position, never overlapping."""
    emails = _emails(text)
    handles = _handles(text, [(f.start, f.end) for f in emails])
    return sorted(emails + handles, key=lambda f: (f.start, f.end))


def utf16_span(text: str, start: int, end: int) -> tuple[int, int]:
    """The UTF-16 code-unit bounds of the code-point span `[start, end)` of `text`."""
    if not 0 <= start < end <= len(text):
        raise ValueError("span outside the text")
    return utf16_offset(text, start), utf16_offset(text, end)


class SpanRefused(ValueError):
    """A span the examiner gave that is not usable. `code` is fixed text."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def code_point_span(text: str, start_utf16: int, end_utf16: int) -> tuple[int, int]:
    """The code-point span of UTF-16 bounds. Refuses a span past the end or inside a surrogate
    pair (`span_out_of_range`), and one that splits a character from its combining marks or
    is only whitespace (`span_splits_character`, `span_empty`)."""
    index, units = {}, 0
    for i, ch in enumerate(text):
        index[units] = i
        units += 2 if ord(ch) > 0xFFFF else 1
    index[units] = len(text)
    if start_utf16 >= end_utf16 or start_utf16 not in index or end_utf16 not in index:
        raise SpanRefused("span_out_of_range")
    a, b = index[start_utf16], index[end_utf16]
    if _is_mark(text[a]) or (b < len(text) and _is_mark(text[b])):
        raise SpanRefused("span_splits_character")
    if not text[a:b].strip():
        raise SpanRefused("span_empty")
    return a, b


def normalized(type_: str, value: str) -> str:
    """The comparison key of a mention value: NFC, case-folded, whitespace collapsed. Two
    mentions with one key are the same STRING, never by that alone the same referent."""
    v = " ".join(unicodedata.normalize("NFC", value).casefold().split())
    return f"{type_}:{v}"


# -- review history -----------------------------------------------------------------------------


@dataclass(frozen=True)
class MentionState:
    status: str
    type: str
    span: Mapping[str, Any]
    entity_id: str | None


def undo_target(ops: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """The latest operation still in effect (not an undo, not undone), or None."""
    undone = {o["undoes"] for o in ops if o["action"] == "undo"}
    live = [o for o in ops if o["action"] not in ("undo", "add") and o["op_id"] not in undone]
    return live[-1] if live else None


def fold(initial: MentionState, ops: Iterable[Mapping[str, Any]]) -> MentionState:
    """The mention's state after the examiner's operations, in order. Undone operations and the
    undo operations themselves have no effect; the extractor's result (`initial`) is never
    changed, only read."""
    ops = list(ops)
    undone = {o["undoes"] for o in ops if o["action"] == "undo"}
    s = initial
    for o in ops:
        if o["op_id"] in undone:
            continue
        act = o["action"]
        if act in ("confirm", "add"):
            s = MentionState("confirmed", s.type, s.span, s.entity_id)
        elif act == "retype":
            s = MentionState("confirmed", o["type"], s.span, s.entity_id)
        elif act == "adjust":
            s = MentionState("confirmed", s.type, o["span"], s.entity_id)
        elif act == "dismiss":
            s = MentionState("dismissed", s.type, s.span, None)
        elif act == "link":
            s = MentionState("confirmed", s.type, s.span, o["entity_id"])
        elif act == "unlink":
            s = MentionState(s.status, s.type, s.span, None)
    return s


# -- span quality on an annotated set -------------------------------------------------------


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    """The Wilson score interval of k successes in n (None when n is 0)."""
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return round(max(0.0, c - h), 4), round(min(1.0, c + h), 4)


def _rate(k: int, n: int) -> dict[str, Any]:
    return {"k": k, "n": n, "rate": round(k / n, 4) if n else None, "wilson95": wilson(k, n)}


def evaluate(messages: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Exact-span precision and recall, type and quote-flag accuracy, and string collisions of
    the extractor on annotated messages (`text`, `mentions`: start, end, type, referent,
    quoted). Recall counts gold mentions of the extracted types only; examiner-only types
    (names) are counted separately. Counts come with their denominators."""
    extracted_types = ("email", "handle")
    n_pred = n_gold = tp = type_ok = quote_ok = 0
    per: dict[str, dict[str, int]] = {t: {"tp": 0, "pred": 0, "gold": 0} for t in extracted_types}
    examiner_only = 0
    by_string: dict[str, set[str]] = {}
    for msg in messages:
        text = msg["text"]
        gold = {(g["start"], g["end"]): g for g in msg["mentions"]}
        for g in msg["mentions"]:
            if g["type"] in extracted_types:
                n_gold += 1
                per[g["type"]]["gold"] += 1
            else:
                examiner_only += 1
            key = normalized(g["type"], text[g["start"] : g["end"]])
            by_string.setdefault(key, set()).add(g["referent"])
        for f in extract(text):
            n_pred += 1
            per[f.type]["pred"] += 1
            g = gold.get((f.start, f.end))
            if g is None or g["type"] not in extracted_types:
                continue
            tp += 1
            per[g["type"]]["tp"] += 1
            type_ok += f.type == g["type"]
            quote_ok += f.in_quote == g["quoted"]
    collisions = sorted(k for k, refs in by_string.items() if len(refs) > 1)
    return {
        "extractor": EXTRACTOR,
        "extractor_version": EXTRACTOR_VERSION,
        "n_messages": len(messages),
        "exact_span_precision": _rate(tp, n_pred),
        "exact_span_recall": _rate(tp, n_gold),
        "type_accuracy": _rate(type_ok, tp),
        "quote_flag_accuracy": _rate(quote_ok, tp),
        "per_type": {
            t: {
                "precision": _rate(v["tp"], v["pred"]),
                "recall": _rate(v["tp"], v["gold"]),
            }
            for t, v in per.items()
        },
        "examiner_only_gold_mentions": examiner_only,
        "same_string_groups_with_several_referents": len(collisions),
        "links_note": "Extraction makes no links: every link is an examiner assertion "
        "(tested in the API). Reviewed-link false merges need examiner review data, which "
        "this set does not hold.",
    }
