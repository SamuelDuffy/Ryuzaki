"""Integrity audit: bots/deleted, placeholders, exact and near duplicates, low-text authors."""

from __future__ import annotations

from textstyle_core.schemas import Message
from textstyle_eval.datasets import AuditConfig, audit_messages, find_near_duplicate_pairs
from textstyle_eval.datasets.audit import is_bot_or_deleted


def _m(mid: str, author: str, text: str) -> Message:
    return Message(message_id=mid, author_id=author, platform="synthetic", text=text)


def test_bot_patterns() -> None:
    cfg = AuditConfig()
    for name in ("[deleted]", "AutoModerator", "remind_bot", "RemindMeBot", "x-BOT"):
        assert is_bot_or_deleted(name, cfg), name
    for name in ("Talbot", "abbot", "robotics_fan", "botanist"):
        assert not is_bot_or_deleted(name, cfg), name


def test_audit_counts_and_cleaning(messages: list[Message]) -> None:
    base = messages[:60]  # first author only has 24 messages; plenty of text
    a0 = base[0]
    extra = [
        _m("z1", a0.author_id, a0.text),  # exact duplicate (same author)
        _m("z2", "other", "  " + a0.text.upper() + " "),  # exact after normalization
        _m("z3", "other", a0.text + " zz"),  # near duplicate
        _m("z4", "[deleted]", "anything at all here"),
        _m("z5", "helper_bot", "beep boop synthetic"),
        _m("z6", "other", "[removed]"),
        _m("z7", "tiny", "short synthetic line from a low text author"),
    ]
    res = audit_messages(
        base + extra,
        dataset_id="d",
        author_id_semantics="synthetic",
        config=AuditConfig(min_messages=5),
    )
    a = res.audit
    assert a.n_messages == len(base) + len(extra)
    assert a.n_exact_duplicates == 2
    assert a.n_near_duplicates == 1
    assert a.n_bot_or_deleted_authors == 2
    assert res.excluded_authors == ["[deleted]", "helper_bot"]
    assert "other" in res.low_text_authors and "tiny" in res.low_text_authors
    assert a.n_low_text_authors == len(res.low_text_authors)
    kept_ids = {m.message_id for m in res.clean_messages}
    assert a0.message_id in kept_ids
    assert not kept_ids & {f"z{i}" for i in range(1, 8)}
    assert set(res.eligible_authors).isdisjoint(res.low_text_authors)
    assert any("placeholder" in w for w in a.warnings)


def test_audit_output_contains_no_text(messages: list[Message]) -> None:
    res = audit_messages(messages, dataset_id="d", author_id_semantics="synthetic")
    dumped = res.audit.model_dump_json()
    assert not any(m.text in dumped for m in messages)


def test_find_near_duplicate_pairs_orders_ids() -> None:
    msgs = [
        _m("b", "u1", "the fictional heron waded slowly through the pretend marsh"),
        _m("a", "u2", "the fictional heron waded slowly through the pretend marsh!"),
        _m("c", "u3", "completely different invented sentence about lanterns"),
    ]
    assert find_near_duplicate_pairs(msgs) == [("a", "b")]


def test_short_texts_only_checked_exactly() -> None:
    msgs = [_m("a", "u1", "lol"), _m("b", "u2", "lol!"), _m("c", "u3", "lol")]
    assert find_near_duplicate_pairs(msgs) == [("a", "c")]


def test_fresh_population_excludes_authors_eligible_elsewhere() -> None:
    vocab = [
        "amber",
        "birch",
        "cedar",
        "delta",
        "ember",
        "fjord",
        "glade",
        "heron",
        "indigo",
        "jasper",
        "kelp",
        "lumen",
    ]

    def text(i: int, j: int) -> str:  # every message distinct (no near-duplicates)
        return " ".join(f"{vocab[(i * 5 + k * j) % len(vocab)]}{i}{k}" for k in range(6))

    msgs = [_m(f"a{i}", "prolific", text(i, 1)) for i in range(12)]
    msgs += [_m(f"b{i}", "modest", text(i + 40, 3)) for i in range(6)]
    kw = {"dataset_id": "t", "author_id_semantics": "synthetic"}
    main = audit_messages(msgs, config=AuditConfig(min_messages=10), **kw)
    fresh = audit_messages(
        msgs, config=AuditConfig(min_messages=5, exclude_if_eligible_under=(10, 0)), **kw
    )
    assert main.eligible_authors == ["prolific"]
    assert fresh.eligible_authors == ["modest"]  # disjoint from the main build
    assert {m.author_id for m in fresh.clean_messages} == {"modest"}
    assert any("fresh population" in w for w in fresh.audit.warnings)
    default = audit_messages(msgs, config=AuditConfig(min_messages=5), **kw)
    assert set(default.eligible_authors) == {"prolific", "modest"}  # option off: unchanged
