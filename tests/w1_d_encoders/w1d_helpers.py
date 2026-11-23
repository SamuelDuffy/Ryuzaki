"""Shared synthetic-data helpers for W1-D tests (synthetic fixtures only)."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest
from textstyle_core.schemas import AuthorSlot, Corpus, Message, Split, Window

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "messages.jsonl"


def load_messages() -> list[Message]:
    lines = FIXTURE.read_text(encoding="utf-8").splitlines()
    return [Message.model_validate(json.loads(line)) for line in lines if line.strip()]


def with_split(msgs: Sequence[Message], split: Split) -> list[Message]:
    return [m.model_copy(update={"split": split}) for m in msgs]


def make_corpus(msgs: Sequence[Message], corpus_id: str, slot: AuthorSlot = "A") -> Corpus:
    return Corpus(
        corpus_id=corpus_id, author_slot=slot, messages=tuple(msgs), source_dataset="synthetic"
    )


def fixed_windows(corpus: Corpus, size: int = 5) -> list[Window]:
    """Simple stand-in for W1-B windowing: consecutive chunks of `size` messages."""
    msgs = corpus.messages
    return [
        Window(
            window_id=f"{corpus.corpus_id}_w{i // size}",
            corpus_id=corpus.corpus_id,
            message_ids=tuple(m.message_id for m in msgs[i : i + size]),
            n_tokens=sum(len(m.text.split()) for m in msgs[i : i + size]),
        )
        for i in range(0, len(msgs), size)
    ]


@pytest.fixture(scope="session")
def messages() -> list[Message]:
    return load_messages()


@pytest.fixture(scope="session")
def by_author(messages: list[Message]) -> dict[str, list[Message]]:
    out: dict[str, list[Message]] = {}
    for m in messages:
        out.setdefault(m.author_id, []).append(m)
    return out


@pytest.fixture
def windower() -> Callable[[Corpus], list[Window]]:
    return fixed_windows
