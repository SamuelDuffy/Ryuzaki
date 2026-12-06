"""X24: the within-topic stylometry comparator fits on (train author, topic) corpora only."""

from __future__ import annotations

from pathlib import Path

import pytest
from textstyle_core.schemas import Message
from textstyle_eval.runner.comparators import _train_corpora_by_author_topic, build_comparator
from textstyle_eval.runner.config import ComparatorConfig


def _msgs(
    author: str, topic: str | None, n: int, words: int, split: str = "train"
) -> list[Message]:
    return [
        Message(
            message_id=f"{author}-{topic}-{i}",
            author_id=author,
            platform="synthetic",
            text=" ".join(["w"] * words),
            split=split,
            topic=topic,
        )
        for i in range(n)
    ]


def test_corpora_per_author_topic_with_minimum() -> None:
    msgs = _msgs("a", "x", 20, 3) + _msgs("a", "y", 5, 3) + _msgs("b", None, 30, 3)
    corpora, groups = _train_corpora_by_author_topic(msgs, "synthetic", 20)
    assert groups == ["x"]  # a/y too small, b has no topic
    assert len(corpora[0].messages) == 20


def test_within_topic_comparator_builds_and_rejects_non_train(tmp_path: Path) -> None:
    train = [m for i in range(10) for t in ("x", "y") for m in _msgs(f"{t}{i}", t, 20, 2 + i)]
    cfg = ComparatorConfig(id="E1w", kind="stylometry_within_topic")
    built = build_comparator(cfg, train, "synthetic", tmp_path)
    assert built.version.endswith("+within-topic")
    with pytest.raises(ValueError, match="non-train"):
        build_comparator(cfg, _msgs("z", "x", 20, 2, split="val"), "synthetic", tmp_path)
