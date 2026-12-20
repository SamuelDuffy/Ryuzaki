"""Entity-mention annotation sets and chats (SYNTHETIC ONLY: every name, address and handle is
invented; addresses use the reserved `.example` and `.test` domains). Deterministic: no clock,
no randomness, no network.

    uv run python scripts/make_entities_fixture.py
    # -> tests/fixtures/synthetic_only/entities/

Messages are written below with inline markup `{{type|referent|value}}`, or
`{{type|referent|value|q}}` when the mention is on a quoted line. Types: `email`, `handle`
(what the extractor looks for) and `name` (examiner-marked only). The referent is an invented
id: two mentions with one referent are the same fictional person or account. Malformed
identifiers are written without markup: they are not mentions.

Outputs:
- `annotations-dev.json`: the development set (the extractor was written against it).
- `annotations-heldout.json`: the held-out set, frozen. It covers repeated names for different
  people, one handle in two unrelated namespaces, combining characters and emoji next to
  mentions, malformed identifiers and quoted references. Evaluated by
  `scripts/eval_entities.py` only.
- `E1-dispatch-room-discord.json` and `E2-pilot-dm-telegram.json`: the development messages
  as two chats (their texts are NFC-stable: importers NFC-normalize the parsed view, so the
  dev set's combining mark sits on a letter with no precomposed form) (Discord and Telegram export shapes) for the API tests and the browser spec.
  Message order equals annotation order, so row `i` of a chat is its `i`-th message.

Each annotation records the message text, the namespace (`discord` or `telegram`) and each
mention's half-open code-point span, type, referent and quoted flag.
"""

# ruff: noqa: E501  (the annotated messages are data, one per line)
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures" / "synthetic_only" / "entities"
_MARK = re.compile(r"\{\{(email|handle|name)\|([a-z0-9-]+)\|([^|}]+)(\|q)?\}\}")

COMB_DIAERESIS = "̈"
COMB_ACUTE = "́"

# (namespace, author, marked-up text)
DEV: list[tuple[str, str, str]] = [
    (
        "discord",
        "harbour-desk",
        "Shift handover: write to {{email|r-desk|desk@harbour-ops.example}} for the gate key.",
    ),
    ("discord", "night-watch", "Ask {{handle|r-tidecrew|@tide_crew}} about the lantern pier."),
    ("discord", "harbour-desk", "{{name|r-mara|Mara}} said the crane log is late again."),
    ("discord", "night-watch", "My old address bounced: mara@@harbour-ops.example is wrong."),
    (
        "discord",
        "harbour-desk",
        "> from {{handle|r-pilotline|@pilot_line|q}}: berth four is clear\nnoted, thanks",
    ),
    (
        "discord",
        "night-watch",
        "\U0001f4e7 {{email|r-tides|tides@harbour-ops.example}} has the tables \U0001f642",
    ),
    (
        "discord",
        "harbour-desk",
        "Ping {{handle|r-jane|@jan" + COMB_DIAERESIS + "e_k}} when the tug is back.",
    ),
    ("discord", "night-watch", "Meet at 10 @ the gate, not @9 sharp."),
    (
        "discord",
        "harbour-desk",
        "Copy {{email|r-mara|mara.lind@harbour-ops.example}} and {{handle|r-tidecrew|@tide_crew}} on it.",
    ),
    ("discord", "night-watch", "{{name|r-sam-a|Sam}} from the dredger called twice."),
    ("telegram", "pilot-line", "This is {{handle|r-sam-b|@sam}} on the pilot boat."),
    ("telegram", "harbour-desk", "Got it {{handle|r-sam-b|@sam}}, berth two at nine."),
    (
        "telegram",
        "pilot-line",
        "{{name|r-sam-b|Sam}} here again: the anchorage form is with {{email|r-forms|forms@port-office.test}}.",
    ),
    (
        "telegram",
        "harbour-desk",
        "> {{email|r-forms|forms@port-office.test|q}} replied: signed\nthanks, filing it",
    ),
    ("telegram", "pilot-line", "Not a handle: email@ alone, or @ alone."),
    ("telegram", "harbour-desk", "Tell {{handle|r-kai|@kai.r}}\U0001f44d before the tide turns."),
]

HELDOUT: list[tuple[str, str, str]] = [
    (
        "discord",
        "harbour-desk",
        "Escalate to {{email|r-ops|ops.lead@harbour-ops.example}} if the gate alarm repeats.",
    ),
    ("discord", "night-watch", "{{handle|r-bosun|@bosun_ray}} has the spare radio."),
    ("discord", "harbour-desk", "{{name|r-alex-a|Alex}} on the crane says the hook is fixed."),
    ("discord", "night-watch", "{{name|r-alex-b|Alex}} from the pilot office wants the paperwork."),
    ("discord", "harbour-desk", "Both {{name|r-alex-a|Alex}}es are on shift tonight, confusingly."),
    (
        "discord",
        "night-watch",
        "Write to {{email|r-ops|OPS.LEAD@harbour-ops.example}} with the tally.",
    ),
    (
        "discord",
        "harbour-desk",
        "> {{handle|r-bosun|@bosun_ray|q}} wrote: radio on channel 12\ncopied",
    ),
    (
        "discord",
        "night-watch",
        "> {{email|r-ops|ops.lead@harbour-ops.example|q}} said no overtime\nok",
    ),
    ("discord", "harbour-desk", "\U0001f6a2\U0001f6a2 {{handle|r-tug|@tug_seven}} is alongside."),
    ("discord", "night-watch", "Thanks {{handle|r-ines|@ine" + COMB_ACUTE + "s}}!"),
    (
        "discord",
        "harbour-desk",
        "Ask {{handle|r-noel|@noe" + COMB_DIAERESIS + "l.m}}, he logged it.",
    ),
    (
        "discord",
        "night-watch",
        "Broken: .ops@harbour-ops.example and ops@harbour and ops@@x.example",
    ),
    ("discord", "harbour-desk", "Also broken: ops..lead@harbour-ops.example (two dots)."),
    ("discord", "night-watch", "The quay cam is on 10.0.0.12 @ port 80, nothing else."),
    ("discord", "harbour-desk", "{{handle|r-sam-c|@sam}} is the night porter here."),
    ("discord", "night-watch", "Short tag @x is not anyone."),
    ("discord", "harbour-desk", "Times like @1930 are not handles."),
    ("discord", "night-watch", "\U0001f4e8{{email|r-cargo|cargo@freight.test}}\U0001f4e8"),
    (
        "discord",
        "harbour-desk",
        "Reply to {{email|r-cargo|cargo@freight.test}}, then to {{email|r-ops|ops.lead@harbour-ops.example}}.",
    ),
    ("discord", "night-watch", "Who is {{name|r-jo-a|Jo}}? There are two Jos in the roster."),
    (
        "discord",
        "harbour-desk",
        "{{handle|r-tug|@tug_seven}}: {{handle|r-bosun|@bosun_ray}} needs a line.",
    ),
    ("discord", "night-watch", "end of line {{handle|r-tug|@tug_seven}}."),
    (
        "telegram",
        "pilot-line",
        "This is {{handle|r-sam-d|@sam}} from the pilot launch, not the porter.",
    ),
    ("telegram", "harbour-desk", "Noted {{handle|r-sam-d|@sam}}."),
    ("telegram", "pilot-line", "{{name|r-jo-b|Jo}} signs the pilot forms today."),
    (
        "telegram",
        "harbour-desk",
        "Forms go to {{email|r-forms|forms@port-office.test}}, copy {{email|r-ops|ops.lead@harbour-ops.example}}.",
    ),
    ("telegram", "pilot-line", "> {{handle|r-sam-c|@sam|q}} said the gate is shut\nwhich sam?"),
    (
        "telegram",
        "harbour-desk",
        "Email {{email|r-zoe-b|zoë@port-office.test}} bounced, try {{email|r-zoe|zoe@port-office.test}}.",
    ),
    (
        "telegram",
        "pilot-line",
        "Weekend roster: {{handle|r-kai|@kai.r}}, {{handle|r-tug|@tug_seven}} \U0001f44d\U0001f3fd",
    ),
    (
        "telegram",
        "harbour-desk",
        "Use ({{email|r-pilots|pilots@port-office.test}}) for {{name|r-jo-b|Jo}}.",
    ),
    ("telegram", "pilot-line", "Mail {{email|r-pilots|pilots@port-office.test}}; or call."),
    ("telegram", "harbour-desk", "@@double is not a handle and neither is a@b."),
    (
        "telegram",
        "pilot-line",
        "{{email|r-harbourmaster|hm+night@harbour-ops.example}} wants the tally.",
    ),
    ("telegram", "harbour-desk", "We\u2019re waiting on {{handle|r-mira|@mira_k}}\u2019s reply."),
    ("telegram", "pilot-line", "{{handle|r-ines|@ine" + COMB_ACUTE + "s}} is on the launch too."),
    ("telegram", "harbour-desk", "Late note \U0001f319 nothing to add."),
]


def _parse(ns: str, author: str, marked: str) -> dict[str, Any]:
    text, mentions, pos = "", [], 0
    for m in _MARK.finditer(marked):
        text += marked[pos : m.start()]
        start = len(text)
        text += m.group(3)
        mentions.append(
            {
                "start": start,
                "end": len(text),
                "type": m.group(1),
                "referent": m.group(2),
                "quoted": m.group(4) is not None,
            }
        )
        pos = m.end()
    text += marked[pos:]
    if "{{" in text or "}}" in text:
        raise ValueError("unparsed markup")
    return {"namespace": ns, "author": author, "text": text, "mentions": mentions}


def _set(name: str, rows: list[tuple[str, str, str]]) -> dict[str, Any]:
    msgs = [_parse(*r) for r in rows]
    for i, m in enumerate(msgs):
        m["id"] = f"{name}-{i:02d}"
    return {"synthetic_only": True, "set": name, "messages": msgs}


def _discord(msgs: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "guild": {"id": "guild-entities", "name": "Entity fixture (synthetic)"},
        "channel": {"id": "chan-dispatch-room", "type": "GuildTextChat", "name": "dispatch-room"},
        "messages": [
            {
                "id": str(5001 + i),
                "type": "Default",
                "timestamp": f"2026-04-02T21:{10 + i:02d}:00-04:00",
                "content": m["text"],
                "author": {"id": f"user-{m['author']}", "name": m["author"], "isBot": False},
            }
            for i, m in enumerate(msgs)
        ],
    }


def _telegram(msgs: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "name": "Pilot line DM (synthetic)",
        "type": "personal_chat",
        "id": 4343,
        "messages": [
            {
                "id": 8001 + i,
                "type": "message",
                "date": f"2026-04-03T08:{10 + i:02d}:00",
                "from": m["author"],
                "text": m["text"],
            }
            for i, m in enumerate(msgs)
        ],
    }


def _write(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    dev = _set("dev", DEV)
    _write(OUT / "annotations-dev.json", dev)
    _write(OUT / "annotations-heldout.json", _set("heldout", HELDOUT))
    disc = [m for m in dev["messages"] if m["namespace"] == "discord"]
    tele = [m for m in dev["messages"] if m["namespace"] == "telegram"]
    _write(OUT / "E1-dispatch-room-discord.json", _discord(disc))
    _write(OUT / "E2-pilot-dm-telegram.json", _telegram(tele))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
