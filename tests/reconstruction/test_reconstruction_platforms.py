"""Phase 08 identity rules per platform (Discord, Telegram, email; WhatsApp as the control with
no message ids), and the per-platform acceptance invariants on development and held-out
threads: zero false merges, zero fabricated events. Synthetic data only."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence

import pytest
from ryuzaki_core.reconstruction import Reconstruction, read_namespaces, reconstruct
from ryuzaki_eval.simulator.reconstruction import (
    FILES_BY_PLATFORM,
    PLATFORMS,
    build_thread,
    development_threads,
    held_out_threads,
    observe_exports,
    parse_export,
    reconstruct_thread,
    run,
)

GROUNDED = ("discord", "telegram", "email")


def rec_of(platform: str, exports: Mapping[str, bytes]) -> Reconstruction:
    return reconstruct(observe_exports(platform, exports), (), {})


def state_of(platform: str, data: bytes) -> tuple[str, str | None]:
    ns = read_namespaces(platform, parse_export(platform, data, "E1"), data)
    return ns.state, ns.namespace


# -- simulator and acceptance -----------------------------------------------------------------


@pytest.mark.parametrize("platform", PLATFORMS)
def test_exports_are_deterministic_and_carry_no_truth(platform: str) -> None:
    assert build_thread(4, platform=platform).exports == build_thread(4, platform=platform).exports
    assert set(build_thread(4, platform=platform).exports) == set(
        FILES_BY_PLATFORM[platform].values()
    )
    for t in (0, 1):
        for data in build_thread(t, platform=platform).exports.values():
            for token in ("altered", "truth", "source_index", "decoy", "amended_from"):
                assert token not in data.decode()


@pytest.mark.parametrize("split", ["development", "held_out"])
@pytest.mark.parametrize("platform", GROUNDED)
def test_acceptance_invariants(platform: str, split: str) -> None:
    threads = development_threads() if split == "development" else held_out_threads()
    pooled = run(threads, platform)["pooled"]
    # Required by the predeclared rules on every grounded platform: no false merge, no
    # fabricated event, every incompatible shared id exposed as a conflict, every absent reply
    # target left unresolved. The other ratios are measured by scripts/reconstruction_eval.py.
    assert pooled["false_merges"] == 0
    assert pooled["fabricated_events"] == 0
    assert pooled["conflicts_exposed"]["denominator"] > 0
    for rule in ("conflicts_exposed", "unresolved_coverage"):
        assert pooled[rule]["numerator"] == pooled[rule]["denominator"]


@pytest.mark.parametrize("split", ["development", "held_out"])
def test_whatsapp_control_joins_nothing(split: str) -> None:
    threads = list(development_threads() if split == "development" else held_out_threads())
    pooled = run(iter(threads), "whatsapp")["pooled"]
    assert pooled["false_merges"] == 0 and pooled["fabricated_events"] == 0
    for t in threads[:3]:
        rec, _ = reconstruct_thread(t, platform="whatsapp")
        assert all(len(r.occurrences) == 1 and r.kind == "single" for r in rec.records)
        assert rec.possible_duplicates  # the copies are listed, never joined
    th = build_thread(1, platform="whatsapp")
    assert state_of("whatsapp", th.exports["a"]) == ("format_not_supported", None)


def test_telegram_thread_rules() -> None:
    rec, _ = reconstruct_thread(1, platform="telegram")
    assert {"single", "combined", "conflict"} <= {r.kind for r in rec.records}
    # The basic-group export (E4) has the same chat id and reuses ids: it joins nothing.
    assert all(r.exhibits == ("E4",) for r in rec.records if "E4" in r.exhibits)
    # The other supergroup (E3) reuses ids in another namespace: it joins nothing either.
    assert all(r.exhibits == ("E3",) for r in rec.records if "E3" in r.exhibits)
    joined = [r for r in rec.records if r.kind == "combined"]
    assert joined and all(r.namespace and r.namespace.startswith("telegram:chat:") for r in joined)
    # Telegram times carry no zone: read as UTC, so `assumed`, never `explicit`.
    assert all(r.time.status != "explicit" for r in rec.records)
    assert any(r.time.status == "assumed" for r in rec.records)


def test_email_thread_rules() -> None:
    rec, _ = reconstruct_thread(1, platform="email")
    assert {"single", "combined", "conflict"} <= {r.kind for r in rec.records}
    assert all(r.exhibits == ("E3",) for r in rec.records if "E3" in r.exhibits)
    joined = [r for r in rec.records if r.kind == "combined"]
    assert joined and all(r.namespace and r.namespace.startswith("email:thread:<") for r in joined)
    assert any(
        r.reply and r.reply.status == "resolved_across_exhibits"
        for t in development_threads(12)
        for r in reconstruct_thread(t, platform="email")[0].records
    )
    th = build_thread(1, platform="email")
    assert state_of("email", th.exports["a"]) == ("grounded", "email:message-id")


# -- Telegram identity rule -------------------------------------------------------------------


def _tg(
    chat_type: str | None, rows: Sequence[Mapping[str, object]], chat: int | None = 5001
) -> bytes:
    doc: dict[str, object] = {"name": "synthetic", "messages": list(rows)}
    if chat_type is not None:
        doc["type"] = chat_type
    if chat is not None:
        doc["id"] = chat
    return json.dumps(doc).encode()


def _tm(i: int, text: str, reply: int | None = None, **extra: object) -> dict[str, object]:
    row: dict[str, object] = {
        "id": i,
        "type": "message",
        "date": f"2026-01-01T10:{i:02d}:00",
        "from": "acct",
        "from_id": "user1",
        "text": text,
        **extra,
    }
    if reply is not None:
        row["reply_to_message_id"] = reply
    return row


@pytest.mark.parametrize("chat_type", ["private_supergroup", "public_supergroup", "public_channel"])
def test_telegram_chat_scoped_ids_are_grounded(chat_type: str) -> None:
    data = _tg(chat_type, [_tm(1, "a")])
    assert state_of("telegram", data) == ("grounded", "telegram:chat:5001")
    rec = rec_of("telegram", {"E1": data, "E2": data})
    assert [r.kind for r in rec.records] == ["combined"]


@pytest.mark.parametrize(
    "chat_type", ["personal_chat", "private_group", "saved_messages", "bot_chat", None]
)
def test_telegram_ids_numbered_per_account_join_nothing(chat_type: str | None) -> None:
    data = _tg(chat_type, [_tm(1, "a")])
    assert state_of("telegram", data) == ("no_conversation_id", None)
    rec = rec_of("telegram", {"E1": data, "E2": data})
    assert [r.kind for r in rec.records] == ["single", "single"]
    assert len(rec.possible_duplicates) == 1  # equal content stays a question


def test_telegram_without_chat_id_joins_nothing() -> None:
    data = _tg("private_supergroup", [_tm(1, "a")], chat=None)
    assert state_of("telegram", data) == ("no_conversation_id", None)


def test_telegram_reply_to_another_chat_is_never_resolved_here() -> None:
    # Message 2 replies to id 1 of ANOTHER chat (reply_to_peer_id); id 1 here is unrelated.
    e1 = _tg("private_supergroup", [_tm(1, "a"), _tm(2, "b", reply=1, reply_to_peer_id="c99")])
    e2 = _tg("private_supergroup", [_tm(3, "c", reply=1)])
    rec = rec_of("telegram", {"E1": e1, "E2": e2})
    by_id = {r.native_message_id: r for r in rec.records}
    outside = by_id["2"].reply
    assert outside is not None and outside.status == "target_missing"
    assert outside.target_record_id is None and [r.file_id for r in outside.cited] == ["E1"]
    inside = by_id["3"].reply  # the same id without a peer resolves in the chat
    assert inside is not None and inside.status == "resolved_across_exhibits"
    assert rec.counts.n_records == 3


def test_telegram_time_difference_is_a_conflict() -> None:
    e1 = _tg("private_supergroup", [_tm(1, "a")])
    shifted = _tm(1, "a")
    shifted["date"] = "2026-01-01T11:01:00"  # the same message exported in another zone
    rec = rec_of("telegram", {"E1": e1, "E2": _tg("private_supergroup", [shifted])})
    (r,) = rec.records
    assert r.kind == "conflict" and r.time.status == "conflicting"
    assert {c.name: c.result for c in r.checks}["time"] == "differ"


# -- email identity rule ----------------------------------------------------------------------


def _mail(
    mid: str | None,
    text: str,
    *,
    refs: Sequence[str] = (),
    irt: str | None = None,
    subject: str = "plan",
    date: str | None = "Thu, 01 Jan 2026 10:00:00 +0000",
) -> str:
    head = [
        "From acct@synthetic.invalid Thu Jan  1 10:00:00 2026",
        "From: acct@synthetic.invalid",
        "To: other@synthetic.invalid",
        f"Subject: {subject}",
    ]
    if date:
        head.append(f"Date: {date}")
    if mid:
        head.append(f"Message-ID: {mid}")
    if irt:
        head.append(f"In-Reply-To: {irt}")
    if refs:
        head.append("References: " + " ".join(refs))
    head += ["Content-Type: text/plain; charset=utf-8", "", text, ""]
    return "\n".join(head)


def _mbox(*mails: str) -> bytes:
    return "\n".join(mails).encode()


def test_email_joins_by_message_id_inside_its_thread_root() -> None:
    root = _mail("<r@x>", "root text")
    reply = _mail("<m1@x>", "reply text", refs=["<r@x>"], irt="<r@x>")
    e1 = _mbox(root, reply)
    e2 = _mbox(reply, _mail("<m2@x>", "later", refs=["<r@x>", "<m1@x>"], irt="<m1@x>"))
    rec = rec_of("email", {"E1": e1, "E2": e2})
    by_id = {r.native_message_id: r for r in rec.records}
    assert by_id["<m1@x>"].kind == "combined"
    assert by_id["<m1@x>"].namespace == by_id["<r@x>"].namespace == "email:thread:<r@x>"
    later = by_id["<m2@x>"].reply
    assert later is not None and later.status == "resolved_same_exhibit"
    first = by_id["<m1@x>"].reply
    assert first is not None and first.status in ("resolved_same_exhibit",)


def test_email_same_message_id_in_another_thread_is_not_joined() -> None:
    e1 = _mbox(_mail("<m1@x>", "one", refs=["<r1@x>"]))
    e2 = _mbox(_mail("<m1@x>", "two", refs=["<r2@x>"]))
    rec = rec_of("email", {"E1": e1, "E2": e2})
    assert [r.kind for r in rec.records] == ["single", "single"]


def test_email_without_message_id_or_by_subject_joins_nothing() -> None:
    e = _mbox(_mail(None, "same", subject="Status"), _mail(None, "other", subject="Re: status"))
    assert state_of("email", e) == ("no_conversation_id", None)
    rec = rec_of("email", {"E1": e, "E2": e})
    assert all(r.kind == "single" for r in rec.records)
    assert len(rec.possible_duplicates) == 2


def test_email_absent_reply_target_stays_missing() -> None:
    e1 = _mbox(_mail("<m5@x>", "five", refs=["<r@x>", "<m4@x>"], irt="<m4@x>"))
    rec = rec_of("email", {"E1": e1, "E2": e1})
    (r,) = rec.records
    assert r.kind == "combined" and r.reply is not None
    assert r.reply.status == "target_missing" and r.reply.target_record_id is None
    assert rec.counts.n_records == 1


def test_email_altered_body_under_one_message_id_is_a_conflict() -> None:
    e1 = _mbox(_mail("<m1@x>", "first wording"))
    e2 = _mbox(_mail("<m1@x>", "second wording"))
    (r,) = rec_of("email", {"E1": e1, "E2": e2}).records
    assert r.kind == "conflict"
    assert {c.name: c.result for c in r.checks}["payload"] == "differ"


# -- Discord reply scope, and WhatsApp ---------------------------------------------------------


def test_discord_reply_to_another_channel_is_never_resolved_here() -> None:
    def doc(rows: list[dict[str, object]]) -> bytes:
        return json.dumps({"channel": {"id": "c1"}, "messages": rows}).encode()

    def m(i: str, ref: dict[str, str] | None = None) -> dict[str, object]:
        row: dict[str, object] = {
            "id": i,
            "timestamp": "2026-01-01T10:00:00+00:00",
            "content": f"text {i}",
            "author": {"id": "u1", "name": "acct", "isBot": False},
        }
        if ref:
            row["reference"] = ref
        return row

    e1 = doc([m("1"), m("2", {"messageId": "1", "channelId": "c9"})])
    e2 = doc([m("3", {"messageId": "1", "channelId": "c1"})])
    rec = rec_of("discord", {"E1": e1, "E2": e2})
    by_id = {r.native_message_id: r for r in rec.records}
    assert by_id["2"].reply is not None and by_id["2"].reply.status == "target_missing"
    assert by_id["3"].reply is not None
    assert by_id["3"].reply.status == "resolved_across_exhibits"


def test_whatsapp_equal_rows_are_possible_duplicates_only() -> None:
    data = b"03/01/2026, 10:00 - acct: same words\n03/01/2026, 10:05 - acct: more words\n"
    rec = rec_of("whatsapp", {"E1": data, "E2": data})
    assert [r.kind for r in rec.records] == ["single"] * 4
    assert len(rec.possible_duplicates) == 2
    assert all(p.status == "unresolved" for p in rec.possible_duplicates)
