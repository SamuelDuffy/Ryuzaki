"""The ER08 synthetic mailbox (tests/fixtures/synthetic_only/accommodation/E1-dyads.mbox).

Fictional accounts at er08.example writing short synthetic harbour notes. Every thread is an
explicit reply chain (In-Reply-To / References), so conversations and reply links are native.

- fen -> pat, windows built: four threads (two in January, two in late April), each a control
  note by cal, pat replying to it and fen replying to pat. Plus three explicit fen -> pat
  replies the rules exclude: a two-message thread (conversation_too_small), a short pat
  message (partner_message_excluded) and a fen reply with a ':'-marked line
  (focal_message_excluded).
- kim -> lee, gap_below_minimum: four matched replies within one week of March.
- ann -> bob, repeated_text: four matched replies across January and May, two of ann's with
  the same text.
- dan -> kim, fewer_than_four_matched_replies: one matched reply.
- Replies to a thread's first message (pat -> cal, lee -> dan, bob -> dan, kim -> lee there)
  have no earlier third-party control: no_matched_reply / no_matched_control.
- One short note (length_out_of_range) and one undated note.

`python -m tests.w1_g_api.accommodation_mailbox` rewrites the fixture; a test checks it is current.
"""

from __future__ import annotations

from datetime import UTC, datetime
from email.utils import format_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests/fixtures/synthetic_only/accommodation/E1-dyads.mbox"
DOMAIN = "er08.example"

WORDS = [
    "tide",
    "berth",
    "crane",
    "tug",
    "ferry",
    "dock",
    "rope",
    "chart",
    "buoy",
    "pier",
    "hull",
    "wharf",
    "quay",
    "pilot",
    "gauge",
    "manifest",
    "cargo",
    "signal",
    "beacon",
    "mooring",
    "anchor",
    "ballast",
    "swell",
    "channel",
    "lantern",
    "hatch",
    "keel",
    "rudder",
]


def _note(seed: int, n: int = 12, end: str = ".") -> str:
    words = [WORDS[(seed * 7 + i * 3) % len(WORDS)] for i in range(n)]
    return "Synthetic note " + " ".join(words) + f" item {seed}{end}"


def _at(month: int, day: int, hour: int = 9) -> datetime:
    return datetime(2026, month, day, hour, 0, tzinfo=UTC)


Msg = tuple[str, str, datetime | None, int | None, str]
"""(message id, sender, time, index of the message replied to in its thread, body)."""


def _threads() -> list[list[Msg]]:
    seed = iter(range(1, 1000))
    t: list[list[Msg]] = []

    def chain(
        name: str, senders: list[str], when: datetime, bodies: list[str] | None = None
    ) -> None:
        msgs: list[Msg] = []
        for i, who in enumerate(senders):
            body = bodies[i] if bodies else _note(next(seed), 10 + (i % 3) * 2)
            at = when.replace(hour=9 + i)
            msgs.append((f"{name}.{i}", who, at, i - 1 if i else None, body))
        t.append(msgs)

    # fen -> pat: built (the end punctuation differs so the window rows differ).
    for name, when, end in (
        ("a1", _at(1, 5), "."),
        ("a2", _at(1, 14), "."),
        ("a3", _at(4, 20), "!"),
        ("a4", _at(4, 28), "!"),
    ):
        chain(
            name,
            ["cal", "pat", "fen"],
            when,
            [_note(next(seed), 12, "."), _note(next(seed), 12, end), _note(next(seed), 12, end)],
        )
    chain("a5", ["pat", "fen"], _at(2, 2))
    chain(
        "a6",
        ["cal", "pat", "fen"],
        _at(2, 9),
        [_note(next(seed)), "Short pat note.", _note(next(seed))],
    )
    chain(
        "a7",
        ["cal", "pat", "fen"],
        _at(2, 16),
        [_note(next(seed)), _note(next(seed)), ": marked line\n" + _note(next(seed))],
    )
    # kim -> lee: four within a week.
    for i, day in enumerate((2, 4, 6, 8)):
        chain(f"b{i + 1}", ["dan", "lee", "kim"], _at(3, day))
    # ann -> bob: repeated text.
    same = _note(500)
    for i, (month, day) in enumerate(((1, 10), (1, 12), (5, 1), (5, 3))):
        bodies = [_note(next(seed)), _note(next(seed)), same if i in (0, 3) else _note(next(seed))]
        chain(f"c{i + 1}", ["dan", "bob", "ann"], _at(month, day), bodies)
    # dan -> kim: one matched reply (kim -> lee there has no earlier control).
    chain("d1", ["lee", "kim", "dan"], _at(3, 20))
    # Message rules.
    t.append([("e1", "dan", _at(6, 1), None, "Too short to use.")])
    t.append([("e2", "cal", None, None, _note(next(seed)))])
    return t


def build() -> bytes:
    out: list[str] = []
    for thread in _threads():
        for mid, who, at, parent, body in thread:
            root = thread[0][0]
            head = [
                f"From {who}@{DOMAIN} Thu Jan  1 00:00:00 2026",
                f"From: {who} <{who}@{DOMAIN}>",
                f"To: crew@{DOMAIN}",
                f"Subject: Synthetic thread {root}",
                f"Message-ID: <{mid}@{DOMAIN}>",
            ]
            if at is not None:
                head.append(f"Date: {format_datetime(at)}")
            # Every message names the thread's first one, so the importer's conversation key
            # (the first References id) is the same for the whole thread.
            head.append(f"References: <{root}@{DOMAIN}>")
            if parent is not None:
                head.append(f"In-Reply-To: <{thread[parent][0]}@{DOMAIN}>")
            out.append("\n".join(head) + "\n\n" + body + "\n")
    return ("\n".join(out)).encode("utf-8")


if __name__ == "__main__":  # pragma: no cover
    FIXTURE.write_bytes(build())
