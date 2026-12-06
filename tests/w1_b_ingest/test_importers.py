"""Importers for real-world export formats, on synthetic fixtures only (fictional people)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from textstyle_core.ingest import ParseError
from textstyle_core.ingest.importers import (
    clean_sender_bodies,
    detect_format,
    detect_format_from,
    import_discord,
    import_email,
    import_email_bytes,
    import_mapped,
    import_slack,
    import_telegram,
    import_whatsapp,
    strip_email_body,
)


def test_whatsapp_android_day_first_with_continuations_and_notices() -> None:
    data = (
        "31/12/20, 21:41 - Messages and calls are end-to-end encrypted.\n"
        "31/12/20, 21:41 - Ana Vale: hey are we still on\n"
        "for tonight?\n"
        "01/01/21, 9:05 - Ben Ruiz: yes!! see u at 8\n"
    )
    res = import_whatsapp(data, source_id="wa")
    assert [m.speaker for m in res.messages] == ["Ana Vale", "Ben Ruiz"]
    assert res.messages[0].text == "hey are we still on\nfor tonight?"
    ts = res.messages[0].timestamp_utc
    assert ts is not None and (ts.day, ts.month) == (31, 12)
    assert res.n_unparsed_lines == 1  # the encryption notice


def test_whatsapp_ios_month_first_ampm() -> None:
    data = "[1/2/2021, 9:05:00 PM] Cy Moor: ok\n[1/3/2021, 7:00:00 AM] Ana Vale: morning\n"
    res = import_whatsapp(data, source_id="wa")
    ts = res.messages[0].timestamp_utc
    assert ts is not None and (ts.month, ts.day, ts.hour) == (1, 2, 21)


def test_slack_export_skips_subtypes_and_threads(tmp_path: Path) -> None:
    (tmp_path / "users.json").write_text(json.dumps([{"id": "U1", "name": "ana"}]))
    chan = tmp_path / "general"
    chan.mkdir()
    (chan / "2021-01-01.json").write_text(
        json.dumps(
            [
                {"type": "message", "user": "U1", "text": "first", "ts": "1609459200.0001"},
                {"type": "message", "subtype": "channel_join", "user": "U1", "text": "joined"},
                {
                    "type": "message",
                    "user": "U2",
                    "text": "reply",
                    "ts": "1609459300.0",
                    "thread_ts": "1609459200.0001",
                },
            ]
        )
    )
    res = import_slack(tmp_path, source_id="slack")
    assert [(m.speaker, m.conversation_id) for m in res.messages] == [
        ("ana", "general"),
        ("U2", "general/1609459200.0001"),
    ]
    assert detect_format(tmp_path) == "slack_export"


def test_discord_skips_bots() -> None:
    data = json.dumps(
        {
            "guild": {"id": "g"},
            "channel": {"id": "c9"},
            "messages": [
                {
                    "id": "1",
                    "timestamp": "2021-01-01T10:00:00+00:00",
                    "content": "hi all",
                    "author": {"id": "a", "name": "dee"},
                },
                {
                    "id": "2",
                    "timestamp": "2021-01-01T10:01:00+00:00",
                    "content": "beep",
                    "author": {"id": "b", "name": "botty", "isBot": True},
                },
            ],
        }
    )
    res = import_discord(data, source_id="d")
    assert [m.speaker for m in res.messages] == ["dee"]
    assert res.messages[0].conversation_id == "c9"


def test_telegram_flattens_entities_and_skips_service() -> None:
    data = json.dumps(
        {
            "id": 42,
            "messages": [
                {"id": 1, "type": "service", "date": "2021-01-01T10:00:00", "actor": "Eli"},
                {
                    "id": 2,
                    "type": "message",
                    "date": "2021-01-01T10:01:00",
                    "from": "Eli",
                    "from_id": "user1",
                    "text": ["see ", {"type": "link", "text": "this"}, "!"],
                },
            ],
        }
    )
    res = import_telegram(data, source_id="t")
    assert [(m.speaker, m.text) for m in res.messages] == [("Eli", "see this!")]


def test_strip_email_body_removes_quotes_forwards_and_signature() -> None:
    body = "sounds good, will do\n\n-- \nFay\nSales\n"
    assert strip_email_body(body) == "sounds good, will do"
    body = "agreed.\n\nOn Mon, Jan 4, 2021 at 9:00 AM Gus <g@x.test> wrote:\n> earlier text\n"
    assert strip_email_body(body) == "agreed."
    body = "fyi\n-----Original Message-----\nFrom: Hal\nold stuff"
    assert strip_email_body(body) == "fyi"
    assert strip_email_body("> quoted only\nmine") == "mine"


def test_email_eml_thread_and_sender(tmp_path: Path) -> None:
    raw = (
        "From: Fay Lin <Fay@Example.test>\nTo: g@x.test\nSubject: Re: Plan\n"
        "Date: Mon, 04 Jan 2021 10:00:00 +0000\nIn-Reply-To: <root@x.test>\n"
        "Content-Type: text/plain; charset=utf-8\n\nworks for me\n\n-- \nFay\n"
    )
    p = tmp_path / "a.eml"
    p.write_text(raw)
    res = import_email([p], source_id="mail")
    (m,) = res.messages
    assert (m.speaker, m.text, m.conversation_id) == (
        "fay@example.test",
        "works for me",
        "<root@x.test>",
    )
    assert detect_format(p) == "email"


def test_mapped_json_lines_csv_and_errors() -> None:
    rows = "\n".join(
        json.dumps(r)
        for r in [
            {"from": {"name": "Ivo"}, "body": "one", "ts": 1609459200},
            {"from": {"name": "Ivo"}, "body": "", "ts": 1},
        ]
    )
    res = import_mapped(
        rows, {"speaker": "from.name", "text": "body", "timestamp": "ts"}, source_id="m"
    )
    assert [m.speaker for m in res.messages] == ["Ivo"] and res.n_unparsed_lines == 1
    assert res.messages[0].timestamp_utc is not None
    csv_data = "who,what,thread\nJo,hello there,t1\n"
    res = import_mapped(
        csv_data, {"speaker": "who", "text": "what", "conversation_id": "thread"}, source_id="c"
    )
    assert [(m.speaker, m.conversation_id) for m in res.messages] == [("Jo", "t1")]
    with pytest.raises(ParseError, match="speaker"):
        import_mapped("[]", {"text": "x"}, source_id="e")


def test_strip_email_body_corporate_formats() -> None:
    # Indented Outlook header (the Enron benchmark adapter missed these; see LOG 2026-11-24).
    assert (
        strip_email_body("ok, done.\n\n    -----Original Message-----\n    From: Kim")
        == "ok, done."
    )
    # Lotus Notes reply header.
    lotus = "Agree with the plan.\n\nJo Park on 05/12/2001 10:31:04 AM\nTo: Ana\nold text"
    assert strip_email_body(lotus) == "Agree with the plan."
    # Forwarded-by block and an inline From/Sent header block.
    assert strip_email_body("see below\n---------------------- Forwarded by Ana") == "see below"
    assert strip_email_body("thx\nFrom: Kim Lee\nSent: Monday\nold") == "thx"
    # A lone "From:" line in the sender's own text is NOT a header block.
    assert strip_email_body("From: my point of view, yes.") == "From: my point of view, yes."


def test_clean_sender_bodies_removes_repeated_signature_only() -> None:
    sig = "\n\nThanks,\nAna Vale\nSales Desk\n555-0100"
    texts = [f"message number {i} about item {i}{sig}" for i in range(5)] + ["one-off note"]
    out = clean_sender_bodies(texts)
    assert out[:5] == [f"message number {i} about item {i}" for i in range(5)]
    assert out[5] == "one-off note"
    assert clean_sender_bodies(["a\nb", "c\nd"]) == ["a\nb", "c\nd"]  # too few to call it a sig


def test_reply_links_are_kept_for_behavioural_evidence(tmp_path: Path) -> None:
    disc = json.dumps(
        {
            "guild": {"id": "g"},
            "channel": {"id": "c1"},
            "messages": [
                {
                    "id": "10",
                    "timestamp": "2021-01-01T10:00:00+00:00",
                    "content": "first",
                    "author": {"id": "a", "name": "dee"},
                },
                {
                    "id": "11",
                    "timestamp": "2021-01-01T10:01:00+00:00",
                    "content": "reply",
                    "author": {"id": "b", "name": "eli"},
                    "reference": {"messageId": "10"},
                },
            ],
        }
    )
    res = import_discord(disc, source_id="d")
    assert [(m.source_message_id, m.reply_to) for m in res.messages] == [("10", None), ("11", "10")]
    tele = json.dumps(
        {
            "id": 1,
            "messages": [
                {
                    "id": 5,
                    "type": "message",
                    "date": "2021-01-01T10:00:00",
                    "from": "A",
                    "text": "hi",
                },
                {
                    "id": 6,
                    "type": "message",
                    "date": "2021-01-01T10:01:00",
                    "from": "B",
                    "text": "yo",
                    "reply_to_message_id": 5,
                },
            ],
        }
    )
    assert [m.reply_to for m in import_telegram(tele, source_id="t").messages] == [None, "5"]
    raw = (
        "From: b@x.test\nSubject: Re: q\nMessage-ID: <2@x>\nIn-Reply-To: <1@x>\n"
        "Content-Type: text/plain\n\nsure\n"
    )
    p = tmp_path / "r.eml"
    p.write_text(raw)
    (m,) = import_email([p], source_id="m").messages
    assert (m.source_message_id, m.reply_to) == ("<2@x>", "<1@x>")


def _mbox(tmp_path: Path) -> Path:
    msgs = [
        ("Gil Park <gil@example.test>", "Mon, 04 Jan 2021 10:00:00 +0000", "note\n>From dock"),
        ("Hana Ito <hana@example.test>", "Tue, 05 Jan 2021 11:30:00 +0000", "second note"),
        ("Gil Park <gil@example.test>", "Wed, 06 Jan 2021 09:15:00 +0000", "third note"),
    ]
    body = "".join(
        f"From {a.split('<')[1][:-1]} {d}\nFrom: {a}\nTo: list@example.test\nSubject: s\n"
        f"Date: {d}\nMessage-ID: <m{i}@example.test>\n"
        f"Content-Type: text/plain; charset=utf-8\n\n{t}\n\n"
        for i, (a, d, t) in enumerate(msgs)
    )
    p = tmp_path / "list.mbox"
    p.write_text(body)
    return p


def test_email_bytes_matches_path_import(tmp_path: Path) -> None:
    """An in-memory upload parses exactly like the same file on disk (mbox and eml)."""
    p = _mbox(tmp_path)
    by_path = import_email([p], source_id="mail")
    by_bytes = import_email_bytes(p.read_bytes(), is_mbox=True, source_id="mail")
    assert by_bytes == by_path
    assert [m.speaker for m in by_bytes.messages] == [
        "gil@example.test",
        "hana@example.test",
        "gil@example.test",
    ]
    one = tmp_path / "one.eml"
    one.write_bytes(
        b"From: Ivo <ivo@example.test>\nDate: Mon, 04 Jan 2021 10:00:00 +0000\n"
        b"Content-Type: text/plain\n\nshort reply\n"
    )
    assert import_email_bytes(one.read_bytes(), is_mbox=False, source_id="mail") == import_email(
        [one], source_id="mail"
    )


def test_detect_format_from_name_and_head() -> None:
    wa = "31/12/20, 21:41 - Ana Vale: hey\n01/01/21, 9:05 - Ben Ruiz: yes\n"
    assert detect_format_from("chat.txt", wa) == "whatsapp_txt"
    assert detect_format_from("log.txt", "[2024-01-01 10:00:00] ana: hi\n") is None
    assert detect_format_from("server.json", '{"guild": {}, "messages": []}') == "discord_json"
    tg = '{"messages": [], "personal_chat": 1}'
    assert detect_format_from("result.json", tg) == "telegram_json"
    assert detect_format_from("box.MBOX", "") == "email"
    assert detect_format_from("empty.txt", "") is None
