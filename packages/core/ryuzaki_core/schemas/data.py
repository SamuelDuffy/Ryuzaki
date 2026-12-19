"""Canonical data records: messages, corpora, windows and pairs."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Split = Literal["train", "val", "test"]
AuthorSlot = Literal["A", "B"]
PairDifficulty = Literal[
    "random",
    "same_topic",
    "same_community",
    "model_mined",
    "length_matched",
    "same_conversation",
    "positive_same_topic",
    "positive_cross_topic",
    "positive_random",
]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Message(_Frozen):
    """One message by one author. `text` is raw content: never log or persist it publicly."""

    message_id: str = Field(min_length=1)
    author_id: str = Field(min_length=1)
    conversation_id: str | None = None
    reply_to_id: str | None = None
    """ID of the message this one replies to (thread structure), when the source provides it."""
    platform: str = Field(min_length=1)
    timestamp_utc: datetime | None = None
    text: str = Field(repr=False)
    topic: str | None = None
    split: Split | None = None


class Corpus(_Frozen):
    """Messages attributed to one side (A or B) of a comparison."""

    corpus_id: str = Field(min_length=1)
    author_slot: AuthorSlot
    messages: tuple[Message, ...]
    source_dataset: str = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_message_ids(self) -> Corpus:
        ids = [m.message_id for m in self.messages]
        if len(ids) != len(set(ids)):
            raise ValueError("corpus contains duplicate message_id values")
        return self


class Window(_Frozen):
    """A contiguous group of whole messages from one corpus."""

    window_id: str = Field(min_length=1)
    corpus_id: str = Field(min_length=1)
    message_ids: tuple[str, ...] = Field(min_length=1)
    n_tokens: int = Field(ge=0)


class Pair(_Frozen):
    """Two corpora to compare. `label` 1 = same author, 0 = different, None = unknown."""

    pair_id: str = Field(min_length=1)
    corpus_a: Corpus
    corpus_b: Corpus
    label: Literal[0, 1] | None
    difficulty: PairDifficulty
    split: Split | None

    @model_validator(mode="after")
    def _check_pair(self) -> Pair:
        if self.corpus_a.author_slot != "A" or self.corpus_b.author_slot != "B":
            raise ValueError("corpus_a must use slot 'A' and corpus_b slot 'B'")
        ids_a = {m.message_id for m in self.corpus_a.messages}
        ids_b = {m.message_id for m in self.corpus_b.messages}
        if ids_a & ids_b:
            raise ValueError("corpora in a pair must not share message IDs")
        if self.split is not None:
            for m in (*self.corpus_a.messages, *self.corpus_b.messages):
                if m.split is not None and m.split != self.split:
                    raise ValueError("pair contains a message from a different split")
        if self.label is not None:
            positive = self.difficulty.startswith("positive_")
            if positive != (self.label == 1):
                raise ValueError("difficulty does not match label")
        return self
