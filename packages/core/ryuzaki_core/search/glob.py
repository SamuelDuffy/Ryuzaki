"""Bounded word globs: `*` (any run of word characters, possibly empty) and `?` (one word
character), at most `MAX_WILDCARDS`, with at least `MIN_LITERAL_RUN` contiguous literal
characters so the trigram index can narrow the candidates. Matching simulates the pattern as a
set of positions (an NFA), so it never backtracks: time is O(len(word) * len(pattern)).
Regular expressions are not accepted."""

from __future__ import annotations

from dataclasses import dataclass

from .text import is_word_char

MAX_WILDCARDS = 4
MIN_LITERAL_RUN = 3
MAX_GLOB_CHARS = 64


class GlobRefused(ValueError):
    """`reason` is a fixed code; `offset` is the character inside the pattern."""

    def __init__(self, reason: str, offset: int) -> None:
        super().__init__(reason)
        self.reason = reason
        self.offset = offset


@dataclass(frozen=True)
class GlobPattern:
    pattern: str
    """Case-folded pattern text (`*`, `?` and word characters only)."""
    runs: tuple[str, ...]
    """Literal runs of at least `MIN_LITERAL_RUN` characters (the trigram candidates)."""

    def matches(self, word: str) -> bool:
        p = self.pattern
        n = len(p)

        def close(states: set[int]) -> set[int]:
            out = set(states)
            stack = list(states)
            while stack:
                i = stack.pop()
                if i < n and p[i] == "*" and i + 1 not in out:
                    out.add(i + 1)
                    stack.append(i + 1)
            return out

        states = close({0})
        for c in word:
            nxt: set[int] = set()
            for i in states:
                if i >= n:
                    continue
                if p[i] == "*":
                    nxt.add(i)
                elif p[i] == "?" or p[i] == c:
                    nxt.add(i + 1)
            if not nxt:
                return False
            states = close(nxt)
        return n in states


def compile_glob(raw: str) -> GlobPattern:
    """The pattern, or GlobRefused with a fixed reason and the offending offset."""
    if not raw:
        raise GlobRefused("glob_empty", 0)
    if len(raw) > MAX_GLOB_CHARS:
        raise GlobRefused("glob_too_long", MAX_GLOB_CHARS)
    wild = 0
    for i, c in enumerate(raw):
        if c in "*?":
            wild += 1
            if wild > MAX_WILDCARDS:
                raise GlobRefused("glob_too_many_wildcards", i)
        elif not is_word_char(c):
            raise GlobRefused("glob_invalid_character", i)
    pattern = raw.lower()
    runs: list[str] = []
    cur = ""
    for c in pattern + "*":
        if c in "*?":
            if len(cur) >= MIN_LITERAL_RUN:
                runs.append(cur)
            cur = ""
        else:
            cur += c
    if not runs:
        raise GlobRefused("glob_too_short", 0)
    return GlobPattern(pattern, tuple(runs))
