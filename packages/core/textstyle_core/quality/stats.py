"""Order-independent (bag-of-messages) corpus statistics used by the quality gate.

Every field is a function of the MULTISET of messages: shuffling message order
never changes the result (tested).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from textstyle_core.schemas import Message
from textstyle_core.windows import tokenize

from .language import detect_language


@dataclass(frozen=True)
class CorpusStats:
    n_messages: int
    total_tokens: int
    unique_words: int
    n_one_word: int
    """Messages with at most one word token (emoji/punctuation-only included)."""
    n_duplicates: int
    """Messages repeating an earlier one after case/whitespace folding (n - distinct)."""
    languages: dict[str, int]
    platforms: dict[str, int]
    n_conversations: int
    time_span_seconds: float | None


def _fold(text: str) -> str:
    return " ".join(text.casefold().split())


def corpus_stats(messages: Iterable[Message]) -> CorpusStats:
    msgs = list(messages)
    total = 0
    vocab: set[str] = set()
    one_word = 0
    languages: Counter[str] = Counter()
    platforms: Counter[str] = Counter()
    folded: Counter[str] = Counter()
    conversations: set[str] = set()
    times: list[datetime] = []
    for m in msgs:
        toks = tokenize(m.text)
        words = [t.casefold() for t in toks if t[0].isalnum() or t[0] == "_"]
        total += len(toks)
        vocab.update(words)
        one_word += len(words) <= 1
        languages[detect_language(m.text)] += 1
        platforms[m.platform] += 1
        folded[_fold(m.text)] += 1
        if m.conversation_id is not None:
            conversations.add(m.conversation_id)
        if m.timestamp_utc is not None:
            times.append(m.timestamp_utc)
    span = (max(times) - min(times)).total_seconds() if len(times) >= 2 else None
    return CorpusStats(
        n_messages=len(msgs),
        total_tokens=total,
        unique_words=len(vocab),
        n_one_word=one_word,
        n_duplicates=len(msgs) - len(folded),
        languages=dict(sorted(languages.items())),
        platforms=dict(sorted(platforms.items())),
        n_conversations=len(conversations),
        time_span_seconds=span,
    )
