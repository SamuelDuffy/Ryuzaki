"""StyleDiffLR on synthetic personas: learns to separate authors with distinct habits."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
from textstyle_core.schemas import Corpus, Message
from textstyle_core.scoring.diff_lr import StyleDiffLR

STYLES: dict[str, Callable[[int], str]] = {
    "a": lambda i: f"hey!! so i think item {i} is fine lol",
    "b": lambda i: f"Dear team, regarding item {i}; please advise.",
    "c": lambda i: f"ok... item {i}?? not sure tbh",
    "d": lambda i: f"Item {i} -- confirmed. Thanks, D.",
    "e": lambda i: f"yo item {i} done :)",
}


def _msgs(split: str) -> list[Message]:
    out = []
    for a, f in STYLES.items():
        for i in range(60):
            out.append(
                Message(
                    message_id=f"{split}-{a}-{i:03d}",
                    author_id=f"{split}{a}",
                    platform="chat",
                    text=f(i),
                    split="train" if split == "tr" else "val",
                )
            )
    return out


def _corpus(msgs: list[Message], cid: str) -> Corpus:
    return Corpus(corpus_id=cid, author_slot="A", messages=tuple(msgs), source_dataset="synthetic")


def test_diff_lr_ranks_same_author_above_different() -> None:
    model = StyleDiffLR(pairs_per_class=300, seed=0).fit(_msgs("tr"))
    ev = _msgs("ev")
    by: dict[str, list[Message]] = {}
    for m in ev:
        by.setdefault(m.author_id, []).append(m)
    names = sorted(by)
    pos_raw = [
        model.score(_corpus(by[a][:10], "x"), _corpus(by[a][10:20], "y")).raw_score for a in names
    ]
    neg_raw = [
        model.score(_corpus(by[a][:10], "x"), _corpus(by[b][10:20], "y")).raw_score
        for a in names
        for b in names
        if a != b
    ]
    pos = [float(s) for s in pos_raw if s is not None]
    neg = [float(s) for s in neg_raw if s is not None]
    assert len(pos) == len(pos_raw) and len(neg) == len(neg_raw)
    assert np.mean(pos) > np.mean(neg)
    assert min(pos) > float(np.median(neg))
    assert (
        model.score(_corpus(by[names[0]][:5], "x"), _corpus(by[names[1]][:5], "y")).score_semantics
        == "uncalibrated_similarity"
    )
