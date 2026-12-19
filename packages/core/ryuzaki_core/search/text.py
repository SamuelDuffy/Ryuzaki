"""Words as the search index sees them.

The index splits text with the FTS5 `unicode61` tokenizer (`remove_diacritics 0`), whose
character classes follow the SQLite build's own Unicode tables (letters, numbers, private use,
and code points its tables don't know). `tokenize` asks that same tokenizer, once per distinct
character, whether a character belongs to a word, so the verifier and the span builder split
exactly where the index does; it keeps code-point offsets and folds case with `str.lower`.
Spans are reported as UTF-16 offsets (`utf16_offsets`), the unit a browser string uses.
"""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from functools import lru_cache

_PROBE = sqlite3.connect(":memory:", check_same_thread=False)
_PROBE.execute("CREATE VIRTUAL TABLE p USING fts5(b, tokenize='unicode61 remove_diacritics 0')")
_PROBE.execute("CREATE VIRTUAL TABLE pv USING fts5vocab(p, 'row')")
_PROBE_LOCK = threading.Lock()


@dataclass(frozen=True)
class Token:
    text: str
    """The word, case-folded (lower case)."""
    start: int
    end: int
    """Code-point offsets in the searched text, half-open."""


@lru_cache(maxsize=65536)
def is_word_char(c: str) -> bool:
    """Whether unicode61 reads `c` as part of a word (asked of the tokenizer itself)."""
    if c.isascii():
        return c.isalnum()
    with _PROBE_LOCK:
        _PROBE.execute("DELETE FROM p")
        _PROBE.execute("INSERT INTO p (rowid, b) VALUES (1, ?)", (f"q{c}q",))
        terms = [r[0] for r in _PROBE.execute("SELECT term FROM pv")]
    return terms != ["q"]


def tokenize(text: str) -> list[Token]:
    out: list[Token] = []
    start = -1
    for i, c in enumerate(text):
        if is_word_char(c):
            if start < 0:
                start = i
        elif start >= 0:
            out.append(Token(text[start:i].lower(), start, i))
            start = -1
    if start >= 0:
        out.append(Token(text[start:].lower(), start, len(text)))
    return out


def utf16_offsets(text: str) -> list[int]:
    """`offsets[i]` = the UTF-16 offset of code point `i` (`len(text) + 1` entries)."""
    out = [0]
    n = 0
    for c in text:
        n += 2 if ord(c) > 0xFFFF else 1
        out.append(n)
    return out
