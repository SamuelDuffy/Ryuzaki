"""Text primitives shared by the stylometric features: tokens, emoji, emoticons.

Everything here is deterministic, regex-based and dependency-free. Nothing is logged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cached_property

# Word token: a run of Unicode letters/digits, with internal apostrophes kept
# ("don't" is one token). Underscores are not word characters here.
_TOKEN_RE = re.compile(r"[^\W_]+(?:['\u2019][^\W_]+)*")

# Emoji: a pair of regional indicators (a flag), or a pictographic base optionally
# followed by variation selector / skin-tone modifiers, joined by ZWJ into one cluster.
_EMOJI_BASE = "[\U0001f300-\U0001faff\u2600-\u27bf\u2b00-\u2bff\u2300-\u23ff]"
_EMOJI_MOD = "[\ufe0f\U0001f3fb-\U0001f3ff]"
_EMOJI_RE = re.compile(
    "(?:[\U0001f1e6-\U0001f1ff]{2}"
    f"|{_EMOJI_BASE}{_EMOJI_MOD}*(?:\u200d{_EMOJI_BASE}{_EMOJI_MOD}*)*)"
)

# ASCII emoticons, only when standing alone (start/whitespace before, end/space/
# punctuation after) so that "http://", "3:30" and "(see 8)" do not match.
_EMOTICON_RE = re.compile(
    r"(?:(?<=\s)|^)"
    r"(?:[:;=][\-o\*']?[\)\]\(\[dDpP/\\|@3]+|<3+|\^_*\^|[xX]D+)"
    r"(?=$|\s|[.,!?])"
)

_FACE_RANGES = (
    (0x1F600, 0x1F64B),
    (0x1F910, 0x1F917),
    (0x1F920, 0x1F92F),
    (0x1F970, 0x1F97A),
    (0x1F9D0, 0x1F9D0),
)
_HEART_CODEPOINTS = frozenset(
    [0x2764, 0x2763, 0x1F9E1, 0x1F90D, 0x1F90E, 0x1FA75, 0x1FA76, 0x1FA77, *range(0x1F493, 0x1F4A0)]
)
_GESTURE_RANGES = (
    (0x1F44A, 0x1F450),
    (0x1F64C, 0x1F64F),
    (0x1F918, 0x1F91F),
    (0x1F590, 0x1F590),
    (0x270A, 0x270C),
    (0x261D, 0x261D),
)


def _in_ranges(cp: int, ranges: tuple[tuple[int, int], ...]) -> bool:
    return any(lo <= cp <= hi for lo, hi in ranges)


def emoji_category(cluster: str) -> str:
    """Category of one emoji cluster, from its first code point: face/heart/gesture/other."""
    cp = ord(cluster[0])
    if cp in _HEART_CODEPOINTS:
        return "heart"
    if _in_ranges(cp, _FACE_RANGES):
        return "face"
    if _in_ranges(cp, _GESTURE_RANGES):
        return "gesture"
    return "other"


@dataclass(frozen=True)
class TextView:
    """Lazily computed views of one message's text. Never stringify or log this object."""

    text: str

    def __repr__(self) -> str:  # never expose raw text
        return f"TextView(len={len(self.text)})"

    @cached_property
    def emoji(self) -> tuple[str, ...]:
        return tuple(m.group(0) for m in _EMOJI_RE.finditer(self.text))

    @cached_property
    def emoticons(self) -> tuple[str, ...]:
        return tuple(m.group(0) for m in _EMOTICON_RE.finditer(self.text))

    @cached_property
    def plain(self) -> str:
        """Text with emoji and emoticons replaced by a space (for punctuation features)."""
        stripped = _EMOJI_RE.sub(" ", self.text)
        return _EMOTICON_RE.sub(" ", stripped)

    @cached_property
    def tokens(self) -> tuple[str, ...]:
        """Word tokens as written (apostrophes normalised to ASCII)."""
        return tuple(m.group(0).replace("\u2019", "'") for m in _TOKEN_RE.finditer(self.plain))

    @cached_property
    def lower_tokens(self) -> tuple[str, ...]:
        return tuple(t.lower() for t in self.tokens)

    @cached_property
    def n_upper(self) -> int:
        return sum(1 for c in self.plain if c.isupper())

    @cached_property
    def n_lower(self) -> int:
        return sum(1 for c in self.plain if c.islower())

    @property
    def n_cased(self) -> int:
        return self.n_upper + self.n_lower
