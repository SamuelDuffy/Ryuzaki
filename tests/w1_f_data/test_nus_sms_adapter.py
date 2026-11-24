"""NUS SMS adapter on a synthetic XML file (no real SMS text in tests)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from textstyle_eval.datasets.build import make_adapter
from textstyle_eval.datasets.nus_sms import XML_NAME, NusSmsAdapter, parse_time


def _msg(mid: str, src: str, dst: str, text: str, time: str) -> str:
    return (
        f'<message id="{mid}"><text>{text}</text><source><srcNumber>{src}</srcNumber>'
        f"<userProfile><userID>{src}</userID></userProfile></source>"
        f"<destination><destNumber>{dst}</destNumber></destination>"
        f'<messageProfile language="en" time="{time}" type="send"/></message>'
    )


def _corpus(root: Path) -> Path:
    body = "".join(
        [
            _msg("1", "aaa", "x1", "hi there", "2011.03.05 10:20:30"),
            _msg("2", "aaa", "x2", "ok see you", "2011.3.5 9:05"),
            _msg("3", "bbb", "unknown", "running late", "unknown"),
            _msg("3", "bbb", "x1", "same id and sender: true duplicate", "unknown"),
            _msg("3", "ddd", "x1", "same id, other sender: a distinct message", "unknown"),
            _msg("4", "", "x1", "no sender", "unknown"),
            _msg("5", "ccc", "x9", "   ", "unknown"),
        ]
    )
    (root / XML_NAME).write_text(f'<?xml version="1.0"?><smsCorpus>{body}</smsCorpus>')
    return root


def test_parse_time_variants() -> None:
    assert parse_time("2011.03.05 10:20:30") == datetime(2011, 3, 5, 10, 20, 30, tzinfo=UTC)
    assert parse_time("2011.3.5 9:05") == datetime(2011, 3, 5, 9, 5, tzinfo=UTC)
    assert parse_time("2011.03.05 10:20    ") == datetime(2011, 3, 5, 10, 20, tzinfo=UTC)
    assert parse_time("unknown") is None and parse_time(None) is None
    assert parse_time("2011.13.40 10:00") is None


def test_adapter_reads_senders_and_conversations(tmp_path: Path) -> None:
    ad = NusSmsAdapter(_corpus(tmp_path))
    msgs = list(ad._read_raw())
    assert len(msgs) == 4 and len({m.message_id for m in msgs}) == 4
    assert {m.author_id for m in msgs} == {"aaa", "bbb", "ddd"}  # reused id kept for ddd
    a1, a2, b3, _ = msgs
    assert a1.conversation_id and a2.conversation_id and a1.conversation_id != a2.conversation_id
    assert b3.conversation_id is None and b3.timestamp_utc is None
    assert all(m.platform == "sms" for m in msgs)
    warn = " ".join(ad._read_warnings)
    for reason in ("duplicate_id_and_sender", "missing_id_or_sender", "empty_text"):
        assert reason in warn
    assert "running late" not in warn


def test_nus_is_gated(tmp_path: Path) -> None:
    cfg = {"dataset": "nus_sms_corpus", "source": str(_corpus(tmp_path))}
    with pytest.raises(PermissionError):
        make_adapter(cfg, Path("/"))
    cfg["source_rights_decision_id"] = "ok"
    assert isinstance(make_adapter(cfg, Path("/")), NusSmsAdapter)


def test_short_exact_duplicates_kept_when_configured() -> None:
    from textstyle_core.schemas import Message
    from textstyle_eval.datasets.audit import AuditConfig, audit_messages, find_near_duplicate_pairs

    def m(i: int, author: str, text: str) -> Message:
        return Message(message_id=f"m{i:02d}", author_id=author, platform="sms", text=text)

    msgs = [
        m(1, "a", "ok"),
        m(2, "b", "ok"),
        m(3, "a", "this exact long forwarded chain message text"),
        m(4, "b", "this exact long forwarded chain message text"),
    ]

    def run(cfg: AuditConfig) -> int:
        res = audit_messages(msgs, dataset_id="t", author_id_semantics="t", config=cfg)
        return res.audit.n_exact_duplicates

    assert run(AuditConfig(min_messages=1)) == 2  # original behaviour unchanged
    # short "ok" kept, long copy still removed
    assert run(AuditConfig(min_messages=1, exact_dup_min_chars=20)) == 1
    assert ("m01", "m02") not in find_near_duplicate_pairs(
        msgs, AuditConfig(exact_dup_min_chars=20)
    )
    assert ("m03", "m04") in find_near_duplicate_pairs(msgs, AuditConfig(exact_dup_min_chars=20))


def test_short_texts_exempt_from_near_dup_as_well() -> None:
    from textstyle_core.schemas import Message
    from textstyle_eval.datasets.audit import AuditConfig, audit_messages

    msgs = [
        Message(message_id=f"m{i}", author_id=a, platform="sms", text="see you at home")
        for i, a in enumerate("ab")
    ]  # 15 chars: >= 10 shingles but < 20 chars
    res = audit_messages(
        msgs,
        dataset_id="t",
        author_id_semantics="t",
        config=AuditConfig(min_messages=1, exact_dup_min_chars=20),
    )
    assert res.audit.n_exact_duplicates == 0 and res.audit.n_near_duplicates == 0
