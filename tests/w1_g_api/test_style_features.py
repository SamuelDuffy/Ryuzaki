"""Schema 1.3 readable style features (X16): percentile, difference class, shared habit."""

from __future__ import annotations

from textstyle_api.explain import _percentile, compare_style
from textstyle_api.scoring_wiring import LuarPipeline
from textstyle_core.schemas import Corpus, Message

from .test_scoring_wiring import _bundle, _forum, _side, _StubScorer

LEVELS = [i / 20 for i in range(21)]


def _corpus(texts: list[str], slot: str) -> Corpus:
    msgs = tuple(
        Message(message_id=f"{slot}{i}", author_id=slot, platform="upload", text=t)
        for i, t in enumerate(texts)
    )
    return Corpus(corpus_id=slot, author_slot=slot, messages=msgs, source_dataset="test")


def _table() -> dict[str, object]:
    # synthetic population: most writers end ~30% of messages with a full stop
    q = [0.0] * 4 + [
        0.1,
        0.15,
        0.2,
        0.25,
        0.3,
        0.3,
        0.35,
        0.4,
        0.45,
        0.5,
        0.55,
        0.6,
        0.65,
        0.7,
        0.75,
        0.8,
        0.9,
    ]
    return {
        "source_analysis": "artifacts/analyses/x16_feature_explain-test",
        "population_quantile_levels": LEVELS,
        "features": [
            {
                "name": "terminal_period",
                "statistic": "terminal_period.pooled",
                "auc": 0.7,
                "auc_ci": [0.6, 0.8],
                "n_authors": 40,
                "population_quantiles": q,
                "within_q50": 0.1,
                "within_q90": 0.3,
            }
        ],
    }


def test_percentile_handles_ties_and_interpolates() -> None:
    q = [0.0] * 5 + [i / 16 for i in range(1, 17)]
    assert _percentile(0.0, q, LEVELS) == 10.0  # tie block 0..0.2 -> middle
    assert _percentile(1.0, q, LEVELS) == 100.0
    assert 0.0 <= _percentile(0.5, q, LEVELS) <= 100.0


def test_shared_unusual_habit_and_unusual_difference() -> None:
    always = [f"synthetic line {i}." for i in range(10)]
    never = [f"synthetic line {i}" for i in range(10)]
    sf = compare_style(_table(), "sms", _corpus(always, "A"), _corpus(always, "B"))
    assert sf is not None
    f = sf.features[0]
    assert f.value_known == 1.0 and f.difference == "similar" and f.shared_unusual
    assert f.percentile_known == 100.0
    sf = compare_style(_table(), "sms", _corpus(always, "A"), _corpus(never, "B"))
    assert sf is not None and sf.features[0].difference == "unusually_different"
    assert not sf.features[0].shared_unusual
    assert compare_style(None, "sms", _corpus(always, "A"), _corpus(always, "B")) is None
    assert (
        compare_style({"features": []}, "email", _corpus(always, "A"), _corpus(always, "B")) is None
    )


def test_pipeline_attaches_style_features_for_scored_cases() -> None:
    bundle = _bundle()
    bundle["policies"]["forum"]["style_features"] = _table()  # type: ignore[index]
    pipe = LuarPipeline(bundle, _StubScorer(0.9), "test-profile")
    a, qa = _side([_forum(i) for i in range(20)], "A")
    b, qb = _side([_forum(i + 100) for i in range(8)], "B")
    rep = pipe(a, qa, b, qb)
    assert rep.style_features is not None
    assert rep.style_features.features[0].name == "terminal_period"
    assert "not what the likelihood ratio was computed from" in rep.style_features.note


def test_topic_note_only_with_a_validated_table_and_high_overlap() -> None:
    from textstyle_api.explain import topic_note, topic_overlap

    same = ["the coffee grinder burrs need cleaning weekly"] * 5
    assert topic_overlap(same, same) == 1.0
    assert topic_overlap(["alpha bravo charlie"], ["delta echo foxtrot"]) == 0.0
    table = {
        "cutoff": 0.137,
        "measurable": True,
        "warned": {"numerator": 9, "denominator": 63, "value": 9 / 63, "ci": [0.014, 0.333]},
        "not_warned": {"numerator": 15, "denominator": 543},
    }
    note = topic_note(table, 0.5)
    assert note is not None and "9/63" in note and "15/543" in note
    assert topic_note(table, 0.1) is None  # below the cut-off
    assert topic_note(None, 0.9) is None  # profiles without X18 tables: unchanged
    unmeasured = topic_note({"cutoff": 0.1, "measurable": False}, 0.5)
    assert unmeasured is not None and "could not be measured" in unmeasured
