"""Review removed text (F7a): counts and a few examples of what cleaning left out, never logged
or cached.

All text is synthetic.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings

from .conftest import FakeClock, make_chat

MARKER = f"zqxcut{uuid.uuid4().hex}"


def _post(c: TestClient, body: bytes | str, name: str = "chat.txt", **data: str) -> Any:
    raw = body.encode() if isinstance(body, str) else body
    media = "application/mbox" if name.endswith(".mbox") else "text/plain"
    return c.post("/v1/removed-sample", files={"file": (name, raw, media)}, data=data)


def _line(k: int, speaker: str, text: str) -> str:
    return f"[2026-01-01 10:00:{k:02d}] {speaker}: {text}"


def _chat() -> str:
    lines = [
        _line(0, "Alpha Synth", "the soup turned out great"),
        _line(1, "SYSTEM", f"Alpha Synth joined {MARKER}"),
        _line(2, "Helper [bot]", f"reminder posted {MARKER} 1"),
        _line(3, "Helper [bot]", f"reminder posted {MARKER} 2"),
        _line(4, "Alpha Synth", "<Media omitted>"),
        _line(5, "Beta Synth", f"> quoted only {MARKER}"),
        _line(6, "Alpha Synth", f"> an earlier line {MARKER}\nmy own reply here"),
        _line(7, "Beta Synth", "Fwd: synthetic forwarded note"),
        _line(8, "Beta Synth", "This message was deleted"),
        _line(9, "Helper [bot]", f"reminder posted {MARKER} 3"),
    ]
    return "\n".join(lines) + "\n"


def _groups(body: Any) -> dict[str, Any]:
    return {g["reason"]: g for g in body["groups"]}


def test_counts_and_examples_per_reason(client: TestClient) -> None:
    r = _post(client, _chat(), n="2")
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    g = _groups(r.json())
    assert list(g) == ["system", "bot", "quote", "forward", "media", "quoted_lines"]
    assert g["system"]["count"] == 2 and g["system"]["scope"] == "message"
    assert g["bot"]["count"] == 3 and g["bot"]["label"] == "Bot messages"
    # At most n examples, first in file order.
    assert [e["text"] for e in g["bot"]["examples"]] == [
        f"reminder posted {MARKER} 1",
        f"reminder posted {MARKER} 2",
    ]
    assert g["bot"]["examples"][0]["speaker"] == "Helper [bot]"
    assert g["bot"]["examples"][0]["timestamp_utc"].startswith("2026-01-01T10:00:02")
    assert g["media"]["examples"][0]["text"] == "<Media omitted>"
    # Quoted lines cut from a kept message: only the cut part is shown.
    q = g["quoted_lines"]
    assert q["scope"] == "part" and q["count"] == 1
    assert q["examples"][0]["text"] == f"> an earlier line {MARKER}"


def test_spread_takes_examples_across_the_file(client: TestClient) -> None:
    lines = [_line(k, "Helper [bot]", f"reminder posted {MARKER} {k}") for k in range(10)]
    lines.append(_line(10, "Alpha Synth", "a usable line"))
    chat = "\n".join(lines) + "\n"
    first = _groups(_post(client, chat, n="3").json())["bot"]["examples"]
    assert [e["position"] for e in first] == [1, 2, 3]
    spread = _groups(_post(client, chat, n="3", spread="true").json())["bot"]
    # Evenly spaced from the first to the last removed message, in file order.
    assert [e["position"] for e in spread["examples"]] == [1, 5, 10]
    assert spread["count"] == 10
    # One example: the first; no more examples than there are.
    one = _groups(_post(client, chat, n="1", spread="true").json())["bot"]["examples"]
    assert [e["position"] for e in one] == [1]
    few = _groups(_post(client, _chat(), n="5", spread="true").json())["bot"]["examples"]
    assert [e["text"] for e in few] == [f"reminder posted {MARKER} {k}" for k in (1, 2, 3)]


def test_spread_pick_is_even_and_ordered() -> None:
    from textstyle_api.removed_sample import spread_pick

    items = list(range(100))
    assert spread_pick(items, 5) == [0, 25, 50, 74, 99]  # round(24.75)=25, round(74.25)=74
    assert spread_pick(items[:4], 5) == [0, 1, 2, 3]
    picked = spread_pick(items[:7], 5)
    assert picked == sorted(set(picked)) and len(picked) == 5


def test_one_account_only(client: TestClient) -> None:
    g = _groups(_post(client, _chat(), speaker="Beta Synth").json())
    assert set(g) == {"system", "quote", "forward"}
    assert all(e["speaker"] == "Beta Synth" for x in g.values() for e in x["examples"])


def test_nothing_removed(client: TestClient) -> None:
    body = _post(client, make_chat({"Alpha Synth": 4})).json()
    assert body == {"groups": []}


def test_default_cap_and_cutting(client: TestClient) -> None:
    lines = [_line(k, "Helper [bot]", "word " * 200) for k in range(8)]
    lines.append(_line(9, "Alpha Synth", "a usable line"))
    body = _post(client, "\n".join(lines) + "\n").json()
    bot = _groups(body)["bot"]
    assert bot["count"] == 8 and len(bot["examples"]) == 3
    assert len(bot["examples"][0]["text"]) == 500 and bot["examples"][0]["truncated"] is True
    assert _post(client, _chat(), n="6").status_code == 400
    assert _post(client, _chat(), n="0").status_code == 400


def _email(k: int, sender: str, body: str) -> str:
    return (
        f"From {sender} Thu Jan  1 10:00:00 2026\n"
        f"From: Synth <{sender}>\n"
        f"To: other@example.test\n"
        f"Subject: note {k}\n"
        f"Date: Thu, 01 Jan 2026 10:0{k}:00 +0000\n"
        f"Message-ID: <m{k}@example.test>\n"
        "Content-Type: text/plain; charset=utf-8\n\n"
        f"{body}\n\n"
    )


def test_email_cuts_are_reported(client: TestClient) -> None:
    sig = "Alpha Synth\nSynthetic Things Ltd"
    mails = [
        _email(0, "alpha@example.test", f"first own words\n\n{sig}"),
        _email(1, "alpha@example.test", f"second own words\n\n{sig}"),
        _email(
            2,
            "alpha@example.test",
            f"third own words\n\n{sig}\n\nOn Monday Beta wrote:\n> {MARKER} quoted",
        ),
        _email(3, "beta@example.test", f"beta words\n-- \nBeta {MARKER}"),
        _email(
            4,
            "beta@example.test",
            f"see below\n---------- Forwarded message ----------\nforwarded {MARKER}",
        ),
    ]
    r = _post(client, "".join(mails), name="mail.mbox", n="5")
    assert r.status_code == 200, r.text
    g = _groups(r.json())
    assert g["quoted_reply"]["count"] == 1
    assert g["quoted_reply"]["examples"][0]["text"].startswith("On Monday Beta wrote:")
    assert g["quoted_reply"]["examples"][0]["speaker"] == "alpha@example.test"
    assert g["forwarded_part"]["examples"][0]["text"].endswith(f"forwarded {MARKER}")
    # One delimited signature plus three repeated ones.
    sigs = g["signature"]
    assert sigs["count"] == 4 and sigs["scope"] == "part"
    texts = [e["text"] for e in sigs["examples"]]
    assert texts[0] == sig and texts[-1].startswith("-- \nBeta")
    body = _post(client, "".join(mails), name="mail.mbox", speaker="beta@example.test").json()
    assert set(_groups(body)) == {"signature", "forwarded_part"}


def test_skipped_items_counted_for_whole_file_only(client: TestClient) -> None:
    text = (
        "1/2/26, 10:00 - Messages are end-to-end encrypted.\n"
        "1/2/26, 10:01 - Alpha Synth: hello there\n"
        "1/2/26, 10:02 - Beta Synth: hi back\n"
    )
    g = _groups(_post(client, text).json())
    assert g["not_read"]["count"] == 1 and g["not_read"]["has_examples"] is False
    assert g["not_read"]["examples"] == [] and g["not_read"]["scope"] == "item"
    g = _groups(_post(client, text, speaker="Alpha Synth").json())
    assert "not_read" not in g


def test_unknown_account_and_bad_file(client: TestClient) -> None:
    r = _post(client, _chat(), speaker=f"Nobody {MARKER}")
    assert r.status_code == 422 and r.json()["code"] == "speaker_not_found"
    assert MARKER not in r.text
    r = client.post("/v1/removed-sample", files={"file": ("x.pdf", b"x", "application/pdf")})
    assert r.status_code == 415


def test_never_logged_stored_or_audited(
    make_client: Callable[..., TestClient],
    clock: FakeClock,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    audit = AuditLog(clock)
    cases_dir = tmp_path / "store"
    c = make_client(settings=Settings(cases_dir=cases_dir), audit=audit)
    with caplog.at_level(logging.DEBUG):
        r = _post(c, _chat())
        assert r.status_code == 200 and MARKER in r.text
        _post(c, _chat(), speaker="Missing Synth")
    assert MARKER not in caplog.text and "Alpha Synth" not in caplog.text
    assert audit.entries() == []
    assert not cases_dir.exists() or not any(cases_dir.rglob("*"))


def test_mapped_records_file_needs_and_uses_its_mapping(client: TestClient) -> None:
    """A CSV the examiner mapped is read with that mapping, as account-sample does."""
    rows = ["who,body"] + [
        f"Synth A,{'> quoted line' if k % 4 == 0 else f'own words {k}'}" for k in range(24)
    ]
    csv_bytes = ("\n".join(rows) + "\n").encode()
    r = _post(client, csv_bytes, name="records.csv")
    assert r.status_code == 422 and r.json()["code"] == "needs_mapping"
    r = _post(client, csv_bytes, name="records.csv", mapping='{"speaker": "who", "text": "body"}')
    assert r.status_code == 200, r.text
    assert sum(g["count"] for g in r.json()["groups"]) > 0
