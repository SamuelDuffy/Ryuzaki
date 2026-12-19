"""Harbour Dispatch demonstration case (SYNTHETIC ONLY: every account, message and file is
invented; nothing comes from a dataset). Deterministic: seeded, no clock, no network.

    uv run python scripts/make_harbour_demo.py
    # -> tests/fixtures/synthetic_only/harbour_demo/

A four-week case ("Harbour Dispatch demo", 2026-03-02 .. 2026-03-31) that gives every
implemented module something to show. It is separate from the pinned `harbour_dispatch`
fixture (whose SHA-256 values existing tests rely on) and from `harbour_stream`.

Exhibits (one per importer family):
- E1 `E1-ops-room-discord.json`  Discord JSON, group channel "ops-room", explicit UTC offsets
  that follow America/New_York (spring-forward on 2026-03-08), four accounts, native replies:
  resolved, one ambiguous (two messages share a native id) and one whose parent is not in the
  export. Also two zoneless times (assumed), two missing and one unreadable time.
- E2 `E2-pilot-dm-telegram.json`  Telegram JSON, direct chat between two accounts, zoneless
  local times (assumed), native replies.
- E3 `E3-ops-mail.mbox`  email: RFC 2822 dates with offsets (Europe/London, summer time starts
  2026-03-29), one message with no Date header, In-Reply-To resolved and missing.
- E4 `E4-night-watch.txt`  WhatsApp export, zoneless (assumed) times, a system notice and a
  multi-line message. Conversation kind unknown, no native reply ids.
- E5 `E5-gate-log.csv`  mapped CSV (approved mapping in `expected.json`): explicit, assumed,
  missing and unreadable times, a media placeholder.
- E6 `E6-dispatch-stream.json`  Discord JSON, the `harbour_stream` construction (192
  `dispatch-lead` messages of 16 tokens, profile shift after window 14) with explicit
  America/New_York offsets over the DST change, so the style-change scan runs. The result stays
  exploratory.

Text reuse: three invented passages (`PASSAGES`) are posted verbatim or lightly edited in
several exhibits by different accounts; `expected.json` lists where.

`expected.json` holds the ground truth the walkthrough test checks the API against, computed
here from the generated rows (never from the API).
"""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import io
import json
import random
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures" / "synthetic_only" / "harbour_demo"
NY = ZoneInfo("America/New_York")
LONDON = ZoneInfo("Europe/London")

ACCOUNTS = ("harbour-desk", "tide-replies", "quay-watch", "pilot-line")
PASSAGES = {
    "P1": "Dispatch 31: all vessels draft over nine metres hold at the outer anchorage until the "
    "morning tide, fog bank expected by midnight.",
    "P2": "Reminder to every watch: the north quay crane is out of service, route all loading "
    "through gate C and log each pallet by hand.",
    "P3": "Pilot boat Marlow reports the channel buoy at mark four has slipped its mooring and is "
    "drifting toward the breakwater.",
}
# Lightly edited variants (a word swapped, case or punctuation changed).
EDITED = {
    "P2": PASSAGES["P2"].replace("every watch", "each watch").replace("by hand", "by hand."),
    "P3": PASSAGES["P3"].replace("reports", "has reported").replace("Pilot boat", "pilot boat"),
}

SUBJECTS = [
    "berth",
    "crane",
    "tug",
    "pilot",
    "gate",
    "tide",
    "anchorage",
    "buoy",
    "ferry",
    "dredger",
]
OPENERS = [
    "Checked the {a} again this morning and the {b} looks fine",
    "Can someone confirm the {a} schedule before the {b} crew arrives",
    "Logging the {a} readings now, the {b} figures are slightly off",
    "Heads up on the {a}, the {b} team asked for another look",
    "Quick note about the {a} and the {b} paperwork for tomorrow",
    "Still waiting on the {a} report, the {b} side has not replied",
]
ANSWERS = [
    "Understood, I will pass the {a} update to the {b} crew shortly",
    "Thanks, the {a} numbers match what we have for the {b}",
    "Noted, will recheck the {a} after the {b} handover",
    "Agreed, leave the {a} as it is until the {b} is cleared",
]


def _line(rng: random.Random, pool: list[str]) -> str:
    a, b = rng.sample(SUBJECTS, 2)
    return rng.choice(pool).format(a=a, b=b) + f" (ref {rng.randrange(100, 999)})."


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _ny(day: int, hour: int, minute: int) -> datetime:
    """A 2026-03 wall time in New York as an aware datetime (offset follows the DST rules)."""
    return datetime(2026, 3, day, hour, minute, tzinfo=NY)


def _utc_iso(t: datetime) -> str:
    return t.astimezone(UTC).isoformat()


# Weekday activity windows (local hour ranges) so the heatmap has a visible shape.
HOURS = {
    "harbour-desk": (6, 9),
    "tide-replies": (9, 12),
    "pilot-line": (12, 16),
    "quay-watch": (18, 23),
}


def _d1() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """E1 rows (already in source order) and its facts."""
    rng = random.Random("harbour-demo-d1")
    rows: list[dict[str, Any]] = []
    nid = 2000

    def add(account: str, t: datetime | str | None, text: str, reply: str | None = None) -> str:
        nonlocal nid
        nid += 1
        rows.append({"id": str(nid), "who": account, "t": t, "text": text, "reply": reply})
        return str(nid)

    days = [d for d in range(2, 32) if datetime(2026, 3, d).weekday() < 5]
    for day in days:
        for _ in range(2):
            starter, answerer = rng.sample(ACCOUNTS, 2)
            lo, hi = HOURS[starter]
            t0 = _ny(day, rng.randrange(lo, hi), rng.randrange(0, 60))
            first = add(starter, t0, _line(rng, OPENERS))
            add(
                answerer,
                t0 + timedelta(minutes=rng.randrange(1, 25)),
                _line(rng, ANSWERS),
                reply=first,
            )
            if rng.random() < 0.6:
                add(
                    starter,
                    t0 + timedelta(minutes=rng.randrange(26, 50)),
                    _line(rng, ANSWERS),
                )
    # The DST gap: 01:50 EST then 03:05 EDT on 2026-03-08 (the 02:xx wall hour does not exist).
    add("quay-watch", _ny(8, 1, 50), "Night round done at the gate, everything quiet so far.")
    add("harbour-desk", _ny(8, 3, 5), "Clocks went forward, logging the tide gauge again now.")
    # Reuse: P1 verbatim by harbour-desk, P2 verbatim by quay-watch, P3 edited by pilot-line.
    add("harbour-desk", _ny(12, 7, 10), PASSAGES["P1"])
    add("quay-watch", _ny(13, 19, 20), PASSAGES["P2"])
    add("pilot-line", _ny(17, 13, 5), EDITED["P3"])
    # Replies: one to a message outside the export, one to a duplicated native id.
    add(
        "tide-replies",
        _ny(18, 10, 5),
        "Following up on last week's swell report, no change.",
        reply="1999",
    )
    first = add("pilot-line", _ny(19, 12, 30), "Posting the afternoon channel depths for the log.")
    rows.append(
        {
            "id": first,
            "who": "quay-watch",
            "t": _ny(19, 20, 0),
            "text": "Evening depth check posted as well.",
            "reply": None,
        }
    )
    add(
        "harbour-desk",
        _ny(20, 8, 0),
        "Which depth sheet did you mean here, the day or evening one?",
        reply=first,
    )
    # Times that are not explicit: two zoneless, two missing, one unreadable.
    add(
        "harbour-desk",
        "2026-03-23T08:15:00",
        "Local-time entry from the desk terminal, no zone recorded.",
    )
    add(
        "tide-replies",
        "2026-03-23T10:40:00",
        "Second terminal entry, again with no zone on the stamp.",
    )
    add("pilot-line", None, "Entry copied from the paper log, no time was written down.")
    add("quay-watch", None, "Another paper log entry, the time column was left empty.")
    add("quay-watch", "late tuesday evening", "Entry with a handwritten time that cannot be read.")
    return rows, {"channel": "ops-room"}


def _d1_bytes(rows: list[dict[str, Any]]) -> bytes:
    msgs = []
    for r in rows:
        t = r["t"]
        m: dict[str, Any] = {
            "id": r["id"],
            "type": "Reply" if r["reply"] else "Default",
            "timestamp": t.isoformat() if isinstance(t, datetime) else t,
            "content": r["text"],
            "author": {"id": f"user-{r['who']}", "name": r["who"], "isBot": False},
        }
        if r["reply"]:
            m["reference"] = {"messageId": r["reply"]}
        msgs.append(m)
    # A bot notice the importer skips (counted as a source row not imported).
    msgs.insert(
        3,
        {
            "id": "2999",
            "type": "Default",
            "timestamp": "2026-03-02T12:00:00+00:00",
            "content": "Automated notice: berth schedule refreshed.",
            "author": {"id": "user-dock-bot", "name": "dock-bot", "isBot": True},
        },
    )
    doc = {
        "guild": {"id": "guild-harbour-demo", "name": "Harbour Ops demo (synthetic)"},
        "channel": {"id": "chan-ops-room", "type": "GuildTextChat", "name": "ops-room"},
        "messages": msgs,
    }
    return (json.dumps(doc, indent=1, ensure_ascii=False) + "\n").encode()


def _d2() -> tuple[bytes, list[dict[str, Any]]]:
    rng = random.Random("harbour-demo-d2")
    rows: list[dict[str, Any]] = []
    msgs: list[dict[str, Any]] = []
    nid = 7000
    pair = ("pilot-line", "harbour-desk")
    for day in range(9, 21):
        if datetime(2026, 3, day).weekday() >= 5:
            continue
        t = datetime(2026, 3, day, rng.randrange(8, 11), rng.randrange(0, 60))
        for k in range(4):
            who = pair[k % 2]
            nid += 1
            text = _line(rng, OPENERS if k % 2 == 0 else ANSWERS)
            if day == 11 and k == 2:
                text = PASSAGES["P3"]
            m: dict[str, Any] = {
                "id": nid,
                "type": "message",
                "date": t.isoformat(),  # no zone: assumed
                "from": who,
                "text": text,
            }
            if k % 2 == 1:
                m["reply_to_message_id"] = nid - 1
            msgs.append(m)
            rows.append({"who": who, "t": t})
            t += timedelta(minutes=rng.randrange(1, 12))
    doc = {
        "name": "Pilot line DM (synthetic)",
        "type": "personal_chat",
        "id": 4242,
        "messages": msgs,
    }
    return (json.dumps(doc, indent=1, ensure_ascii=False) + "\n").encode(), rows


def _d3() -> tuple[bytes, list[dict[str, Any]]]:
    rng = random.Random("harbour-demo-d3")
    people = {
        "harbour-desk": "desk@harbour-demo.example",
        "pilot-line": "pilots@harbour-demo.example",
        "tide-replies": "tides@harbour-demo.example",
    }
    names = list(people)
    out: list[str] = []
    rows: list[dict[str, Any]] = []
    for i in range(14):
        who = names[i % 3]
        day = 3 + i * 2  # 2026-03-03 .. 2026-03-29
        t = datetime(2026, 3, day, rng.randrange(8, 17), rng.randrange(0, 60), tzinfo=LONDON)
        if i == 13:
            t = datetime(2026, 3, 30, 9, 30, tzinfo=LONDON)  # after the clocks went forward
        body_a = " ".join(_line(rng, OPENERS) for _ in range(2))
        body = body_a + " " + _line(rng, ANSWERS)
        if i == 4:
            body = PASSAGES["P1"] + " Please confirm receipt."
        if i == 8:
            body = EDITED["P2"] + " Thanks."
        head = [
            f"From {people[who]} {t.strftime('%a %b %d %H:%M:%S %Y')}",
            f"From: {who} <{people[who]}>",
            "To: ops@harbour-demo.example",
            f"Subject: {'Re: ' if i % 3 else ''}Ops handover {i // 3}",
            f"Message-ID: <m{i}@harbour-demo.example>",
        ]
        if i != 6:  # one message without a Date header
            head.append(f"Date: {format_datetime(t)}")
        if i % 3 == 1:
            head.append(f"In-Reply-To: <m{i - 1}@harbour-demo.example>")
        if i == 10:
            head[-1] = "In-Reply-To: <gone@harbour-demo.example>"  # parent not in the mbox
        out.append("\n".join(head) + "\n\n" + body + "\n")
        rows.append({"who": people[who], "t": None if i == 6 else t})
    return ("\n".join(out)).encode(), rows


def _d4() -> tuple[bytes, list[dict[str, Any]]]:
    rng = random.Random("harbour-demo-d4")
    lines = ["12/03/2026, 21:00 - Messages and calls are end-to-end encrypted."]
    rows: list[dict[str, Any]] = []
    for day in range(12, 28):
        for k in range(3):
            who = ("quay-watch", "night-gate")[k % 2]
            t = datetime(2026, 3, day, 21 + k, rng.randrange(0, 60))
            text = _line(rng, OPENERS if k % 2 == 0 else ANSWERS)
            if day == 14 and k == 1:
                text = EDITED["P2"]
            if day == 15 and k == 0:
                text = PASSAGES["P2"]
            if day == 16 and k == 2:
                text += "\nSecond line of the same note, carried on below."
            lines.append(f"{t.day:02d}/{t.month:02d}/{t.year}, {t:%H:%M} - {who}: {text}")
            rows.append({"who": who, "t": t})
    return ("\n".join(lines) + "\n").encode(), rows


D5_MAPPING = {
    "speaker": "posted_by",
    "text": "body",
    "timestamp": "posted_at",
    "conversation_id": "thread",
}


def _d5() -> tuple[bytes, list[dict[str, Any]]]:
    rng = random.Random("harbour-demo-d5")
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["posted_by", "posted_at", "thread", "body"])
    rows: list[dict[str, Any]] = []
    people = ["gate-clerk", "quay-watch", "harbour-desk"]
    for i in range(36):
        who = people[i % 3]
        t = datetime(2026, 3, 2 + i % 28, rng.randrange(6, 20), rng.randrange(0, 60), tzinfo=UTC)
        text = _line(rng, OPENERS)
        if i == 6:
            text = PASSAGES["P1"]
        if i == 24:
            text = EDITED["P3"]
        stamp: str
        if i % 12 == 5:
            stamp = ""
        elif i % 12 == 9:
            stamp = "sometime last week"
        elif i % 6 == 2:
            stamp = t.replace(tzinfo=None).isoformat()
        else:
            stamp = t.isoformat()
        if i == 30:
            text = "<Media omitted>"
        w.writerow([who, stamp, f"gate-{i // 9}", text])
        rows.append({"who": who, "stamp": stamp, "t": t})
    return buf.getvalue().encode(), rows


def _stream_module() -> Any:
    spec = importlib.util.spec_from_file_location(
        "make_harbour_stream", ROOT / "scripts" / "make_harbour_stream.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


STREAM_START = datetime(2026, 3, 6, 6, 0, tzinfo=NY)
STREAM_STEP = timedelta(minutes=47)
STREAM_N = 192
STREAM_SHIFT = 120
STREAM_REFERENCE = 64


def _d6() -> tuple[bytes, dict[str, Any]]:
    mod = _stream_module()
    msgs: list[dict[str, Any]] = []
    nid = 9000
    desk: list[str] = []
    media_at = repeat_at = 0
    for i in range(STREAM_N):
        t = STREAM_START.astimezone(UTC) + i * STREAM_STEP
        text = mod.profile_message("A" if i < STREAM_SHIFT else "B", i)
        desk.append(text)
        local = t.astimezone(NY)
        nid += 1
        msgs.append(_dc(nid, "dispatch-lead", local, text))
        if i % 20 == 5:
            nid += 1
            msgs.append(
                _dc(
                    nid,
                    "relay-desk",
                    (t + timedelta(minutes=5)).astimezone(NY),
                    mod.profile_message("B", 1000 + i),
                )
            )
        if i == 30:
            nid += 1
            media_at = len(msgs)
            msgs.append(
                _dc(nid, "dispatch-lead", (t + timedelta(minutes=9)).astimezone(NY), "<attachment>")
            )
        if i == 90:
            nid += 1
            repeat_at = len(msgs)
            msgs.append(
                _dc(nid, "dispatch-lead", (t + timedelta(minutes=11)).astimezone(NY), desk[12])
            )
    doc = {
        "guild": {"id": "guild-harbour-demo", "name": "Harbour Ops demo (synthetic)"},
        "channel": {
            "id": "chan-dispatch-stream",
            "type": "GuildTextChat",
            "name": "dispatch-stream",
        },
        "messages": msgs,
    }
    lead = [m for m in msgs if m["author"]["name"] == "dispatch-lead"]
    facts = {
        "account_label": "dispatch-lead",
        "start": _utc_iso(STREAM_START),
        "reference_end": _utc_iso(STREAM_START + STREAM_REFERENCE * STREAM_STEP),
        "end": _utc_iso(STREAM_START + STREAM_N * STREAM_STEP + timedelta(hours=1)),
        "n_account_messages": len(lead),
        "excluded": {"media": 1, "repeated": 1},
        "n_reference_windows": STREAM_REFERENCE * mod.TOKENS // 128,
        "n_windows": STREAM_N * mod.TOKENS // 128,
        "shift_boundary": STREAM_SHIFT * mod.TOKENS // 128,
        "media_source_row": media_at,
        "repeat_source_row": repeat_at,
    }
    return (json.dumps(doc, indent=1, ensure_ascii=False) + "\n").encode(), facts


def _dc(nid: int, who: str, t: datetime, text: str) -> dict[str, Any]:
    return {
        "id": str(nid),
        "type": "Default",
        "timestamp": t.isoformat(),
        "content": text,
        "author": {"id": f"user-{who}", "name": who, "isBot": False},
    }


def _by_account(rows: list[dict[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for r in rows:
        out[r["who"]] = out.get(r["who"], 0) + 1
    return dict(sorted(out.items()))


README = """# Harbour Dispatch demo (synthetic only)

Generated by `scripts/make_harbour_demo.py`. Every account, message and file is invented.
A four-week demonstration case with six exhibits (Discord, Telegram, mbox, WhatsApp, mapped CSV
and a 192-message style-change stream), DST changes, direct and group chats, resolved,
ambiguous and missing reply parents, and passages reused across exhibits. `expected.json` is the
ground truth the API walkthrough test checks; see docs/demo/harbour-dispatch.md.
"""


def build() -> dict[str, bytes]:
    d1_rows, _ = _d1()
    d1 = _d1_bytes(d1_rows)
    d2, d2_rows = _d2()
    d3, d3_rows = _d3()
    d4, d4_rows = _d4()
    d5, d5_rows = _d5()
    d6, stream = _d6()
    files = {
        "E1-ops-room-discord.json": d1,
        "E2-pilot-dm-telegram.json": d2,
        "E3-ops-mail.mbox": d3,
        "E4-night-watch.txt": d4,
        "E5-gate-log.csv": d5,
        "E6-dispatch-stream.json": d6,
    }
    meta = {
        "E1-ops-room-discord.json": ("E1", "application/json", "discord", None),
        "E2-pilot-dm-telegram.json": ("E2", "application/json", "telegram", None),
        "E3-ops-mail.mbox": ("E3", "application/mbox", "email", None),
        "E4-night-watch.txt": ("E4", "text/plain", "whatsapp", None),
        "E5-gate-log.csv": ("E5", "text/csv", "mapped", D5_MAPPING),
        "E6-dispatch-stream.json": ("E6", "application/json", "discord", None),
    }
    exhibits: dict[str, Any] = {
        fid: {
            "filename": name,
            "media_type": mt,
            "importer": imp,
            "mapping": mp,
            "sha256": _sha(files[name]),
        }
        for name, (fid, mt, imp, mp) in meta.items()
    }
    d1_kept = d1_rows
    d1_dated = [r for r in d1_kept if isinstance(r["t"], datetime)]
    expected = {
        "synthetic_only": True,
        "generator": "scripts/make_harbour_demo.py",
        "case_name": "Harbour Dispatch demo (synthetic)",
        "exhibits": exhibits,
        "d1": {
            "n_events": len(d1_kept),
            "by_account": _by_account(d1_kept),
            "n_explicit": len(d1_dated),
            "n_assumed": 2,
            "n_missing": 2,
            "n_unreadable": 1,
            "replies": _reply_counts(d1_kept),
            "dst_pair_local": ["2026-03-08T01:50:00-05:00", "2026-03-08T03:05:00-04:00"],
            "first_dated_utc": min(_utc_iso(r["t"]) for r in d1_dated),
            "last_dated_utc": max(_utc_iso(r["t"]) for r in d1_dated),
        },
        "d2": {
            "n_events": len(d2_rows),
            "by_account": _by_account(d2_rows),
            "n_replies": len(d2_rows) // 2,
            "kind": "direct",
        },
        "d3": {
            "n_events": len(d3_rows),
            "by_account": _by_account(d3_rows),
            "n_missing_time": sum(1 for r in d3_rows if r["t"] is None),
            "replies": {"resolved": 4, "target_missing": 1},
        },
        "d4": {"n_events": len(d4_rows), "by_account": _by_account(d4_rows)},
        "d5": {
            "n_events": len(d5_rows),
            "by_account": _by_account(d5_rows),
            "n_explicit": sum(1 for r in d5_rows if r["stamp"].endswith("+00:00")),
            "n_assumed": sum(
                1
                for r in d5_rows
                if r["stamp"] and r["stamp"][-1].isdigit() and "+" not in r["stamp"]
            ),
            "n_missing": sum(1 for r in d5_rows if r["stamp"] == ""),
            "n_media": 1,
            "n_unreadable": sum(1 for r in d5_rows if r["stamp"] == "sometime last week"),
        },
        "stream": {"exhibit": "E6", **stream},
        "reuse": {
            "passages": {
                "P1": [
                    ["E1", "harbour-desk", "exact"],
                    ["E3", "pilots@harbour-demo.example", "exact"],
                    ["E5", "gate-clerk", "exact"],
                ],
                "P2": [
                    ["E1", "quay-watch", "exact"],
                    ["E3", "tides@harbour-demo.example", "edited"],
                    ["E4", "quay-watch", "exact"],
                    ["E4", "night-gate", "edited"],
                ],
                "P3": [
                    ["E1", "pilot-line", "edited"],
                    ["E2", "pilot-line", "exact"],
                    ["E5", "gate-clerk", "edited"],
                ],
            },
            "note": "Listed by exhibit and account label; text reuse lands separately.",
        },
        "dst": {
            "us_spring_forward_utc": "2026-03-08T07:00:00+00:00",
            "uk_summer_time_utc": "2026-03-29T01:00:00+00:00",
        },
    }
    files["expected.json"] = (json.dumps(expected, indent=1) + "\n").encode()
    files["README.md"] = README.encode()
    return files


def _reply_counts(rows: list[dict[str, Any]]) -> dict[str, int]:
    n_by_id: dict[str, int] = {}
    for r in rows:
        n_by_id[r["id"]] = n_by_id.get(r["id"], 0) + 1
    out = {"resolved": 0, "ambiguous": 0, "target_missing": 0}
    for r in rows:
        if r["reply"]:
            n = n_by_id.get(r["reply"], 0)
            out["resolved" if n == 1 else "ambiguous" if n else "target_missing"] += 1
    return out


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    files = build()
    for name, data in files.items():
        (OUT / name).write_bytes(data)
    print(f"wrote {len(files)} files to {OUT}")


if __name__ == "__main__":
    main()
