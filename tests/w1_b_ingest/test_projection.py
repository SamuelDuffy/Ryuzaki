"""Import projection (Phase 01): time basis per importer, reply resolution, coverage counts.
All text is synthetic."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from textstyle_core.ingest import ParseResult, RawMessage, parse
from textstyle_core.ingest.importers import (
    import_discord,
    import_email_bytes,
    import_mapped,
    import_telegram,
    import_whatsapp,
)
from textstyle_core.ingest.projection import (
    coverage_counts,
    parse_revision,
    project_events,
    timestamp_of,
)

CASE = "a" * 32
SHA = "b" * 64


def _project(parsed: ParseResult, importer: str = "json") -> list[dict[str, object]]:
    events = project_events(
        parsed,
        case_id=CASE,
        file_id="E1",
        file_sha256=SHA,
        importer=importer,
        revision=parse_revision(importer, None),
    )
    return [e.model_dump(mode="json") for e in events]


def test_time_basis_per_importer() -> None:
    txt = parse(b"[2026-03-01 07:30:00] desk: synthetic line\n", "txt_chat", source_id="s")
    assert [m.time_basis for m in txt.messages] == ["zoneless"]
    chat = json.dumps(
        [
            {"speaker": "a", "content": "x", "timestamp": "2026-03-01T07:30:00+02:00"},
            {"speaker": "a", "content": "x", "timestamp": "2026-03-01T07:30:00"},
            {"speaker": "a", "content": "x", "timestamp": "yesterday"},
            {"speaker": "a", "content": "x"},
        ]
    )
    js = parse(chat.encode(), "json_chat", source_id="s")
    assert [m.time_basis for m in js.messages] == ["offset", "zoneless", "unreadable", None]
    assert js.n_bad_timestamps == 1
    mapped = import_mapped(
        "who,when,body\na,1772352000,x\na,,y\na,soon,z\n",
        {"speaker": "who", "text": "body", "timestamp": "when"},
        source_id="s",
    )
    assert [m.time_basis for m in mapped.messages] == ["epoch", None, "unreadable"]
    assert mapped.n_bad_timestamps == 1
    wa = import_whatsapp("01/03/2026, 07:30 - desk: synthetic line\n", source_id="s")
    assert [m.time_basis for m in wa.messages] == ["zoneless"]
    tg = import_telegram(
        json.dumps(
            {
                "messages": [
                    {
                        "id": 1,
                        "type": "message",
                        "from": "a",
                        "date": "2026-03-01T07:30:00",
                        "text": "x",
                    }
                ]
            }
        ),
        source_id="s",
    )
    assert [m.time_basis for m in tg.messages] == ["zoneless"]
    dc = import_discord(
        json.dumps(
            {
                "messages": [
                    {
                        "id": "1",
                        "timestamp": "2026-03-01T07:30:00+00:00",
                        "content": "x",
                        "author": {"name": "a"},
                    }
                ]
            }
        ),
        source_id="s",
    )
    assert [m.time_basis for m in dc.messages] == ["offset"]
    mail = (
        b"From: a@example.invalid\nDate: Sun, 1 Mar 2026 07:30:00 +0100\nMessage-ID: <1@x>\n\n"
        b"synthetic body line\n"
    )
    em = import_email_bytes(mail, is_mbox=False, source_id="s")
    assert [m.time_basis for m in em.messages] == ["offset"]
    undated = import_email_bytes(
        mail.replace(b"Date: Sun, 1 Mar 2026 07:30:00 +0100\n", b""), is_mbox=False, source_id="s"
    )
    assert [m.time_basis for m in undated.messages] == [None]


def test_time_basis_is_not_part_of_message_equality() -> None:
    a = RawMessage(index=0, speaker="a", text="x", time_basis="offset")
    assert a == RawMessage(index=0, speaker="a", text="x")


def test_timestamp_status() -> None:
    t = datetime(2026, 3, 1, tzinfo=UTC)
    cases = [
        (RawMessage(0, "a", "x", t, time_basis="offset"), ("explicit", None)),
        (RawMessage(0, "a", "x", t, time_basis="epoch"), ("explicit", None)),
        (RawMessage(0, "a", "x", t, time_basis="zoneless"), ("assumed", "zoneless_read_as_utc")),
        (RawMessage(0, "a", "x", t), ("assumed", "basis_not_recorded")),
        (RawMessage(0, "a", "x", None), ("unknown", "absent")),
        (RawMessage(0, "a", "x", None, time_basis="unreadable"), ("unknown", "unreadable")),
    ]
    for raw, (status, reason) in cases:
        ts = timestamp_of(raw)
        assert (ts.status, ts.reason) == (status, reason)


def test_replies_resolve_only_to_a_unique_id_in_the_same_exhibit() -> None:
    msgs = (
        RawMessage(0, "a", "one", source_message_id="1"),
        RawMessage(1, "b", "two", source_message_id="1"),
        RawMessage(2, "a", "three", source_message_id="2", reply_to="1"),
        RawMessage(3, "b", "four", source_message_id="3", reply_to="2"),
        RawMessage(4, "b", "five", source_message_id="4", reply_to="77"),
    )
    events = _project(ParseResult("s", "json_chat", msgs))
    replies = [e["reply"] for e in events]
    assert replies[:2] == [None, None]
    assert replies[2]["status"] == "ambiguous" and replies[2]["n_candidates"] == 2  # type: ignore[index]
    assert replies[3]["status"] == "resolved"  # type: ignore[index]
    assert replies[3]["target"]["row_index"] == 2  # type: ignore[index]
    assert replies[4]["status"] == "target_missing"  # type: ignore[index]


def test_events_carry_no_text_and_keep_excluded_messages() -> None:
    msgs = (
        RawMessage(0, "a", "zqx synthetic words here"),
        RawMessage(1, "a", "<Media omitted>"),
    )
    events = _project(ParseResult("s", "json_chat", msgs))
    assert "zqx" not in json.dumps(events)
    assert [e["text"] for e in events] == [
        {"eligible": True, "exclusion_reason": None},
        {"eligible": False, "exclusion_reason": "media"},
    ]
    assert events[0]["account"] == events[1]["account"]
    cov = {
        c.name: c
        for c in coverage_counts(
            project_events(
                ParseResult("s", "json_chat", msgs),
                case_id=CASE,
                file_id="E1",
                file_sha256=SHA,
                importer="json",
                revision=parse_revision("json", None),
            ),
            [3],
        )
    }
    assert cov["events"].count == 2 and cov["text_excluded"].count == 1
    assert cov["text_excluded"].denominator == 2
    assert cov["timestamp_unknown"].count == 2
    assert cov["source_rows_not_imported"].count == 3


def test_parse_revision_depends_on_importer_and_mapping() -> None:
    assert parse_revision("mapped", "c" * 64) != parse_revision("mapped", "d" * 64)
    assert parse_revision("json", None) != parse_revision("discord", None)
    assert parse_revision("json", None) == parse_revision("json", None)
