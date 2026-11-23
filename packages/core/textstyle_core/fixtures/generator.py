"""Deterministic synthetic chat generator.

Fictional personas with controllable style traits write on shared topics. All
text is generated from word banks below; no real messages are used anywhere.
Output depends only on the seed (no wall clock, no global RNG).
"""

from __future__ import annotations

import json
import random
import re
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from textstyle_core.schemas import Message

GENERATOR_VERSION = "1"
PLATFORM = "synthetic"
BASE_TIME = datetime(2026, 1, 5, 9, 0, 0, tzinfo=UTC)

Casing = Literal["lower", "sentence", "shouty"]
Terminal = Literal["none", "period", "exclaim", "ellipsis"]

TOPICS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    # topic -> (subjects, predicates)
    "cooking": (
        ("the soup", "that pasta", "my bread dough", "the spice mix", "this curry"),
        (
            "needs more salt",
            "turned out great",
            "took forever to rise",
            "is too spicy",
            "should simmer longer",
            "burned on the bottom",
        ),
    ),
    "hiking": (
        ("the ridge trail", "that summit", "the river crossing", "my new boots", "the map"),
        (
            "was muddy today",
            "has amazing views",
            "is longer than it looks",
            "gave me blisters",
            "needs an early start",
            "was closed for repairs",
        ),
    ),
    "gaming": (
        ("the final boss", "this patch", "the new map", "my team", "that speedrun"),
        (
            "is way too hard",
            "broke the balance",
            "looks really good",
            "kept disconnecting",
            "was super lucky",
            "needs a nerf",
        ),
    ),
    "music": (
        ("the new album", "that drummer", "the concert", "this playlist", "the bass line"),
        (
            "sounds incredible",
            "was too loud",
            "grows on you",
            "is stuck in my head",
            "started late",
            "deserves more plays",
        ),
    ),
    "weather": (
        ("the rain", "this heat", "the forecast", "the wind", "tomorrow"),
        (
            "will not stop",
            "is unbearable",
            "was wrong again",
            "knocked the fence over",
            "looks clear",
            "ruined the picnic",
        ),
    ),
    "work": (
        ("the meeting", "my manager", "the deadline", "this report", "the new tool"),
        (
            "ran over time",
            "moved again",
            "is due friday",
            "keeps crashing",
            "was actually useful",
            "needs another review",
        ),
    ),
    "movies": (
        ("the sequel", "that ending", "the soundtrack", "the lead actor", "this trailer"),
        (
            "was predictable",
            "made me cry",
            "is overrated",
            "carried the whole film",
            "spoils everything",
            "deserves an award",
        ),
    ),
    "pets": (
        ("the cat", "my dog", "the hamster", "the vet", "that parrot"),
        (
            "knocked over a plant",
            "refuses to eat",
            "learned a new trick",
            "was very calm",
            "chewed my shoe",
            "sleeps all day",
        ),
    ),
}

OPENERS = ("honestly", "ok so", "well", "fun fact", "update", "so yeah", "btw", "hmm")
CLOSERS = ("i think", "for real", "no joke", "as usual", "again", "apparently")
ABBREVIATIONS = {
    "you": "u",
    "are": "r",
    "because": "bc",
    "really": "rly",
    "tonight": "tonite",
    "okay": "ok",
    "people": "ppl",
    "probably": "prob",
    "though": "tho",
    "to be honest": "tbh",
}
EMOJI = ("🙂", "😂", "🔥", "👍", "😅", "🙃", "🎉", "😴", "🤔", "❤️")
FILLERS = ("you know", "to be honest", "really", "probably", "though", "okay")

SYLLABLES = ("ka", "ri", "vo", "len", "mo", "sa", "tir", "quo", "zel", "pa", "dru", "ne", "fi")


@dataclass(frozen=True)
class Persona:
    persona_id: str
    display_name: str
    casing: Casing
    terminal: Terminal
    emoji_rate: float
    abbreviation_rate: float
    mean_words: int
    filler_rate: float


def _name(rng: random.Random, used: set[str]) -> str:
    while True:
        first = "".join(rng.choice(SYLLABLES) for _ in range(2)).capitalize()
        last = "".join(rng.choice(SYLLABLES) for _ in range(rng.randint(2, 3))).capitalize()
        name = f"{first} {last}"
        if name not in used:
            used.add(name)
            return name


def make_personas(n: int = 40, seed: int = 0) -> list[Persona]:
    rng = random.Random(f"personas:{seed}")
    used: set[str] = set()
    personas = []
    for i in range(n):
        personas.append(
            Persona(
                persona_id=f"p{i:02d}",
                display_name=_name(rng, used),
                casing=rng.choice(("lower", "sentence", "shouty")),
                terminal=rng.choice(("none", "period", "exclaim", "ellipsis")),
                emoji_rate=round(rng.choice((0.0, 0.1, 0.4, 0.8)), 2),
                abbreviation_rate=round(rng.choice((0.0, 0.3, 0.9)), 2),
                mean_words=rng.choice((4, 8, 14)),
                filler_rate=round(rng.choice((0.0, 0.3, 0.7)), 2),
            )
        )
    return personas


def _apply_casing(text: str, casing: Casing, rng: random.Random) -> str:
    if casing == "lower":
        return text.lower()
    if casing == "sentence":
        return text[:1].upper() + text[1:]
    words = text.split(" ")
    return " ".join(w.upper() if rng.random() < 0.3 else w for w in words)


def _terminal(terminal: Terminal) -> str:
    return {"none": "", "period": ".", "exclaim": "!!", "ellipsis": "..."}[terminal]


def write_message(persona: Persona, topic: str, rng: random.Random) -> str:
    subjects, predicates = TOPICS[topic]
    parts: list[str] = []
    if rng.random() < 0.5:
        parts.append(rng.choice(OPENERS))
    parts.append(f"{rng.choice(subjects)} {rng.choice(predicates)}")
    while len(" ".join(parts).split()) < persona.mean_words + rng.randint(-2, 2):
        if rng.random() < persona.filler_rate:
            parts.append(rng.choice(FILLERS))
        elif rng.random() < 0.5:
            parts.append(f"and {rng.choice(subjects)} {rng.choice(predicates)}")
        else:
            parts.append(rng.choice(CLOSERS))
    text = " ".join(parts)
    for long, short in ABBREVIATIONS.items():
        pattern = rf"\b{re.escape(long)}\b"
        if re.search(pattern, text) and rng.random() < persona.abbreviation_rate:
            text = re.sub(pattern, short, text)
    text = _apply_casing(text, persona.casing, rng) + _terminal(persona.terminal)
    if rng.random() < persona.emoji_rate:
        text += " " + rng.choice(EMOJI) * rng.randint(1, 2)
    return text


def generate_messages(
    personas: list[Persona], seed: int = 0, messages_per_topic: int = 6
) -> list[Message]:
    """Each persona writes `messages_per_topic` messages on every topic.

    Conversations group 4 personas per topic so chats are multi-speaker.
    """
    rng = random.Random(f"messages:{seed}")
    out: list[Message] = []
    for t_idx, topic in enumerate(sorted(TOPICS)):
        for g in range(0, len(personas), 4):
            group = personas[g : g + 4]
            conv_id = f"conv_{topic}_{g // 4:02d}"
            turns = [p for p in group for _ in range(messages_per_topic)]
            rng.shuffle(turns)
            start = BASE_TIME + timedelta(days=t_idx, hours=g // 4)
            for k, persona in enumerate(turns):
                out.append(
                    Message(
                        message_id=f"{conv_id}_m{k:03d}",
                        author_id=persona.persona_id,
                        conversation_id=conv_id,
                        platform=PLATFORM,
                        timestamp_utc=start + timedelta(seconds=37 * k),
                        text=write_message(persona, topic, rng),
                        topic=topic,
                    )
                )
    return out


def _ts(m: Message) -> str:
    assert m.timestamp_utc is not None
    return m.timestamp_utc.strftime("%Y-%m-%d %H:%M:%S")


def chat_txt(lines: list[tuple[str, str, str]], *, crlf: bool = False, bom: bool = False) -> str:
    """Multi-speaker TXT: one `[YYYY-MM-DD HH:MM:SS] Speaker: text` per line."""
    nl = "\r\n" if crlf else "\n"
    body = nl.join(f"[{ts}] {speaker}: {text}" for ts, speaker, text in lines) + nl
    return ("﻿" if bom else "") + body


def chat_json(rows: list[dict[str, str | None]]) -> str:
    """JSON array of {speaker, content, timestamp?, conversation_id?} (outline 06.1)."""
    return json.dumps(rows, ensure_ascii=False, indent=1) + "\n"


def _edge_cases() -> dict[str, str]:
    """Hand-written edge-case files. Expected parse outcomes are in edge_cases/README.md."""
    t = "2026-02-01 10:00:"
    cases: dict[str, str] = {}
    cases["empty.txt"] = ""
    cases["empty.json"] = "[]\n"
    cases["emoji_only.txt"] = chat_txt(
        [
            (f"{t}00", "Kavo Lenri", "😂😂"),
            (f"{t}05", "Kavo Lenri", "🔥"),
            (f"{t}09", "Sami Tirpa", "👍"),
        ]
    )
    cases["quotes_forwards.txt"] = chat_txt(
        [
            (f"{t}00", "Kavo Lenri", "> the soup needs more salt"),
            (f"{t}04", "Kavo Lenri", "agreed lol"),
            (f"{t}08", "Sami Tirpa", "Forwarded message: the forecast was wrong again"),
            (f"{t}12", "Sami Tirpa", "ugh typical"),
        ]
    )
    cases["bot_and_system.txt"] = chat_txt(
        [
            (f"{t}00", "SYSTEM", "Sami Tirpa joined the chat"),
            (f"{t}03", "ReminderBot", "[bot] Reminder: meeting at 3pm"),
            (f"{t}06", "Kavo Lenri", "<Media omitted>"),
            (f"{t}09", "Kavo Lenri", "ok see u there"),
            (f"{t}12", "Sami Tirpa", "This message was deleted"),
        ]
    )
    cases["mixed_language.txt"] = chat_txt(
        [
            (f"{t}00", "Kavo Lenri", "the concert started late"),
            (f"{t}04", "Kavo Lenri", "el concierto fue increible"),
            (f"{t}08", "Kavo Lenri", "le film était trop long"),
            (f"{t}12", "Sami Tirpa", "same tbh"),
        ]
    )
    cases["bom_crlf.txt"] = chat_txt(
        [
            (f"{t}00", "Kavo Lenri", "this line ends with crlf"),
            (f"{t}05", "Sami Tirpa", "and the file starts with a BOM"),
        ],
        crlf=True,
        bom=True,
    )
    cases["near_identical_names.txt"] = chat_txt(
        [
            (f"{t}00", "Rina Vell", "the cat knocked over a plant."),
            (f"{t}04", "Rina VeIl", "LOL my dog chewed my shoe!!"),
            (f"{t}08", "Rina Vell", "The vet was very calm."),
            (f"{t}12", "Rina  Vell", "the hamster sleeps all day."),
        ]
    )
    cases["multiline_and_colons.json"] = chat_json(
        [
            {
                "speaker": "Kavo Lenri",
                "content": "line one\nline two: still me",
                "timestamp": "2026-02-01T10:00:00Z",
                "conversation_id": "edge_json",
            },
            {
                "speaker": "Sami Tirpa",
                "content": "time is 10:30: ok?",
                "timestamp": None,
                "conversation_id": "edge_json",
            },
            {
                "speaker": "Kavo Lenri",
                "content": "   ",
                "timestamp": None,
                "conversation_id": "edge_json",
            },
        ]
    )
    return cases


EDGE_README = """# Edge-case fixtures (hand-written, synthetic)

| file | what a parser must do |
|---|---|
| empty.txt / empty.json | parse to zero messages, no crash |
| emoji_only.txt | keep messages; style features see emoji only |
| quotes_forwards.txt | `> ...` and `Forwarded message:` lines excluded as quote/forward |
| bot_and_system.txt | SYSTEM and `[bot]` lines excluded; `<Media omitted>` excluded as media; `This message was deleted` excluded as system |
| mixed_language.txt | messages kept; language counts show more than one language |
| bom_crlf.txt | BOM stripped, CRLF normalized; first speaker is exactly `Kavo Lenri` |
| near_identical_names.txt | `Rina Vell`, `Rina VeIl` (capital I) and `Rina  Vell` (two spaces) are listed as 3 distinct speakers; never merged automatically |
| multiline_and_colons.json | content keeps its newline and colons; whitespace-only content excluded as empty |
"""


def write_fixtures(out_dir: Path, seed: int = 0) -> None:
    """Write the full fixture set. Byte-identical for the same seed."""
    personas = make_personas(40, seed)
    messages = generate_messages(personas, seed)
    by_id = {p.persona_id: p for p in personas}

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "personas.json").write_text(
        json.dumps([asdict(p) for p in personas], indent=1) + "\n", encoding="utf-8"
    )
    with (out_dir / "messages.jsonl").open("w", encoding="utf-8", newline="\n") as f:
        for m in messages:
            f.write(m.model_dump_json() + "\n")

    chats = out_dir / "chats"
    chats.mkdir(exist_ok=True)
    convs: dict[str, list[Message]] = {}
    for m in messages:
        assert m.conversation_id is not None
        convs.setdefault(m.conversation_id, []).append(m)
    for conv_id, msgs in sorted(convs.items()):
        (chats / f"{conv_id}.txt").write_text(
            chat_txt([(_ts(m), by_id[m.author_id].display_name, m.text) for m in msgs]),
            encoding="utf-8",
            newline="",
        )
        rows: list[dict[str, str | None]] = [
            {
                "speaker": by_id[m.author_id].display_name,
                "content": m.text,
                "timestamp": _ts(m).replace(" ", "T") + "Z",
                "conversation_id": conv_id,
            }
            for m in msgs
        ]
        (chats / f"{conv_id}.json").write_text(chat_json(rows), encoding="utf-8", newline="")

    edge = out_dir / "edge_cases"
    edge.mkdir(exist_ok=True)
    for name, content in _edge_cases().items():
        (edge / name).write_text(content, encoding="utf-8", newline="")
    (edge / "README.md").write_text(EDGE_README, encoding="utf-8")

    (out_dir / "MANIFEST.json").write_text(
        json.dumps(
            {
                "generator_version": GENERATOR_VERSION,
                "seed": seed,
                "n_personas": len(personas),
                "n_messages": len(messages),
                "n_conversations": len(convs),
                "topics": sorted(TOPICS),
                "synthetic_only": True,
            },
            indent=1,
        )
        + "\n",
        encoding="utf-8",
    )
