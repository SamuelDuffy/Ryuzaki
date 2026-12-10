"""Synthetic demo case for the comparison bench (SYNTHETIC ONLY: every person, message and file
is invented; nothing comes from a dataset).

    uv run python scripts/make_bench_demo.py   # -> tests/fixtures/synthetic_only/bench_demo/

Five invented writers with consistent habits, spread over three real export formats:
- harbour-crew-discord.json  DiscordChatExporter JSON: Bob, Alice, Carl, Dee (+ a bot)
- texts-bob25.txt            WhatsApp text export: bob25 (= Bob's phone) and Jo
- harbour-tips-telegram.json Telegram Desktop JSON: bobby_tides (secretly Bob), nightjar (= Eve, a
                              writer who appears nowhere else) and Fen
Ground truth for demos: bobby_tides is Bob; nightjar is not Bob, Alice, Carl or Dee.
"""

from __future__ import annotations

import json
import random
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "synthetic_only" / "bench_demo"

# Topic-neutral content, so the people differ by HOW they write, not what they talk about.
SUBJ = [
    "the boat",
    "the new jib",
    "saturday",
    "the forecast",
    "the harbour gate",
    "the dinghy",
    "the club bbq",
    "the mooring fee",
    "the engine",
    "my shift",
    "the race",
    "the tide table",
    "the paint job",
    "the ferry",
    "the storage shed",
    "the treasurer",
    "the radio",
    "the trailer",
]
VERB = [
    "is sorted",
    "looks rough",
    "is still broken",
    "went fine",
    "got moved to sunday",
    "costs way more than last year",
    "needs another look",
    "was a nightmare",
    "is done",
    "should be ok",
    "is booked",
    "got cancelled",
    "is running late",
    "is a bit of a mess",
]
EXTRA = [
    "i think",
    "apparently",
    "according to sam",
    "if the wind holds",
    "before 9",
    "after work",
    "this week",
    "again",
    "for once",
    "by the look of it",
    "no idea why",
    "as usual",
    "hopefully",
    "for real",
]
ASK = [
    "anyone free to help",
    "can someone check",
    "who has the keys for",
    "did anyone see",
    "is anyone going to",
    "has anyone heard about",
    "who's bringing",
    "can we sort",
]


def raw(rng: random.Random) -> tuple[str, bool]:
    """A neutral message (plain words) and whether it is a question."""
    if rng.random() < 0.3:
        return f"{rng.choice(ASK)} {rng.choice(SUBJ)} {rng.choice(EXTRA)}", True
    s = f"{rng.choice(SUBJ)} {rng.choice(VERB)}"
    if rng.random() < 0.7:
        s += f" {rng.choice(EXTRA)}"
    if rng.random() < 0.35:
        s += f", {rng.choice(SUBJ)} {rng.choice(VERB)}"
    return s, False


def bob(rng: random.Random) -> str:  # lowercase, no apostrophes, u/ur, "lol"/"tbh", no full stops
    s, q = raw(rng)
    s = re.sub(r"\byou\b", "u", s).replace("who's", "whos").replace("i think", "i reckon")
    s = s.replace(", ", " ")
    tail = rng.choice(["", "", " lol", " tbh", " lol", " 😂", " mate"])
    return s + ("??" if q and rng.random() < 0.6 else "") + tail


def alice(rng: random.Random) -> str:  # careful prose: capitals, full stops, semicolons, British
    s, q = raw(rng)
    s = s.replace("i think", "I think").replace(", ", "; ")
    s = s[0].upper() + s[1:]
    lead = rng.choice(["", "", "Honestly, ", "Just to say, ", "For what it's worth, "])
    if lead:
        s = lead + s[0].lower() + s[1:]
    return s + ("?" if q else ".")


def carl(rng: random.Random) -> str:  # ellipses, CAPS for emphasis, "haha", no commas
    s, q = raw(rng)
    words = s.replace(",", "").split()
    if len(words) > 3 and rng.random() < 0.6:
        k = rng.randrange(len(words))
        words[k] = words[k].upper()
    s = " ".join(words)
    return s.capitalize() + ("...?" if q else rng.choice(["...", "... haha", "..", "... HAHA"]))


def dee(rng: random.Random) -> str:  # short, emoji-heavy, "omg"/"literally", exclamations
    s, q = raw(rng)
    s = " ".join(s.split()[:6])
    pre = rng.choice(["omg ", "", "literally ", "ok so ", ""])
    return pre + s + ("?! " if q else "!! ") + rng.choice(["✨", "🙃", "😭", "💀", "✨✨"])


def eve(rng: random.Random) -> str:  # formal, long, dashes, "Indeed", no contractions
    s, q = raw(rng)
    s = s.replace("i think", "I believe").replace("who's", "who is").replace("way more", "far more")
    s = s[0].upper() + s[1:]
    if rng.random() < 0.5:
        asides = ["which is rather unfortunate", "as previously noted", "in my view", "regrettably"]
        s += f" - {rng.choice(asides)}"
    lead = rng.choice(["", "Indeed, ", "To be clear, ", "Kindly note: "])
    return lead + (s[0].lower() + s[1:] if lead else s) + ("?" if q else ".")


def fen(rng: random.Random) -> str:  # questions, "hey", lowercase with apostrophes kept
    s, _ = raw(rng)
    return rng.choice(["hey ", "hey, ", "", "so "]) + s + rng.choice(["?", " ?", "?"])


def jo(rng: random.Random) -> str:  # family texting: "x", "love", capitals at start
    s, _ = raw(rng)
    return s.capitalize() + rng.choice([" x", " xx", " love x", ". x"])


STYLE = {"Bob": bob, "Alice": alice, "Carl": carl, "Dee": dee, "Eve": eve, "Fen": fen, "Jo": jo}


def stream(
    people: dict[str, tuple[str, int]], seed: int, start: datetime
) -> list[tuple[str, str, datetime]]:
    """Interleaved messages: {shown name: (style key, count)}."""
    rng = random.Random(seed)
    slots = [name for name, (_, n) in people.items() for _ in range(n)]
    rng.shuffle(slots)
    t = start
    out = []
    for name in slots:
        t += timedelta(minutes=rng.randint(2, 400))
        out.append((name, STYLE[people[name][0]](rng), t))
    return out


def discord() -> dict[str, object]:
    ids = {"Bob": "4101", "Alice": "4102", "Carl": "4103", "Dee": "4104", "HarbourBot": "4199"}
    msgs = stream(
        {"Bob": ("Bob", 70), "Alice": ("Alice", 60), "Carl": ("Carl", 55), "Dee": ("Dee", 50)},
        1,
        datetime(2024, 3, 2, 9, tzinfo=UTC),
    )
    out = []
    for i, (name, text, t) in enumerate(msgs):
        out.append(
            {
                "id": str(900000 + i),
                "type": "Default",
                "timestamp": t.isoformat(),
                "content": text,
                "author": {"id": ids[name], "name": name, "nickname": name, "isBot": False},
            }
        )
        if i % 25 == 0:
            out.append(
                {
                    "id": str(990000 + i),
                    "type": "Default",
                    "timestamp": t.isoformat(),
                    "content": "Reminder: club fees due Friday.",
                    "author": {"id": ids["HarbourBot"], "name": "HarbourBot", "isBot": True},
                }
            )
    return {
        "guild": {"id": "77", "name": "Harbour Crew (synthetic)"},
        "channel": {"id": "7701", "name": "general"},
        "messages": out,
    }


def whatsapp() -> str:
    msgs = stream({"bob25": ("Bob", 55), "Jo": ("Jo", 40)}, 2, datetime(2024, 1, 10, 8, tzinfo=UTC))
    return "\n".join(f"{t:%d/%m/%y, %H:%M} - {name}: {text}" for name, text, t in msgs) + "\n"


def telegram() -> dict[str, object]:
    msgs = stream(
        {"bobby_tides": ("Bob", 40), "nightjar": ("Eve", 40), "Fen": ("Fen", 30)},
        3,
        datetime(2024, 5, 1, 7, tzinfo=UTC),
    )
    fid = {"bobby_tides": "user5501", "nightjar": "user5502", "Fen": "user5503"}
    return {
        "name": "Harbour tips (synthetic)",
        "type": "private_supergroup",
        "id": 5500,
        "messages": [
            {
                "id": 1 + i,
                "type": "message",
                "date": t.strftime("%Y-%m-%dT%H:%M:%S"),
                "from": name,
                "from_id": fid[name],
                "text": text,
            }
            for i, (name, text, t) in enumerate(msgs)
        ],
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "harbour-crew-discord.json").write_text(
        json.dumps(discord(), ensure_ascii=False, indent=1)
    )
    (OUT / "texts-bob25.txt").write_text(whatsapp(), encoding="utf-8")
    (OUT / "harbour-tips-telegram.json").write_text(
        json.dumps(telegram(), ensure_ascii=False, indent=1)
    )
    (OUT / "README.md").write_text(
        "# Bench demo (synthetic only)\n\nGenerated by `scripts/make_bench_demo.py`. "
        "Every person and "
        "message is invented. Ground truth: bobby_tides (Telegram) is Bob (Discord) "
        "= bob25 (texts); "
        "nightjar (Telegram) is a different invented writer who appears nowhere else.\n"
    )
    print("wrote", sorted(p.name for p in OUT.iterdir()))


if __name__ == "__main__":
    main()
