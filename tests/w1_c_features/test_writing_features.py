"""Phase 09 handoff 1: writing-feature observations, pooling, language gates and stability.

All text is synthetic. Observations hold numbers and references, never text.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from textstyle_core.features.registry import FEATURES
from textstyle_core.schemas.evidence import MessageRef, Timestamp
from textstyle_core.schemas.writing_features import (
    FeatureRow,
    WritingFeaturesPayload,
    WritingPolicy,
)
from textstyle_core.writing_features import (
    ENABLED,
    ENABLED_NAMES,
    Observation,
    build_payload,
    feature_records,
    observe,
)

SHA = "a" * 64
REV = "b" * 32
ACCOUNT = "c" * 32
T0 = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)


def _ref(i: int) -> MessageRef:
    return MessageRef(
        case_id="d" * 32, file_id="E1", file_sha256=SHA, parse_revision=REV, row_index=i
    )


def _obs(
    texts: Sequence[str], *, dated: bool = True, step_minutes: int = 1, start: int = 0
) -> list[Observation]:
    out = []
    for i, t in enumerate(texts):
        ts = (
            Timestamp(utc=T0 + timedelta(minutes=step_minutes * i), status="explicit")
            if dated
            else Timestamp(utc=None, status="unknown", reason="absent")
        )
        out.append(observe(t, _ref(start + i), ACCOUNT, ts))
    return out


def _payload(
    obs: Sequence[Observation], language: str | None = "en", **kw: object
) -> WritingFeaturesPayload:
    return build_payload(
        obs,
        n_parsed_in_scope=len(obs),
        exclusions={},
        policy=WritingPolicy(eligibility="scoring_eligible", language=language, **kw),
    )


def _row(p: WritingFeaturesPayload, name: str) -> FeatureRow:
    return next(r for r in p.features if r.name == name)


# -- the handoff-1 fixture ----

QUESTION_FIXTURE = [
    "Are you coming tonight?",
    "Where did the boat go?",
    "The boat left at noon.",
    "see you there",
    "?!",  # eligible, but no word token: not applicable to terminal punctuation
]


def test_question_endings_two_of_four_with_one_missing_observation() -> None:
    obs = _obs(QUESTION_FIXTURE)
    p = _payload(obs)
    row = _row(p, "terminal_question")
    assert (row.numerator, row.denominator, row.rate) == (2.0, 4.0, 0.5)
    assert (row.n_eligible, row.n_applicable, row.n_not_applicable) == (5, 4, 1)
    assert row.denominator_unit == "token-bearing messages"
    assert row.units == "fraction of messages"
    assert row.thin  # 4 applicable messages is below the declared minimum

    recs = feature_records(obs, "terminal_question")
    applicable = [r for r in recs if r.applicable]
    assert [r.ref.row_index for r in applicable] == [0, 1, 2, 3]
    assert [r.ref.row_index for r in applicable if r.numerator == 1.0] == [0, 1]
    assert [(r.numerator, r.denominator) for r in applicable] == [
        (1.0, 1.0),
        (1.0, 1.0),
        (0.0, 1.0),
        (0.0, 1.0),
    ]
    missing = [r for r in recs if not r.applicable]
    assert [(r.ref.row_index, r.numerator, r.denominator) for r in missing] == [(4, 0.0, 0.0)]


def test_rows_follow_registry_order_and_carry_definitions() -> None:
    p = _payload(_obs(QUESTION_FIXTURE))
    expected = [f.name for f in FEATURES if f.name in ENABLED_NAMES]
    assert [r.name for r in p.features] == expected
    assert [s.name for s in ENABLED] == expected
    assert all(r.definition and r.units and r.version == "1" for r in p.features)
    assert p.reference == "no_comparable_reference"
    assert p.scope_of_claim == "descriptive_only"
    assert "likelihood_ratio" in p.not_claimed


# -- missing denominators ----


def test_zero_denominator_is_unavailable_not_zero() -> None:
    p = _payload(_obs(["?!", "...", "\U0001f600"]))
    q = _row(p, "terminal_question")
    assert q.status == "unavailable" and q.reason == "no_applicable_messages"
    assert (q.numerator, q.denominator, q.rate) == (None, None, None)
    assert q.n_applicable == 0 and q.n_not_applicable == 3
    # no cased letters: a capitalization ratio has nothing to divide by
    assert _row(p, "uppercase_ratio").status == "unavailable"
    # message length always applies
    assert _row(p, "char_count").status == "available"


def test_empty_selection_makes_every_row_unavailable() -> None:
    p = _payload([])
    assert p.volume.n_eligible == 0
    assert all(r.status == "unavailable" and r.numerator is None for r in p.features)
    assert p.stability.status == "insufficient_dated_messages"
    assert p.stability.rows == ()


def test_capitalization_denominator_is_cased_letters() -> None:
    p = _payload(_obs(["Hello There", "all lower", "SHOUT"]))
    row = _row(p, "uppercase_ratio")
    assert row.denominator_unit == "cased letters"
    assert (row.numerator, row.denominator) == (
        7.0,
        10 + 8 + 5,
    )  # H, T and S, H, O, U, T over 23 letters


# -- language gates ----


def test_function_words_need_the_declared_language() -> None:
    obs = _obs(["the boat and the sea"])
    assert _row(_payload(obs, None), "fw_article").reason == "language_not_declared"
    assert _row(_payload(obs, "de"), "fw_article").reason == "language_not_supported"
    en = _row(_payload(obs, "en"), "fw_article")
    assert (en.numerator, en.denominator) == (2.0, 5.0)
    assert en.denominator_unit == "word tokens in applicable messages"
    for lang in (None, "de"):  # language-independent rows are unaffected
        assert _row(_payload(obs, lang), "char_count").status == "available"
        assert _row(_payload(obs, lang), "emoji_count").status == "available"


def test_gated_rows_stay_visible_in_stability() -> None:
    obs = _obs([f"msg {i} the sea" for i in range(40)])
    p = _payload(obs, None)
    gated = next(r for r in p.stability.rows if r.name == "fw_total")
    assert gated.uncertainty.reason == "feature_unavailable"
    assert gated.difference is None and gated.first.rate is None
    assert [r.name for r in p.stability.rows] == [r.name for r in p.features]


# -- URL and emoji behaviour (pins the registry's current tokenizer) ----


def test_emoji_clusters_count_once_and_leave_no_tokens() -> None:
    obs = _obs(["\U0001f600\U0001f600", "\U0001f44d\U0001f3fd ok", "plain"])
    p = _payload(obs)
    assert (_row(p, "emoji_count").numerator, _row(p, "emoji_count").denominator) == (3.0, 3.0)
    assert (_row(p, "emoji_message").numerator, _row(p, "emoji_message").denominator) == (2.0, 3.0)
    # an emoji-only message has no word token: terminal punctuation does not apply to it
    assert _row(p, "terminal_none").n_applicable == 2
    assert _row(p, "token_count").numerator == 0 + 1 + 1


def test_url_pieces_are_word_tokens_in_this_registry_version() -> None:
    # Known limit, pinned so a change is noticed: URLs are not masked before measuring.
    obs = _obs(["see https://example.test/path?"])
    p = _payload(obs)
    assert _row(p, "token_count").numerator == 5.0  # see, https, example, test, path
    assert _row(p, "terminal_question").numerator == 1.0
    assert p.volume.n_tokens == 5


# -- small samples and volume ----


def test_small_samples_are_flagged_thin_and_stability_withheld() -> None:
    p = _payload(_obs(["one?", "two"]))
    assert all(r.thin for r in p.features)
    assert p.stability.status == "insufficient_dated_messages"
    assert p.stability.n_dated_used == 2
    assert p.stability.first_half.n_messages == 1


def test_volume_counts_exclusions_tokens_and_accounts() -> None:
    obs = _obs(["a b c", "d e"])
    p = build_payload(
        obs,
        n_parsed_in_scope=5,
        exclusions={"system": 2, "media": 1},
        policy=WritingPolicy(eligibility="scoring_eligible"),
    )
    v = p.volume
    assert (v.n_parsed_in_scope, v.n_eligible, v.n_excluded, v.n_tokens, v.n_accounts) == (
        5,
        2,
        3,
        5,
        1,
    )
    assert [(x.reason, x.count) for x in v.exclusions] == [("media", 1), ("system", 2)]
    with pytest.raises(ValidationError):
        build_payload(
            obs,
            n_parsed_in_scope=4,
            exclusions={"system": 1},
            policy=WritingPolicy(eligibility="all_messages"),
        )


# -- stability ----


def _halves_texts(n_half: int, q_first: int, q_second: int) -> list[str]:
    def half(q: int) -> list[str]:
        return [("is it ready" + ("?" if i < q else ".")) for i in range(n_half)]

    return half(q_first) + half(q_second)


def test_halves_report_difference_and_both_denominators() -> None:
    p = _payload(_obs(_halves_texts(10, 2, 6)))
    s = p.stability
    assert s.status == "available" and s.reason is None
    assert (s.first_half.n_messages, s.second_half.n_messages, s.n_dropped_middle) == (10, 10, 0)
    row = next(r for r in s.rows if r.name == "terminal_question")
    assert (row.first.numerator, row.first.denominator, row.first.rate) == (2.0, 10.0, 0.2)
    assert (row.second.numerator, row.second.denominator, row.second.rate) == (6.0, 10.0, 0.6)
    assert row.difference == pytest.approx(0.4)
    # ten messages per half is too few blocks: an explicit state, not a made-up interval
    assert row.uncertainty.state == "cannot_estimate"
    assert row.uncertainty.reason == "too_few_blocks"
    assert row.uncertainty.lower is None


def test_odd_count_drops_the_middle_message_and_undated_are_set_aside() -> None:
    obs = _obs([*_halves_texts(10, 2, 6), "is it ready?"]) + _obs(["x"] * 3, dated=False, start=50)
    s = _payload(obs).stability
    assert (s.n_dated_used, s.n_dropped_middle, s.n_undated_or_unusable) == (20, 1, 3)


def test_assumed_times_form_halves_only_when_included() -> None:
    assumed = [
        Observation(
            o.ref,
            o.account_ref,
            Timestamp(utc=o.timestamp.utc, status="assumed", reason="zoneless_read_as_utc"),
            o.values,
            o.n_tokens,
        )
        for o in _obs(_halves_texts(10, 2, 6))
    ]
    assert _payload(assumed).stability.status == "insufficient_dated_messages"
    on = _payload(assumed, include_assumed_times=True).stability
    assert on.status == "available" and on.n_undated_or_unusable == 0


def test_enough_blocks_give_a_deterministic_interval_around_the_difference() -> None:
    obs = _obs(_halves_texts(100, 20, 60))
    a, b = _payload(obs), _payload(obs)
    assert a == b  # fixed seed, fixed rules
    row = next(r for r in a.stability.rows if r.name == "terminal_question")
    u = row.uncertainty
    assert u.state == "estimated" and u.level == 0.95
    assert u.lower is not None and u.upper is not None and row.difference is not None
    assert u.lower <= row.difference <= u.upper
    assert a.stability.method.blocks_per_half == 5


def test_payload_contract_rejects_inconsistent_rows() -> None:
    p = _payload(_obs(QUESTION_FIXTURE))
    row = p.features[0].model_dump()
    with pytest.raises(ValidationError):
        FeatureRow(**{**row, "status": "unavailable"})  # numbers with an unavailable status
    with pytest.raises(ValidationError):
        FeatureRow(**{**row, "n_applicable": row["n_applicable"] + 1})
    with pytest.raises(ValidationError):
        WritingFeaturesPayload.model_validate({**p.model_dump(), "statement": "Authorship shown."})
