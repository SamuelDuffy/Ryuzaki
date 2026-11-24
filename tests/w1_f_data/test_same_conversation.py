"""negative_same_conversation: both sides only from conversations both authors posted in."""

from __future__ import annotations

from datetime import UTC, datetime

from textstyle_core.schemas import Message
from textstyle_eval.pairs import PairSamplerConfig, sample_pairs
from textstyle_eval.splits import assign_authors


def _msgs() -> list[Message]:
    out: list[Message] = []
    # a and b share conversations c1, c2; c has its own conversation c3.
    plan = {
        "a": ["c1"] * 3 + ["c2"] * 3 + ["c9"] * 4,
        "b": ["c1"] * 2 + ["c2"] * 2,
        "c": ["c3"] * 6,
    }
    for author, convs in plan.items():
        for i, conv in enumerate(convs):
            out.append(
                Message(
                    message_id=f"{author}{i:02d}",
                    author_id=author,
                    conversation_id=conv,
                    platform="synthetic",
                    timestamp_utc=datetime(2026, 1, 1, tzinfo=UTC),
                    text=f"msg {author} {i}",
                    topic="t",
                    split="val",
                )
            )
    return out


def test_same_conversation_pairs_share_conversations() -> None:
    msgs = _msgs()
    sm = assign_authors(
        ["a", "b", "c"], dataset_id="x", seed=0, fractions={"train": 0.0, "val": 1.0, "test": 0.0}
    )
    msgs = [m.model_copy(update={"split": "val"}) for m in msgs]
    cfg = PairSamplerConfig(messages_per_side=(3,), strata=("negative_same_conversation",))
    pm = sample_pairs(msgs, sm, cfg, seed=0)
    by_id = {m.message_id: m for m in msgs}
    assert pm.pairs, "a/b share 2 conversations with >=3 messages each side"
    for r in pm.pairs:
        assert r.difficulty == "same_conversation" and r.label == 0
        ca = {by_id[i].conversation_id for i in r.message_ids_a}
        cb = {by_id[i].conversation_id for i in r.message_ids_b}
        shared = {m.conversation_id for m in msgs if m.author_id == r.author_a} & {
            m.conversation_id for m in msgs if m.author_id == r.author_b
        }
        assert ca <= shared and cb <= shared
        assert "c9" not in ca  # a's unshared conversation never used
    assert any(k.endswith("negative_same_conversation") for k in pm.shortfalls)  # c has no partner
