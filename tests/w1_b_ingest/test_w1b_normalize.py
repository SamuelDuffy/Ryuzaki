"""W1-B: style-preserving view, masked view and eligibility rules."""

from __future__ import annotations

import pytest
from textstyle_core.normalize import (
    PLACEHOLDER_EMAIL,
    PLACEHOLDER_HANDLE,
    PLACEHOLDER_ID,
    PLACEHOLDER_NAME,
    PLACEHOLDER_PHONE,
    PLACEHOLDER_URL,
    EligibilityConfig,
    classify,
    mask_sensitive,
    style_view,
)


def test_style_view_only_touches_encoding_and_line_endings() -> None:
    text = "﻿LOL  teh   Café!!! 😂\r\nsecond\rthird  "
    out = style_view(text)
    assert out == "LOL  teh   Café!!! 😂\nsecond\nthird  "


def test_style_view_keeps_fullwidth_characters() -> None:
    fullwidth = "".join(map(chr, (0xFF57, 0xFF4F, 0xFF57)))
    assert style_view(fullwidth) == fullwidth


def test_mask_sensitive_typed_placeholders() -> None:
    text = (
        "mail kavo.l+x@example.org or see https://ex.example/a?b=1 and www.example.com, "
        "ping @kavo_l, call +44 20 7946 0958, id 123456789012, ask Sami Tirpa"
    )
    masked = mask_sensitive(text, known_names=["Sami Tirpa"])
    for secret in ("kavo.l", "https", "www.", "@kavo_l", "7946", "123456789012", "Sami"):
        assert secret not in masked.text
    assert masked.replacements == {
        PLACEHOLDER_URL: 2,
        PLACEHOLDER_EMAIL: 1,
        PLACEHOLDER_HANDLE: 1,
        PLACEHOLDER_PHONE: 1,
        PLACEHOLDER_ID: 1,
        PLACEHOLDER_NAME: 1,
    }
    # Surrounding style (punctuation, casing) is untouched.
    assert masked.text.startswith("mail <EMAIL> or see <URL> and <URL>, ping <HANDLE>,")


@pytest.mark.parametrize(
    "text", ["meet at 10:30 on 2026-02-01", "score 3-2!!", "lol 😂 ok", "C: drive is 95% full"]
)
def test_mask_leaves_non_pii_alone(text: str) -> None:
    masked = mask_sensitive(text)
    assert masked.text == text
    assert masked.replacements == {}


def test_mask_names_whole_word_only() -> None:
    masked = mask_sensitive("Ana and Anabel", known_names=["Ana"])
    assert masked.text == "<NAME> and Anabel"


@pytest.mark.parametrize(
    ("text", "speaker", "reason"),
    [
        ("Sami joined the chat", "SYSTEM", "system"),
        ("This message was deleted", "Kavo", "system"),
        ("[bot] Reminder", "ReminderBot", "bot"),
        ("hi", "helper [bot]", "bot"),
        ("   \n ", "Kavo", "empty"),
        ("", "Kavo", "empty"),
        ("<Media omitted>", "Kavo", "media"),
        ("image omitted", "Kavo", "media"),
        ("Forwarded message: stuff", "Kavo", "forward"),
        ("> quoted\n> more", "Kavo", "quote"),
        ("ok see u there", "Kavo", None),
        ("😂😂", "Kavo", None),
    ],
)
def test_classify_reasons(text: str, speaker: str, reason: str | None) -> None:
    assert classify(text, speaker).reason == reason


def test_partial_quote_strips_quoted_lines() -> None:
    result = classify("> what they said\nmy actual reply", "Kavo")
    assert result.eligible and result.partial_quote
    assert result.text == "my actual reply"


def test_eligibility_config_is_configurable() -> None:
    cfg = EligibilityConfig(bot_speakers=("Helper",), system_speakers=("Admin",))
    assert classify("hello", "helper", cfg).reason == "bot"
    assert classify("hello", "ADMIN", cfg).reason == "system"
    assert classify("hello", "SYSTEM", cfg).reason is None
