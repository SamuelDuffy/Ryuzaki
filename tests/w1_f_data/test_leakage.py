"""Benchmark leakage attack tests (outline 09A.12) for the splitter and pair sampler."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from pydantic import ValidationError
from textstyle_core.schemas import Message
from textstyle_eval.pairs import (
    PairManifest,
    PairRecord,
    PairSamplerConfig,
    check_pairs_within_splits,
    materialize_pair,
    sample_pairs,
)
from textstyle_eval.splits import (
    LeakageError,
    SplitManifest,
    apply_split,
    assign_authors,
    canonical_hash,
    check_no_cross_split_duplicates,
)

MessageFactory = Callable[..., list[Message]]


def _authors(msgs: list[Message]) -> list[str]:
    return sorted({m.author_id for m in msgs})


def _rehash(body: dict[str, Any]) -> dict[str, Any]:
    body = {k: v for k, v in body.items() if k != "manifest_hash"}
    hashed = {**body, "authors": {s: sorted(a) for s, a in body["authors"].items()}}
    return {**body, "manifest_hash": canonical_hash(hashed)}


def test_duplicate_author_in_splitter_input_fails() -> None:
    with pytest.raises(LeakageError, match="more than once"):
        assign_authors(["a", "b", "c", "a"], dataset_id="d", seed=0)


def test_author_in_two_splits_fails_even_with_valid_hash() -> None:
    m = assign_authors([f"a{i}" for i in range(20)], dataset_id="d", seed=0)
    body = m.model_dump(mode="json")
    leaked = body["authors"]["train"][0]
    body["authors"]["test"] = [*body["authors"]["test"], leaked]
    with pytest.raises(ValidationError, match="more than once"):
        SplitManifest.model_validate(_rehash(body))


def test_tampered_split_manifest_hash_fails() -> None:
    m = assign_authors([f"a{i}" for i in range(20)], dataset_id="d", seed=0)
    body = m.model_dump(mode="json")
    moved = body["authors"]["train"].pop()
    body["authors"]["val"].append(moved)
    with pytest.raises(ValidationError, match="hash"):
        SplitManifest.model_validate(body)


def test_every_author_in_exactly_one_split(messages: list[Message]) -> None:
    authors = _authors(messages)
    m = assign_authors(authors, dataset_id="d", seed=3)
    assigned = [a for split in m.authors.values() for a in split]
    assert sorted(assigned) == authors
    assert all(len(v) > 0 for v in m.authors.values())


def test_split_is_seeded_and_hash_stable() -> None:
    authors = [f"a{i}" for i in range(30)]
    m1 = assign_authors(authors, dataset_id="d", seed=1)
    m2 = assign_authors(list(reversed(authors)), dataset_id="d", seed=1)
    m3 = assign_authors(authors, dataset_id="d", seed=2)
    assert m1 == m2
    assert m1.manifest_hash != m3.manifest_hash


def test_message_with_unassigned_author_fails(messages: list[Message]) -> None:
    m = assign_authors(_authors(messages)[1:], dataset_id="d", seed=0)
    with pytest.raises(LeakageError, match="no split"):
        apply_split(messages, m)


def test_near_duplicate_across_splits_fails(messages: list[Message]) -> None:
    m = assign_authors(_authors(messages), dataset_id="d", seed=0)
    split_msgs = apply_split(messages, m)
    train_msg = next(x for x in split_msgs if x.split == "train")
    test_msg = next(x for x in split_msgs if x.split == "test")
    copy = test_msg.model_copy(update={"text": train_msg.text + " ok"})
    attacked = [x if x.message_id != test_msg.message_id else copy for x in split_msgs]
    with pytest.raises(LeakageError, match="cross splits"):
        check_no_cross_split_duplicates(attacked)
    check_no_cross_split_duplicates(split_msgs)  # the clean set passes


def test_near_duplicate_within_one_split_is_allowed(messages: list[Message]) -> None:
    m = assign_authors(_authors(messages), dataset_id="d", seed=0)
    split_msgs = apply_split(messages, m)
    a, b = [x for x in split_msgs if x.split == "train"][:2]
    attacked = [
        x if x.message_id != b.message_id else b.model_copy(update={"text": a.text})
        for x in split_msgs
    ]
    check_no_cross_split_duplicates(attacked)


def _record(**over: Any) -> PairRecord:
    base: dict[str, Any] = {
        "pair_id": "p0",
        "split": "val",
        "messages_per_side": 2,
        "stratum": "positive_same_topic",
        "difficulty": "positive_same_topic",
        "label": 1,
        "author_a": "x",
        "author_b": "x",
        "message_ids_a": ("m1", "m2"),
        "message_ids_b": ("m3", "m4"),
        "topics_a": ("t",),
        "topics_b": ("t",),
    }
    return PairRecord(**{**base, **over})


def test_positive_pair_with_overlapping_message_ids_rejected() -> None:
    _record()  # valid
    with pytest.raises(ValidationError, match="share message IDs"):
        _record(message_ids_b=("m2", "m3"))


def test_materialized_pair_with_overlap_rejected_by_schema() -> None:
    msgs = {
        f"m{i}": Message(
            message_id=f"m{i}", author_id="x", platform="synthetic", text="t", split="val"
        )
        for i in range(1, 5)
    }
    pair = materialize_pair(_record(), msgs, "d")
    assert pair.label == 1
    bad = _record().model_construct(**{**_record().model_dump(), "message_ids_b": ("m2", "m3")})
    with pytest.raises(ValidationError, match="must not share message IDs"):
        materialize_pair(bad, msgs, "d")


def test_label_must_match_authors() -> None:
    with pytest.raises(ValidationError, match="label"):
        _record(author_b="y")


def test_sampler_rejects_messages_whose_split_disagrees(messages: list[Message]) -> None:
    m = assign_authors(_authors(messages), dataset_id="d", seed=0)
    split_msgs = apply_split(messages, m)
    first = split_msgs[0]
    wrong = "val" if first.split != "val" else "test"
    attacked = [first.model_copy(update={"split": wrong}), *split_msgs[1:]]
    with pytest.raises(LeakageError):
        sample_pairs(attacked, m, PairSamplerConfig(messages_per_side=(3,)), seed=0)


def test_pair_with_author_from_other_split_detected(messages: list[Message]) -> None:
    m = assign_authors(_authors(messages), dataset_id="d", seed=0)
    pm = sample_pairs(
        apply_split(messages, m), m, PairSamplerConfig(messages_per_side=(3,)), seed=0
    )
    neg = next(p for p in pm.pairs if p.label == 0 and p.split == "train")
    outsider = m.authors["test"][0]
    body = pm.hash_body()  # canonical body, so the forged hash is valid
    for p in body["pairs"]:
        if p["pair_id"] == neg.pair_id:
            p["author_b"] = outsider
    tampered = PairManifest.model_validate({**body, "manifest_hash": canonical_hash(body)})
    with pytest.raises(LeakageError, match="not in split"):
        check_pairs_within_splits(tampered, m)


def test_pair_manifest_reproducible_with_seed(message_factory: MessageFactory) -> None:
    msgs = message_factory(seed=5)
    m = assign_authors(_authors(msgs), dataset_id="d", seed=0)
    split_msgs = apply_split(msgs, m)
    cfg = PairSamplerConfig(messages_per_side=(3, 6))
    a = sample_pairs(split_msgs, m, cfg, seed=11)
    b = sample_pairs(list(reversed(split_msgs)), m, cfg, seed=11)
    c = sample_pairs(split_msgs, m, cfg, seed=12)
    assert a.manifest_hash == b.manifest_hash
    assert a.manifest_hash != c.manifest_hash
