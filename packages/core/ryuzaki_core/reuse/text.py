"""Versioned text views for reuse matching (roadmap Phase 03, handoff 1).

Two views of one declared display text (the parsed, style-preserving message text):

- **Exact**: the display text itself. Whole-message equality is decided on it.
- **Normalized** (`NORMALIZATION_VERSION`): each whitespace-delimited token is NFC-normalized,
  Unicode case-folded and NFC-normalized again; whitespace runs collapse to one space
  between tokens (the token boundaries). Punctuation, digits, URLs, diacritics and emoji are
  kept as written: nothing is stripped, transliterated or decomposed away.

Tokens (`TOKENIZER_VERSION`) are maximal runs of non-whitespace code points (Python `\\S+`,
Unicode whitespace). Every token records its half-open code-point interval in the display
text, so a verified token span `[i, j)` maps to the display interval
`[starts[i], ends[j - 1])` and reproduces the exact displayed substring. Case folding can
change a token's length (`ß` -> `ss`), so positions inside a normalized token are never
projected back: spans are token-aligned by contract.

Python strings index code points. Web clients index UTF-16 code units; `utf16_offset`
converts (a code point above U+FFFF is two units, a surrogate pair).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

NORMALIZATION_VERSION = "nfc-casefold-nfc-wscollapse-v1"
TOKENIZER_VERSION = "unicode-nonspace-runs-v1"
MAX_TOKENS_PER_MESSAGE = (1 << 20) - 1
"""Tokens beyond this ordinal are not indexed (positions are packed into 20 bits)."""

_TOKEN = re.compile(r"\S+")


def normalize_token(token: str) -> str:
    """NFC, Unicode case fold, NFC (case folding can leave a string that is not NFC)."""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", token).casefold())


@dataclass(frozen=True)
class TextView:
    """One display text with its tokens, their display intervals and the normalized tokens."""

    display: str
    starts: tuple[int, ...]
    ends: tuple[int, ...]
    tokens: tuple[str, ...]
    """Normalized tokens, one per display token."""

    @property
    def normalized(self) -> str:
        """The normalized view: normalized tokens joined by one space."""
        return " ".join(self.tokens)

    def display_interval(self, token_start: int, token_end: int) -> tuple[int, int]:
        """The half-open code-point interval of tokens `[token_start, token_end)`."""
        if not 0 <= token_start < token_end <= len(self.tokens):
            raise ValueError("token span outside the view")
        return self.starts[token_start], self.ends[token_end - 1]

    def display_substring(self, token_start: int, token_end: int) -> str:
        s, e = self.display_interval(token_start, token_end)
        return self.display[s:e]

    def normalized_interval(self, token_start: int, token_end: int) -> tuple[int, int]:
        """The half-open interval of tokens `[token_start, token_end)` in `normalized`."""
        if not 0 <= token_start < token_end <= len(self.tokens):
            raise ValueError("token span outside the view")
        start = sum(len(t) + 1 for t in self.tokens[:token_start])
        end = start + len(" ".join(self.tokens[token_start:token_end]))
        return start, end


def text_view(display: str) -> TextView:
    starts: list[int] = []
    ends: list[int] = []
    tokens: list[str] = []
    for m in _TOKEN.finditer(display):
        starts.append(m.start())
        ends.append(m.end())
        tokens.append(normalize_token(m.group()))
    return TextView(display, tuple(starts), tuple(ends), tuple(tokens))


def utf16_offset(text: str, code_point_offset: int) -> int:
    """The UTF-16 code-unit offset of a code-point offset (astral code points count twice)."""
    if not 0 <= code_point_offset <= len(text):
        raise ValueError("offset outside the text")
    return code_point_offset + sum(1 for ch in text[:code_point_offset] if ord(ch) > 0xFFFF)
