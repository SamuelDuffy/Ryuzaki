"""Representative WhatsApp export import fixture (SYNTHETIC ONLY: every name, number and sentence
is invented). Deterministic: seeded, no clock, no network, no third-party libraries.

    uv run python scripts/make_whatsapp_import.py
    # -> tests/fixtures/synthetic_only/whatsapp_import/

The shape is an Android "Export chat" (without media) of a fictional harbour night-shift group,
six weeks long, with what real exports of that shape carry:

- `WhatsApp Chat with Harbour Night Shift.txt`: `DD/MM/YYYY, HH:MM - Name: text` headers, the
  end-to-end encryption notice and other system notices (no sender), multi-line messages
  (continuation lines, some blank), `<Media omitted>` placeholders, deletion notices, accented
  and emoji text, one name written in decomposed Unicode (NFD, so the parser's NFC view differs
  from the stored bytes), two non-header lines above the first header (as when an export is
  copied out of an e-mail body), one header with an impossible date (31 November) and one header
  cut short mid-line (a damaged header the parser joins to the previous message).
- `PTT-20261121-WA0007.opus`: a voice note handed over beside the export. Its bytes start with
  an Ogg page header and are otherwise seeded noise: no reader exists for it (unsupported).
- `WhatsApp Chat with Dock Office.txt`: a short second export re-saved as Windows-1252, so its
  bytes are not UTF-8 (malformed for the importer).

`expected.json` is the oracle, computed here from what was written (not by any parser): line
classes, message counts, exclusions by reason, the malformed lines and one jump target (a
multi-line message with non-ASCII text) with its exact line range, byte range and digest.
"""

from __future__ import annotations

import hashlib
import json
import random
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures" / "synthetic_only" / "whatsapp_import"
CHAT = "WhatsApp Chat with Harbour Night Shift.txt"
VOICE = "PTT-20261121-WA0007.opus"
LATIN1 = "WhatsApp Chat with Dock Office.txt"
SEED = 20261104
N_MESSAGES = 1500

PEOPLE = ["Ana Ferreira", "Tom Okafor", "Mia Lindqvist", "Raj Patel", "Zoë Hart", "Kofi Mensah"]
LATE = ["Ines Duarte", "Sam Whitlock"]  # added later in the chat
NFD_NAME = "Zoë Hart"  # the same person as "Zoë Hart" (NFC): the stored bytes differ

PLACES = ["berth 4", "berth 7", "the north gate", "crane 2", "the reefer stack", "quay 3"]
THINGS = ["the night log", "the gate tablet", "the radio", "the tally sheet", "the spare keys"]
OPENERS = ["ok", "right", "fine", "noted", "on it", "yep", "sure", "cheers"]
TEMPLATES = [
    "anyone near {p}? need a hand with {t}",
    "{o}, heading to {p} now",
    "{t} is back in the office",
    "who has {t}? cant find it anywhere",
    "truck queue at {p} is long tonight",
    "{o} 👍",
    "pilot boat delayed, {p} will be late",
    "can someone sign {t} before 6",
    "lights at {p} flickering again, reported it",
    "coffee in the hut if anyone wants it ☕",
    "{o}. will check {p} on the next round",
    "reminder: {t} needs a photo at shift end",
    "café van is at {p} until 2",
    "gate camera at {p} froze, rebooted it",
]
MULTI = [
    ["handover for tonight:", "- {t} checked", "- {p} clear", "- seal numbers in the log"],
    ["two things", "", "1. {t} is missing a page", "2. {p} barrier stuck at half"],
    ["{o}, done.", "left {t} on the desk at {p}"],
]
SYSTEM = [
    'Tom Okafor created group "Harbour Night Shift"',
    "Tom Okafor added Ana Ferreira",
    "Tom Okafor added Mia Lindqvist",
    "Tom Okafor added Raj Patel",
    "Tom Okafor added Zoë Hart",
    "Tom Okafor added Kofi Mensah",
]
ENCRYPTION = (
    "Messages and calls are end-to-end encrypted. No one outside of this chat, not even "
    "WhatsApp, can read or listen to them. Tap to learn more."
)
PREAMBLE = ["Forwarded export, see attached.", "Sent from my phone"]


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _when(t: datetime) -> str:
    return f"{t:%d/%m/%Y}, {t:%H:%M}"


def _fill(rng: random.Random, s: str) -> str:
    return s.format(p=rng.choice(PLACES), t=rng.choice(THINGS), o=rng.choice(OPENERS))


def build_chat() -> tuple[bytes, dict[str, Any]]:
    rng = random.Random(SEED)
    lines: list[str] = []
    cls: list[str] = []  # the oracle's class for every written line
    row_of_line: dict[int, int] = {}
    oracle: dict[str, Any] = {
        "system_notice_lines": [],
        "unrecognised_lines": [],
        "unreadable_timestamp": [],
        "damaged_header_lines": [],
        "excluded": {"media": 0, "system": 0},
    }
    n_rows = 0
    first_rows: dict[int, int] = {}  # row -> first line
    target: dict[str, Any] | None = None

    def put(line: str, kind: str) -> int:
        lines.append(line)
        cls.append(kind)
        return len(lines)  # 1-based number

    def message(t: datetime, who: str, body: list[str], when: str | None = None) -> int:
        nonlocal n_rows
        row = n_rows
        n_rows += 1
        first = put(f"{when or _when(t)} - {who}: {body[0]}", "message_start")
        first_rows[row] = first
        row_of_line[first] = row
        for extra in body[1:]:
            row_of_line[put(extra, "continuation")] = row
        return row

    for p in PREAMBLE:
        oracle["unrecognised_lines"].append(put(p, "unrecognised"))
    put("", "blank")
    t = datetime(2026, 11, 4, 21, 58)
    oracle["system_notice_lines"].append(put(f"{_when(t)} - {ENCRYPTION}", "system_notice"))
    for s in SYSTEM:
        t += timedelta(minutes=1)
        oracle["system_notice_lines"].append(put(f"{_when(t)} - {s}", "system_notice"))

    members = list(PEOPLE)
    i = 0
    while i < N_MESSAGES:
        t += timedelta(minutes=rng.choice([1, 1, 2, 3, 5, 8, 13, 21, 40, 95]))
        if t.hour in range(7, 20):  # night shift: jump to the evening
            t = t.replace(hour=20, minute=rng.randrange(0, 60))
        if i == 300:
            for who in LATE:
                t += timedelta(minutes=1)
                line = put(f"{_when(t)} - Tom Okafor added {who}", "system_notice")
                oracle["system_notice_lines"].append(line)
                members.append(who)
        if i == 900:
            t += timedelta(minutes=1)
            line = put(f"{_when(t)} - Raj Patel left", "system_notice")
            oracle["system_notice_lines"].append(line)
            members.remove("Raj Patel")
        who = rng.choice(members)
        if who == "Zoë Hart" and i % 50 == 7:
            who = NFD_NAME
        r = rng.random()
        if i == 777:  # the jump target: multi-line, accented and emoji text
            body = [
                "handover for Zoë and Kofi:",
                "- café van moved to quay 3 ☕",
                "- radio 2 charging",
            ]
            row = message(t, "Mia Lindqvist", body)
            target = {"row_index": row, "line_start": first_rows[row], "n_lines": len(body)}
        elif i == 512:  # 31 November: a header the importer reads with no time
            row = message(t, who, [_fill(rng, rng.choice(TEMPLATES))], when="31/11/2026, 23:10")
            oracle["unreadable_timestamp"].append({"row_index": row, "line": first_rows[row]})
        elif i == 1104:  # a header cut short: the importer joins it to this message
            message(t, who, [_fill(rng, rng.choice(TEMPLATES))])
            line = put(f"{_when(t + timedelta(minutes=2))[:13]}", "continuation")
            row_of_line[line] = n_rows - 1
            oracle["damaged_header_lines"].append(line)
        elif r < 0.05:
            message(t, who, ["<Media omitted>"])
            oracle["excluded"]["media"] += 1
        elif r < 0.07:
            message(t, who, ["This message was deleted"])
            oracle["excluded"]["system"] += 1
        elif r < 0.12:
            body = [_fill(rng, x) for x in rng.choice(MULTI)]
            message(t, who, body)
        else:
            message(t, who, [_fill(rng, rng.choice(TEMPLATES))])
        i += 1

    text = "\n".join(lines) + "\n"
    data = text.encode("utf-8")
    offsets: list[int] = []
    pos = 0
    for written in lines:
        offsets.append(pos)
        pos += len(written.encode("utf-8")) + 1
    assert target is not None
    a = target["line_start"]
    b = a + target["n_lines"] - 1
    byte_start = offsets[a - 1]
    byte_end = offsets[b - 1] + len(lines[b - 1].encode("utf-8"))
    target.update(
        line_end=b,
        byte_start=byte_start,
        byte_end=byte_end,
        sha256=_sha(data[byte_start:byte_end]),
    )
    del target["n_lines"]
    counts = {k: cls.count(k) for k in ("message_start", "continuation", "system_notice")}
    counts.update(unrecognised=cls.count("unrecognised"), blank=cls.count("blank"))
    oracle.update(
        n_source_lines=len(lines),
        n_message_lines=counts["message_start"],
        n_continuation_lines=counts["continuation"],
        n_system_notice_lines=counts["system_notice"],
        n_unrecognised_lines=counts["unrecognised"],
        n_blank_lines=counts["blank"],
        n_messages=n_rows,
        nfd_rows=sorted(
            r
            for ln, r in row_of_line.items()
            if cls[ln - 1] == "message_start" and NFD_NAME in lines[ln - 1]
        ),
        day_order="day_first",
        time_basis="zoneless",
        jump_target=target,
    )
    return data, oracle


def build_voice() -> bytes:
    rng = random.Random(SEED + 1)
    head = b"OggS\x00\x02" + bytes(20)
    return head + bytes(rng.randrange(256) for _ in range(6144 - len(head)))


def build_latin1() -> bytes:
    rows = [
        "02/12/2026, 22:14 - Kofi Mensah: café van at the dock office",
        "02/12/2026, 22:16 - Zoë Hart: ok, on my way",
    ]
    return ("\n".join(rows) + "\n").encode("cp1252")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    chat, oracle = build_chat()
    voice = build_voice()
    latin = build_latin1()
    for name, data in ((CHAT, chat), (VOICE, voice), (LATIN1, latin)):
        (OUT / name).write_bytes(data)
    expected = {
        "synthetic_only": True,
        "generator": "scripts/make_whatsapp_import.py",
        "format": "whatsapp_txt (Android, day-first, without media)",
        "files": {
            CHAT: {"sha256": _sha(chat), "size": len(chat), "outcome": "whatsapp"},
            VOICE: {"sha256": _sha(voice), "size": len(voice), "outcome": "unsupported"},
            LATIN1: {"sha256": _sha(latin), "size": len(latin), "outcome": "failed:not_utf8"},
        },
        "chat": oracle,
    }
    (OUT / "expected.json").write_text(json.dumps(expected, indent=1, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
