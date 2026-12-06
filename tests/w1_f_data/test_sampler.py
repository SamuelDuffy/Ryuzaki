"""Pair sampler invariants on synthetic data, including property-based checks."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from textstyle_core.schemas import Message
from textstyle_eval.pairs import PairManifest, PairSamplerConfig, materialize_pair, sample_pairs
from textstyle_eval.splits import SplitManifest, apply_split, assign_authors

MessageFactory = Callable[..., list[Message]]


def _build(
    msgs: list[Message], cfg: PairSamplerConfig, seed: int = 0
) -> tuple[SplitManifest, list[Message], PairManifest]:
    sm = assign_authors(sorted({m.author_id for m in msgs}), dataset_id="d", seed=seed)
    split_msgs = apply_split(msgs, sm)
    return sm, split_msgs, sample_pairs(split_msgs, sm, cfg, seed)


def _check_invariants(sm: SplitManifest, msgs: list[Message], pm: PairManifest) -> None:
    by_id = {m.message_id: m for m in msgs}
    a2s = sm.author_to_split()
    for p in pm.pairs:
        side_a = [by_id[i] for i in p.message_ids_a]
        side_b = [by_id[i] for i in p.message_ids_b]
        assert {m.author_id for m in side_a} == {p.author_a}
        assert {m.author_id for m in side_b} == {p.author_b}
        assert a2s[p.author_a] == a2s[p.author_b] == p.split
        assert all(m.split == p.split for m in side_a + side_b)
        assert not set(p.message_ids_a) & set(p.message_ids_b)
        assert (p.label == 1) == (p.author_a == p.author_b)
        if p.stratum == "positive_same_topic":
            assert len(set(p.topics_a) | set(p.topics_b)) == 1
        if p.stratum == "positive_cross_topic":
            assert not set(p.topics_a) & set(p.topics_b)
        if p.stratum == "negative_same_topic":
            assert p.topics_a == p.topics_b and len(p.topics_a) == 1
        if p.stratum == "negative_length_matched":
            la = sum(len(m.text) for m in side_a)
            lb = sum(len(m.text) for m in side_b)
            assert abs(la - lb) <= pm.config.length_tolerance * la
        materialize_pair(p, by_id, "d")  # shared schema accepts it


def test_all_strata_produced_and_valid(messages: list[Message]) -> None:
    cfg = PairSamplerConfig(messages_per_side=(3, 4))
    sm, msgs, pm = _build(messages, cfg)
    _check_invariants(sm, msgs, pm)
    strata = Counter((p.split, p.messages_per_side, p.stratum) for p in pm.pairs)
    for split in ("train", "val", "test"):
        for k in (3, 4):
            for s in cfg.strata:
                assert strata[(split, k, s)] > 0, (split, k, s)


def test_shortfalls_recorded_when_windows_too_large(messages: list[Message]) -> None:
    # 8 messages per author per topic: k=5 same-topic positives need 10.
    _, _, pm = _build(messages, PairSamplerConfig(messages_per_side=(5,)))
    assert not any(p.stratum == "positive_same_topic" for p in pm.pairs)
    assert pm.shortfalls["train:k5:positive_same_topic"] > 0


def test_positive_prefers_new_conversations(message_factory: MessageFactory) -> None:
    # 16 messages per topic over 8 conversations; k=4 can always avoid A's conversations.
    msgs = message_factory(per_topic=16, n_convs_per_topic=8)
    _, split_msgs, pm = _build(msgs, PairSamplerConfig(messages_per_side=(4,)))
    by_id = {m.message_id: m for m in split_msgs}
    positives = [p for p in pm.pairs if p.label == 1]
    assert positives
    for p in positives:
        convs_a = {by_id[i].conversation_id for i in p.message_ids_a}
        convs_b = {by_id[i].conversation_id for i in p.message_ids_b}
        assert not convs_a & convs_b


@settings(
    max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(
    n_authors=st.integers(min_value=3, max_value=14),
    n_topics=st.integers(min_value=1, max_value=4),
    per_topic=st.integers(min_value=1, max_value=9),
    k=st.integers(min_value=1, max_value=6),
    seed=st.integers(min_value=0, max_value=10_000),
)
def test_invariants_hold_for_random_datasets(
    message_factory: MessageFactory,
    n_authors: int,
    n_topics: int,
    per_topic: int,
    k: int,
    seed: int,
) -> None:
    msgs = message_factory(n_authors=n_authors, n_topics=n_topics, per_topic=per_topic, seed=seed)
    sm, split_msgs, pm = _build(msgs, PairSamplerConfig(messages_per_side=(k,)), seed=seed)
    assigned = [a for v in sm.authors.values() for a in v]
    assert len(assigned) == len(set(assigned)) == n_authors
    _check_invariants(sm, split_msgs, pm)


def test_asymmetric_positive_fallback(message_factory: MessageFactory) -> None:
    # 24 messages per author: k=15 symmetric positives need 30 (none); k+q fits for q=5 (20)
    # but not q=10 (25).
    msgs = message_factory()
    base = {"messages_per_side": (15,), "strata": ("positive_random",), "questioned_sizes": (5, 10)}
    sm, split_msgs, off = _build(msgs, PairSamplerConfig(**base))
    assert not [p for p in off.pairs if p.label == 1]
    _, _, on = _build(msgs, PairSamplerConfig(**base, asymmetric_positive_fallback=True))
    _check_invariants(sm, split_msgs, on)
    asym = [p for p in on.pairs if ":asym:" in p.pair_id]
    assert asym and all(p.label == 1 and p.questioned_size == 5 for p in asym)
    assert all(len(p.message_ids_a) == 15 and len(p.message_ids_b) == 5 for p in asym)
    assert len({p.author_a for p in asym}) == len(asym)  # one per author
    assert on.shortfalls == off.shortfalls  # symmetric shortfall still reported


def test_asymmetric_fallback_off_keeps_manifest_hash(messages: list[Message]) -> None:
    cfg = PairSamplerConfig(messages_per_side=(3,), questioned_sizes=(2,))
    _, _, a = _build(messages, cfg)
    _, _, b = _build(messages, cfg.model_copy(update={"asymmetric_positive_fallback": False}))
    assert a.manifest_hash == b.manifest_hash
    _, _, c = _build(messages, cfg.model_copy(update={"asymmetric_positive_fallback": True}))
    assert c.manifest_hash != a.manifest_hash  # the option is part of the manifest when on
