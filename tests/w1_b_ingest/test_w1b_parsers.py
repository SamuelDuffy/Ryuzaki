"""W1-B: parsers satisfy tests/fixtures/synthetic_only/edge_cases/README.md."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from textstyle_core.ingest import (
    ChatFormat,
    ParseConfig,
    ParseError,
    ParseResult,
    SpeakerSelection,
    SpeakerSelectionError,
    list_speakers,
    parse,
    parse_json_chat,
    parse_txt_chat,
    parse_txt_single,
    select_speaker,
)
from textstyle_core.quality import corpus_stats

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only"
EDGE = FIXTURES / "edge_cases"


def _parse_file(path: Path) -> ParseResult:
    fmt: ChatFormat = "json_chat" if path.suffix == ".json" else "txt_chat"
    return parse(path.read_bytes(), fmt, source_id=path.stem)


def _select(path: Path, speaker: str) -> SpeakerSelection:
    return select_speaker(_parse_file(path), speaker, author_id="a1", platform="synthetic")


@pytest.mark.parametrize("name", ["empty.txt", "empty.json"])
def test_empty_files_parse_to_zero_messages(name: str) -> None:
    parsed = _parse_file(EDGE / name)
    assert parsed.messages == ()
    assert list_speakers(parsed) == []


def test_emoji_only_messages_kept() -> None:
    sel = _select(EDGE / "emoji_only.txt", "Kavo Lenri")
    assert len(sel.messages) == 2
    assert sel.excluded_reason_counts == {}
    assert all(not any(ch.isalnum() for ch in m.text) for m in sel.messages)


def test_quotes_and_forwards_excluded() -> None:
    kavo = _select(EDGE / "quotes_forwards.txt", "Kavo Lenri")
    sami = _select(EDGE / "quotes_forwards.txt", "Sami Tirpa")
    assert kavo.excluded_reason_counts == {"quote": 1}
    assert sami.excluded_reason_counts == {"forward": 1}
    assert len(kavo.messages) == len(sami.messages) == 1


def test_bot_system_media_deleted_excluded() -> None:
    path = EDGE / "bot_and_system.txt"
    assert _select(path, "SYSTEM").excluded_reason_counts == {"system": 1}
    assert _select(path, "ReminderBot").excluded_reason_counts == {"bot": 1}
    kavo = _select(path, "Kavo Lenri")
    assert kavo.excluded_reason_counts == {"media": 1}
    assert len(kavo.messages) == 1
    # "This message was deleted" counts as system (edge_cases/README.md).
    assert _select(path, "Sami Tirpa").excluded_reason_counts == {"system": 1}


def test_mixed_language_counts_more_than_one_language() -> None:
    sel = _select(EDGE / "mixed_language.txt", "Kavo Lenri")
    assert len(sel.messages) == 3
    langs = corpus_stats(sel.messages).languages
    assert len([k for k in langs if k != "und"]) > 1


def test_bom_and_crlf() -> None:
    raw = (EDGE / "bom_crlf.txt").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf") and b"\r\n" in raw
    parsed = _parse_file(EDGE / "bom_crlf.txt")
    assert list_speakers(parsed)[0].name == "Kavo Lenri"
    assert all("\r" not in m.text and "﻿" not in m.text for m in parsed.messages)


def test_near_identical_names_stay_distinct() -> None:
    parsed = _parse_file(EDGE / "near_identical_names.txt")
    names = [s.name for s in list_speakers(parsed)]
    assert names == ["Rina Vell", "Rina VeIl", "Rina  Vell"]
    sel = select_speaker(parsed, "Rina Vell", author_id="a", platform="synthetic")
    assert len(sel.messages) == 2


def test_multiline_and_colons_json() -> None:
    parsed = _parse_file(EDGE / "multiline_and_colons.json")
    assert parsed.messages[0].text == "line one\nline two: still me"
    assert parsed.messages[1].text == "time is 10:30: ok?"
    assert parsed.messages[0].timestamp_utc == datetime(2026, 2, 1, 10, 0, tzinfo=UTC)
    assert parsed.messages[1].timestamp_utc is None
    sel = _select(EDGE / "multiline_and_colons.json", "Kavo Lenri")
    assert sel.excluded_reason_counts == {"empty": 1}


def test_txt_continuation_lines_and_colons_in_text() -> None:
    data = (
        "preamble line\n"
        "[2026-01-01 10:00:00] Ana: first: part\n"
        "second line\n"
        "[2026-01-01 10:00:05] Bo:\n"
        "[2026-01-01 10:00:09] a:b: hi\n"
    )
    parsed = parse_txt_chat(data, source_id="t")
    assert parsed.n_unparsed_lines == 1
    assert [m.speaker for m in parsed.messages] == ["Ana", "Bo", "a:b"]
    assert parsed.messages[0].text == "first: part\nsecond line"
    assert parsed.messages[1].text == ""
    assert parsed.messages[0].conversation_id == "t"


def test_txt_and_json_chat_fixtures_agree() -> None:
    for txt in sorted((FIXTURES / "chats").glob("*.txt")):
        a = parse_txt_chat(txt.read_bytes(), source_id=txt.stem)
        b = parse_json_chat(txt.with_suffix(".json").read_bytes(), source_id=txt.stem)
        assert [(m.speaker, m.text, m.timestamp_utc) for m in a.messages] == [
            (m.speaker, m.text, m.timestamp_utc) for m in b.messages
        ]
        assert len(list_speakers(a)) >= 2


def test_single_speaker_txt() -> None:
    parsed = parse_txt_single(b"hello there\n\n  \nsecond one\r\n", speaker="me", source_id="s")
    assert [m.text for m in parsed.messages] == ["hello there", "second one"]
    assert {m.speaker for m in parsed.messages} == {"me"}
    with pytest.raises(ParseError):
        parse(b"x", "txt_single", source_id="s")


def test_utf16_with_bom_accepted() -> None:
    data = "[2026-01-01 10:00:00] Ana: hola".encode("utf-16")
    assert parse_txt_chat(data, source_id="u").messages[0].text == "hola"


SECRET = "zqxsecretcontent"


@pytest.mark.parametrize(
    "data",
    [
        b"\xff\x00\xfe" + SECRET.encode(),
        SECRET.encode() + b"\x80\x81",
        ("[2026-01-01 10:00:00] A: " + SECRET + "\x00").encode(),
    ],
)
def test_bad_encoding_rejected_without_content_in_error(data: bytes) -> None:
    with pytest.raises(ParseError) as info:
        parse_txt_chat(data, source_id="x")
    assert SECRET not in str(info.value)


@pytest.mark.parametrize(
    "payload",
    [
        '{"speaker": "' + SECRET + '"}',
        '[{"speaker": "' + SECRET + '"}]',
        '[{"speaker": 3, "content": "' + SECRET + '"}]',
        '["' + SECRET + '"]',
        '[{"speaker": "a", "content": "' + SECRET,
    ],
)
def test_bad_json_rejected_without_content_in_error(payload: str) -> None:
    with pytest.raises(ParseError) as info:
        parse_json_chat(payload, source_id="x")
    assert SECRET not in str(info.value)


def test_bad_timestamp_counted_not_fatal() -> None:
    payload = json.dumps([{"speaker": "a", "content": "x", "timestamp": "yesterday"}])
    parsed = parse_json_chat(payload, source_id="x")
    assert parsed.n_bad_timestamps == 1
    assert parsed.messages[0].timestamp_utc is None


def test_size_and_count_limits() -> None:
    with pytest.raises(ParseError):
        parse_txt_single(b"a\n" * 100, speaker="s", source_id="x", config=ParseConfig(max_bytes=50))
    with pytest.raises(ParseError):
        parse_txt_single(
            b"a\n" * 10, speaker="s", source_id="x", config=ParseConfig(max_messages=5)
        )


def test_selection_errors_do_not_leak_names() -> None:
    parsed = parse_txt_chat("[2026-01-01 10:00:00] Ana: hi", source_id="x")
    with pytest.raises(SpeakerSelectionError) as info:
        select_speaker(parsed, "Zebulon Quux", author_id="a", platform="p")
    assert "Zebulon" not in str(info.value)
    with pytest.raises(SpeakerSelectionError):
        select_speaker(parsed, [], author_id="a", platform="p")


def test_message_ids_unique_and_stable() -> None:
    path = FIXTURES / "chats" / "conv_cooking_00.txt"
    first = _parse_file(path)
    ids = {
        m.message_id
        for s in list_speakers(first)
        for m in select_speaker(first, s.name, author_id="a", platform="p").messages
    }
    assert len(ids) == len(first.messages)
    again = select_speaker(
        _parse_file(path), list_speakers(first)[0].name, author_id="a", platform="p"
    )
    assert {m.message_id for m in again.messages} <= ids
