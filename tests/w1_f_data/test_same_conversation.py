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


def test_splitter_zero_train_odd_count_does_not_overflow() -> None:
    authors = [f"a{i}" for i in range(131)]
    sm = assign_authors(
        authors, dataset_id="x", seed=0, fractions={"train": 0.0, "val": 0.5, "test": 0.5}
    )
    sizes = {k: len(v) for k, v in sm.authors.items()}
    assert sizes["train"] == 0 and sizes["val"] + sizes["test"] == 131
    assert abs(sizes["val"] - sizes["test"]) <= 1


def test_splitter_unchanged_for_normal_fractions() -> None:
    authors = [f"a{i}" for i in range(1336)]
    sm = assign_authors(authors, dataset_id="x", seed=13)
    assert {k: len(v) for k, v in sm.authors.items()} == {"train": 936, "val": 200, "test": 200}


def test_positive_random_is_opt_in_and_disjoint() -> None:
    from textstyle_eval.pairs import STRATA

    assert "positive_random" not in STRATA  # default manifests (e.g. R0) unchanged
    msgs = _msgs()
    sm = assign_authors(
        ["a", "b", "c"], dataset_id="x", seed=0, fractions={"train": 0.0, "val": 1.0, "test": 0.0}
    )
    cfg = PairSamplerConfig(messages_per_side=(3,), strata=("positive_random",))
    pm = sample_pairs(msgs, sm, cfg, seed=0)
    assert {r.author_a for r in pm.pairs} == {"a", "c"}  # b has only 4 messages < 2k
    for r in pm.pairs:
        assert r.label == 1 and r.difficulty == "positive_random"
        assert r.author_a == r.author_b
        assert not set(r.message_ids_a) & set(r.message_ids_b)


def test_questioned_pairs_are_subsets_and_opt_in() -> None:
    msgs = _msgs()
    sm = assign_authors(
        ["a", "b", "c"], dataset_id="x", seed=0, fractions={"train": 0.0, "val": 1.0, "test": 0.0}
    )
    base_cfg = PairSamplerConfig(messages_per_side=(3,), strata=("positive_random",))
    base = sample_pairs(msgs, sm, base_cfg, seed=0)
    asym = sample_pairs(
        msgs, sm, base_cfg.model_copy(update={"questioned_sizes": (1, 2, 5)}), seed=0
    )
    sym = [r for r in asym.pairs if r.questioned_size is None]
    assert [r.model_dump() for r in sym] == [r.model_dump() for r in base.pairs]  # unchanged
    derived = [r for r in asym.pairs if r.questioned_size is not None]
    assert {r.questioned_size for r in derived} == {1, 2}  # 5 >= k=3 is skipped
    by_id = {r.pair_id: r for r in base.pairs}
    for r in derived:
        parent = by_id[r.pair_id.rsplit(":q", 1)[0]]
        assert r.message_ids_a == parent.message_ids_a  # known side untouched
        assert set(r.message_ids_b) <= set(parent.message_ids_b)
        assert len(r.message_ids_b) == r.questioned_size and r.label == parent.label
    assert "questioned_size" not in base.hash_body()["pairs"][0]  # off => old hash format


def test_questioned_size_must_be_smaller_than_k() -> None:
    import pytest
    from pydantic import ValidationError
    from textstyle_eval.pairs import PairRecord

    with pytest.raises(ValidationError, match="questioned_size"):
        PairRecord(
            pair_id="p",
            split="val",
            messages_per_side=2,
            stratum="positive_random",
            difficulty="positive_random",
            label=1,
            author_a="a",
            author_b="a",
            message_ids_a=("1", "2"),
            message_ids_b=("3", "4"),
            topics_a=(),
            topics_b=(),
            questioned_size=2,
        )
