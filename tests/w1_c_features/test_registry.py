"""W1-C: one hand-computed case set per registered feature. Values are (numerator, denominator)."""

from __future__ import annotations

import pytest
from textstyle_core.features import FEATURES, REGISTRY, REGISTRY_VERSION, extract_message

NA = (0.0, 0.0)  # not applicable to this message (counts toward missingness)

THUMBS_TONE = "\U0001f44d\U0001f3fd"
HEART_VS16 = "\u2764\ufe0f"
ZWJ_FAMILY = "\U0001f468\u200d\U0001f469\u200d\U0001f467"
FLAG = "\U0001f1fa\U0001f1f8"
EMOJI_MIX = f"hi {THUMBS_TONE} {HEART_VS16} {ZWJ_FAMILY} {FLAG}"

# feature -> [(text, (numerator, denominator))], all hand-computed.
CASES: dict[str, list[tuple[str, tuple[float, float]]]] = {
    "char_count": [("hi \U0001f44d", (4, 1)), ("", (0, 1))],
    "token_count": [("don't stop, ok?", (3, 1)), ("\U0001f642 :)", (0, 1))],
    "sentence_count": [
        ("Hi there. How are you? Fine", (3, 1)),
        ("Wait... what?!", (2, 1)),
        ("!!!", (0, 1)),
        ("version 3.5 is out", (1, 1)),
    ],
    "mean_word_length": [("I am here", (7, 3)), ("\U0001f642", NA)],
    "unique_token_fraction": [("The cat the dog", (3, 4)), ("", NA)],
    "one_word_message": [("ok", (1, 1)), ("ok then", (0, 1)), ("\U0001f642", NA)],
    "uppercase_ratio": [("Hello World", (2, 10)), ("123", NA)],
    "lowercase_only_message": [("hello there", (1, 1)), ("Hello", (0, 1)), ("...", NA)],
    "all_caps_message": [("STOP IT", (1, 1)), ("Stop", (0, 1)), ("I", NA)],
    "initial_capital_message": [("...Yes", (1, 1)), ("yes Sir", (0, 1)), ("42", NA)],
    "repeated_letter_rate": [("sooo goood", (2, 2)), ("Aaah", (1, 1)), ("good", (0, 1))],
    "apostrophe_omission": [("i dont think it's fine", (1, 2)), ("hello", NA)],
    "contraction_rate": [("i dont think it\u2019s fine", (2, 5)), ("", NA)],
    "abbreviation_rate": [("lol u ok tbh", (4, 4)), ("LOL that", (1, 2))],
    "terminal_period": [("fine.", (1, 1)), ("hmm...", (0, 1)), ("\U0001f642", NA)],
    "terminal_question": [("Really?", (1, 1)), ("huh?!", (0, 1))],
    "terminal_exclaim": [("Wow! \U0001f389", (1, 1)), ("huh?!", (1, 1)), ("ok", (0, 1))],
    "terminal_ellipsis": [("hmm...", (1, 1)), ("so\u2026", (1, 1)), ("fine.", (0, 1))],
    "terminal_none": [("ok :)", (1, 1)), ("ok.", (0, 1)), ("", NA)],
    "comma_rate": [("a, b, c", (2, 3)), ("\U0001f642,", NA)],
    "ellipsis_rate": [("well... ok\u2026 fine.", (2, 3))],
    "dash_rate": [("well-known \u2014 yes -- no - ok", (3, 5))],
    "semicolon_rate": [("a; b; c", (2, 3))],
    "parenthesis_rate": [("see (this) :)", (2, 2))],
    "quote_rate": [('he said "hi" and \u201cbye\u201d', (4, 5))],
    "exclamation_rate": [("wow!! nice!", (3, 2))],
    "question_rate": [("what? why?", (2, 2))],
    "repeated_punct_rate": [("what?! no!!! ok!", (2, 1)), ("", (0, 1))],
    "emoji_count": [
        # thumbs+skin tone, heart+VS16, ZWJ family, flag: 4 clusters
        (EMOJI_MIX, (4, 1)),
        ("no emoji here", (0, 1)),
    ],
    "emoji_message": [("hi", (0, 1)), ("\U0001f642", (1, 1))],
    "emoticon_count": [(":) hi :-P <3 http://x 3:30 (see 8)", (3, 1))],
    "emoji_share_face": [("\U0001f642\U0001f602\U0001f44d", (2, 3)), ("hi", NA)],
    "emoji_share_heart": [("\u2764\ufe0f \U0001f495 \U0001f642", (2, 3))],
    "emoji_share_gesture": [("\U0001f44d \U0001f64f \U0001f525", (2, 3))],
    "fw_pronoun": [("I gave it to them", (3, 5))],
    "fw_article": [("The cat and a dog", (2, 5))],
    "fw_preposition": [("go to the park with me", (2, 6))],
    "fw_conjunction": [("tea and cake but no coffee", (2, 6))],
    "fw_auxiliary": [("she has been there", (2, 4))],
    "fw_negation": [("I don't know, never, dont", (3, 5))],
    "fw_total": [("I gave it to the dog", (4, 6)), ("", NA)],
}


def test_every_feature_has_cases() -> None:
    assert set(CASES) == set(REGISTRY)


@pytest.mark.parametrize(
    ("feature", "text", "expected"),
    [(f, t, e) for f, cases in CASES.items() for t, e in cases],
)
def test_feature_value(feature: str, text: str, expected: tuple[float, float]) -> None:
    assert extract_message(text)[feature] == (float(expected[0]), float(expected[1]))


def test_registry_entries_are_documented() -> None:
    assert REGISTRY_VERSION
    for spec in FEATURES:
        assert spec.name and spec.definition and spec.units and spec.version
        assert spec.aggregations
    english = {f.name for f in FEATURES if f.language == "en"}
    assert {f.name for f in FEATURES if f.group == "function_word"} <= english


def test_terminal_classes_partition_applicable_messages() -> None:
    for text in ["ok", "ok.", "ok?", "ok!", "ok...", "OK :) \U0001f642"]:
        values = extract_message(text)
        assert (
            sum(
                values[f"terminal_{c}"][0]
                for c in ("period", "question", "exclaim", "ellipsis", "none")
            )
            == 1.0
        )
