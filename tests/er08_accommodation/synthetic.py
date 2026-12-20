"""Seeded synthetic conversation records for the ER08 parity tests (no dataset text).

The records have the shape of the pilot archive's rows (id, user, root, reply-to, timestamp,
text): a few accounts posting in many short conversations over a year, explicit replies to
earlier messages, and planted cases for every rule (quote-marked lines, short and long texts,
unreadable times, repeated texts, replies to later or same-account messages).
"""

from __future__ import annotations

import hashlib
import json
from random import Random
from typing import Any

SEED = 8082
WORDS = tuple(
    [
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
        "harbour",
        "channel",
    ]
)
USERS = ("u1", "u2", "u3", "u4", "u5")
DAY = 86400.0


def _text(rng: Random, n: int) -> str:
    return " ".join(rng.choice(WORDS) for _ in range(n))


def records(seed: int = SEED, n_threads: int = 240) -> list[dict[str, Any]]:
    rng = Random(seed)
    out: list[dict[str, Any]] = []
    repeated = _text(rng, 12)
    for t in range(n_threads):
        root = f"t{t}"
        start = 1_700_000_000.0 + rng.uniform(0, 365) * DAY
        n = rng.randint(2, 7)
        ids: list[str] = []
        clock = start
        for i in range(n):
            mid = f"{root}.{i}"
            clock += rng.choice((0.0, 60.0, 600.0, 3600.0, 7200.0))
            roll = rng.random()
            if roll < 0.04:
                text = "> quoted line\n" + _text(rng, 10)
            elif roll < 0.07:
                text = _text(rng, rng.randint(3, 7))
            elif roll < 0.09:
                text = _text(rng, 160)
            elif roll < 0.13:
                text = repeated
            else:
                text = _text(rng, rng.randint(8, 40))
            stamp: Any = clock if rng.random() > 0.02 else "not-a-time"
            reply = None
            if ids and rng.random() < 0.8:
                reply = rng.choice(ids[-3:])
            if ids and rng.random() < 0.03:
                reply = f"{root}.{i + 1}"  # a reply to a later message
            out.append(
                {
                    "id": mid,
                    "user": rng.choice(USERS),
                    "root": root,
                    "reply-to": reply,
                    "timestamp": stamp,
                    "text": text,
                }
            )
            ids.append(mid)
    return out


def digest(rows: list[dict[str, Any]]) -> str:
    return hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
