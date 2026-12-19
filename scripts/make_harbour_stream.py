"""Harbour Dispatch, Phase 04 extension: a longer `harbour-desk` stream (SYNTHETIC ONLY: every
account, message and file is invented; nothing comes from a dataset).

    uv run python scripts/make_harbour_stream.py
    # -> tests/fixtures/synthetic_only/harbour_stream/

E3 `E3-harbour-desk-stream.json` (DiscordChatExporter JSON, explicit UTC offsets) holds 192
`harbour-desk` messages of exactly 16 regex-v1 tokens each, so every 128-token window is exactly
eight messages. Messages 0-119 (windows 0-14) follow deterministic profile A, messages 120-191
(windows 15-23) profile B: the known shift is the boundary after window 14. The first 64
messages (windows 0-7) are the reference interval. The same topic vocabulary is used by both
profiles; only function words, punctuation, casing and emoji differ. Interleaved rows: another
account (`tide-replies`), one media placeholder and one exact repeat of an earlier
`harbour-desk` message (both excluded by the pinned rules), and one bot message the importer
skips. Used together with the Harbour Dispatch E1/E2 exhibits, whose E2 `harbour-desk` label is
another account and stays outside the selected scope.

`profile_message()` is imported by the tests to build other synthetic streams (steady style,
topic-only change, gradual drift).
"""

from __future__ import annotations

import hashlib
import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures" / "synthetic_only" / "harbour_stream"

N_MESSAGES = 192
SHIFT_AT = 120
REFERENCE_MESSAGES = 64
TOKENS = 16
START = datetime(2026, 3, 3, 6, 0, tzinfo=UTC)
STEP = timedelta(minutes=47)

TOPIC_A = [
    "pilot",
    "berth",
    "tug",
    "quay",
    "crane",
    "anchorage",
    "vessel",
    "tide",
    "gauge",
    "swell",
    "breakwater",
    "dredger",
    "mooring",
    "buoy",
    "channel",
    "fog",
    "cable",
    "ferry",
    "slip",
]
TOPIC_B = [
    "invoice",
    "ledger",
    "audit",
    "payroll",
    "budget",
    "meeting",
    "agenda",
    "minutes",
    "contract",
    "tender",
    "supplier",
    "quote",
    "schedule",
    "report",
    "office",
    "printer",
    "desk",
    "folder",
]

# Profile A: lowercase, abbreviations, emoji, no terminal punctuation.
A_FILLERS = ["u", "ur", "lol", "tbh", "gonna", "rn", "pls", "thx", "ok", "yeah"]
A_ENDS = ["\U0001f44d", "\U0001f600", "lol", "rn"]
# Profile B: capitalized, articles and prepositions, commas, semicolons, terminal period.
B_FUNCTION = ["the", "of", "to", "with", "for", "in", "at", "from", "by"]


def _profile_a(rng: random.Random, topic: list[str]) -> list[str]:
    words: list[str] = []
    while len(words) < TOKENS - 1:
        words.append(rng.choice(topic) if rng.random() < 0.55 else rng.choice(A_FILLERS))
    words.append(rng.choice(A_ENDS))
    return words


def _profile_b(rng: random.Random, topic: list[str]) -> list[str]:
    # 16 tokens: 12 words + ',' + ';' + ',' + '.' (each punctuation mark is a token).
    words = []
    for _ in range(12):
        words.append(rng.choice(B_FUNCTION) if rng.random() < 0.45 else rng.choice(topic))
    words[0] = words[0].capitalize()
    return [*words[:4], ",", *words[4:8], ";", *words[8:10], ",", *words[10:], "."]


def _join(tokens: list[str]) -> str:
    out = ""
    for t in tokens:
        out += t if (t in ",;." or not out) else " " + t
    return out


def profile_message(profile: str, seed: int, topic: str = "harbour", mix: float = 0.0) -> str:
    """One deterministic 16-token message. `profile` is "A" or "B"; `mix` (0..1) is the chance
    of drawing profile B instead of A (gradual drift)."""
    rng = random.Random(f"{profile}:{topic}:{seed}")
    words = TOPIC_A if topic == "harbour" else TOPIC_B
    use_b = profile == "B" or (profile == "A" and mix > 0 and rng.random() < mix)
    return _join(_profile_b(rng, words) if use_b else _profile_a(rng, words))


def _iso(t: datetime) -> str:
    return t.isoformat()


def _rows() -> list[dict[str, Any]]:
    """Every exported row in order: (native id, author, time, text, bot)."""
    rows: list[dict[str, Any]] = []
    nid = 5000
    desk: list[str] = []
    for i in range(N_MESSAGES):
        t = START + i * STEP
        text = profile_message("A" if i < SHIFT_AT else "B", i)
        desk.append(text)
        rows.append(
            {"id": str(nid), "author": "harbour-desk", "t": t, "text": text, "bot": False, "k": i}
        )
        nid += 1
        if i % 20 == 5:
            rows.append(
                {
                    "id": str(nid),
                    "author": "tide-replies",
                    "t": t + timedelta(minutes=5),
                    "text": profile_message("B", 1000 + i),
                    "bot": False,
                }
            )
            nid += 1
        if i == 30:
            rows.append(
                {
                    "id": str(nid),
                    "author": "harbour-desk",
                    "t": t + timedelta(minutes=9),
                    "text": "<attachment>",
                    "bot": False,
                }
            )
            nid += 1
        if i == 90:  # exact repeat of message 12, a re-sent dispatch
            rows.append(
                {
                    "id": str(nid),
                    "author": "harbour-desk",
                    "t": t + timedelta(minutes=11),
                    "text": desk[12],
                    "bot": False,
                }
            )
            nid += 1
        if i == 100:
            rows.append(
                {
                    "id": str(nid),
                    "author": "dock-bot",
                    "t": t + timedelta(minutes=3),
                    "text": "Automated notice: berth schedule refreshed.",
                    "bot": True,
                }
            )
            nid += 1
    return rows


def e3_bytes() -> bytes:
    messages = [
        {
            "id": r["id"],
            "type": "Default",
            "timestamp": _iso(r["t"]),
            "content": r["text"],
            "author": {"id": f"user-{r['author']}", "name": r["author"], "isBot": r["bot"]},
        }
        for r in _rows()
    ]
    doc = {
        "guild": {"id": "guild-harbour", "name": "Harbour Ops (synthetic)"},
        "channel": {"id": "chan-desk-stream", "name": "desk-stream"},
        "messages": messages,
    }
    return (json.dumps(doc, indent=1, ensure_ascii=False) + "\n").encode()


README = """# Harbour Dispatch stream (synthetic only)

Generated by `scripts/make_harbour_stream.py`. Every account, message and file is invented.
Phase 04 (style change) extension of the Harbour Dispatch fixture: E3, a 192-message
`harbour-desk` stream with a deterministic profile shift after window 14 (128-token windows of
exactly eight messages), reference interval = windows 0-7. `expected.json` records the shift,
the reference split, the row ordinals of the shift and the expected exclusion counts.
"""


def build() -> dict[str, bytes]:
    files = {"E3-harbour-desk-stream.json": e3_bytes()}
    rows = [r for r in _rows() if not r["bot"]]  # the importer skips bot messages
    profiled = {r["k"]: i for i, r in enumerate(rows) if r.get("k") is not None}
    expected = {
        "synthetic_only": True,
        "generator": "scripts/make_harbour_stream.py",
        "exhibit": {
            "filename": "E3-harbour-desk-stream.json",
            "media_type": "application/json",
            "importer": "discord",
            "sha256": hashlib.sha256(files["E3-harbour-desk-stream.json"]).hexdigest(),
        },
        "account_label": "harbour-desk",
        "start": _iso(START),
        "reference_end": _iso(START + REFERENCE_MESSAGES * STEP),
        "end": _iso(START + N_MESSAGES * STEP + timedelta(hours=1)),
        "n_account_messages": sum(r["author"] == "harbour-desk" for r in rows),
        "excluded": {"media": 1, "repeated": 1},
        "n_reference_windows": REFERENCE_MESSAGES * TOKENS // 128,
        "n_windows": N_MESSAGES * TOKENS // 128,
        "shift_boundary": SHIFT_AT * TOKENS // 128,
        "shift_last_row_before": profiled[SHIFT_AT - 1],
        "shift_first_row_after": profiled[SHIFT_AT],
    }
    files["expected.json"] = (json.dumps(expected, indent=1) + "\n").encode()
    files["README.md"] = README.encode()
    return files


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    files = build()
    for name, data in files.items():
        (OUT / name).write_bytes(data)
    print(f"wrote {len(files)} files to {OUT}")


if __name__ == "__main__":
    main()
