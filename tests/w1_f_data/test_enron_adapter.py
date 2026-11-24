"""Enron adapter on a synthetic maildir (no real Enron text in tests)."""

from __future__ import annotations

from pathlib import Path

import pytest
from textstyle_eval.datasets.build import make_adapter
from textstyle_eval.datasets.enron_email import EnronEmailAdapter, authored_text, thread_id


def _mail(
    mid: str, frm: str, subject: str, body: str, date: str = "Mon, 4 Dec 2000 10:00:00 -0800"
) -> str:
    return (
        f"Message-ID: <{mid}>\nDate: {date}\nFrom: {frm}\nTo: x@example.com\n"
        f"Subject: {subject}\nContent-Type: text/plain; charset=us-ascii\n\n{body}\n"
    )


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("my words\n\n-----Original Message-----\nFrom: a\nquoted", "my words"),
        ("mine\n---------------------- Forwarded by X/HOU on 12/04/2000\nfwd", "mine"),
        ("ok then\n\nFrom: Bob\nSent: Monday\nTo: me\nold", "ok then"),
        ("sure\nJane Doe@ECT on 12/04/2000 10:00 AM\nTo: me\nold", "sure"),
        ("line one\n> quoted line\nline two", "line one\nline two"),
        ("hello\r\nworld", "hello\nworld"),
        ("-----Original Message-----\nonly quote", ""),
    ],
)
def test_authored_text_strips_quotes(body: str, expected: str) -> None:
    assert authored_text(body) == expected


def test_thread_id_normalizes_prefixes() -> None:
    assert thread_id("RE: Fw: Gas Deal ") == thread_id("gas  deal") == "subj:gas deal"
    assert thread_id("") is None and thread_id("Re:") is None


def _maildir(root: Path) -> Path:
    owner = "pat.smith@enron.com"
    files = {
        "smith-p/sent/1.": _mail("a1", owner, "Plan", "first authored note here"),
        "smith-p/sent_items/2.": _mail("a1", owner, "Plan", "first authored note here"),  # dup
        "smith-p/_sent_mail/3.": _mail(
            "a3", owner, "Re: Plan", "reply\n-----Original Message-----\nx"
        ),
        "smith-p/sent/4.": _mail("a4", "assistant@enron.com", "Cal", "sent by someone else"),
        "smith-p/inbox/5.": _mail("a5", "other@enron.com", "Hi", "received mail is ignored"),
        "smith-p/sent/6.": _mail("a6", owner, "Fw: News", "-----Original Message-----\nall quote"),
        "lee-k/sent/1.": _mail("b1", "kim.lee@enron.com", "Plan", "another person writes"),
    }
    for rel, content in files.items():
        p = root / "maildir" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    return root


def test_adapter_reads_only_owner_sent_mail(tmp_path: Path) -> None:
    ad = EnronEmailAdapter(_maildir(tmp_path))
    msgs = list(ad._read_raw())
    by_author = {m.author_id for m in msgs}
    assert by_author == {"smith-p", "lee-k"}
    smith = sorted(m.message_id for m in msgs if m.author_id == "smith-p")
    assert smith == ["<a1>", "<a3>"]  # dup, other-sender, inbox and all-quote mail dropped
    reply = next(m for m in msgs if m.message_id == "<a3>")
    assert reply.text == "reply" and reply.conversation_id == "subj:plan"
    assert reply.platform == "email" and reply.timestamp_utc is not None
    warn = " ".join(ad._read_warnings)
    assert "not_from_owner" in warn and "empty_after_quote_strip" in warn
    assert "authored" not in warn  # counts only, no text


def test_enron_is_gated(tmp_path: Path) -> None:
    cfg = {"dataset": "enron_email", "source": str(_maildir(tmp_path))}
    with pytest.raises(PermissionError):
        make_adapter(cfg, Path("/"))
    cfg["source_rights_decision_id"] = "ok"
    assert isinstance(make_adapter(cfg, Path("/")), EnronEmailAdapter)


def test_repeated_signature_blocks_are_stripped() -> None:
    from textstyle_eval.datasets.enron_email import repeated_suffix_lengths

    sig = "Thanks,\nPat Smith\nVP Trading x123"
    texts = [f"note number {i} about things\n\n{sig}" for i in range(9)] + [
        "one-off message without signature",
        "another one\nPat",
    ]
    cuts = repeated_suffix_lengths(texts)
    assert cuts[:9] == [4] * 9 or cuts[:9] == [3] * 9  # blank line may or may not be included
    for t, c in zip(texts[:9], cuts[:9], strict=True):
        assert "\n".join(t.split("\n")[:-c]).strip().startswith("note number")
    assert cuts[9] == 0 and cuts[10] == 0


def test_signature_needs_minimum_repeats() -> None:
    from textstyle_eval.datasets.enron_email import repeated_suffix_lengths

    texts = ["a\nBest,\nJo", "b\nBest,\nJo", "c\ncheers"]  # only 2 repeats < min count 3
    assert repeated_suffix_lengths(texts) == [0, 0, 0]
