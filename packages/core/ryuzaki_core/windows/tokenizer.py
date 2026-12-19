"""The token definition used for window sizes and quality thresholds.

Tokenizer ``regex-v1`` (dependency-free, deterministic, model-independent):

- a token is either a run of word characters (Unicode ``\\w``: letters, digits,
  underscore) optionally joined by internal apostrophes (``don't``, ``l\u2019eau`` with U+2019), or
- a single character that is neither a word character nor whitespace
  (punctuation, symbols, each emoji code point).
- Zero-width joiners (U+200D) and variation selectors (U+FE0F) are not tokens, so
  a ZWJ emoji sequence counts one token per component code point (skin-tone
  modifiers are separate tokens).

This is NOT the subword tokenizer of any encoder; encoder adapters must apply
their own truncation. "K tokens" in this package always means regex-v1 tokens.
"""

from __future__ import annotations

import re

TOKENIZER_NAME = "regex-v1"

_TOKEN_RE = re.compile(r"\w+(?:['\u2019]\w+)*|[^\w\s‍️]")


def tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text)


def count_tokens(text: str) -> int:
    return sum(1 for _ in _TOKEN_RE.finditer(text))


def truncate_to_tokens(text: str, max_tokens: int) -> str:
    """Prefix of `text` ending after its `max_tokens`-th token (whole text if shorter)."""
    if max_tokens <= 0:
        return ""
    for i, match in enumerate(_TOKEN_RE.finditer(text), start=1):
        if i == max_tokens:
            return text[: match.end()]
    return text
