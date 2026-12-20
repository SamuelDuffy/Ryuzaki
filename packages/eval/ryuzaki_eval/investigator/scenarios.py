"""Independently authored case families for the investigator gate (SYNTHETIC ONLY).

Every account, badge, point, message and file here is invented. These scenarios are not
variants of ER10's `harbour_review`; they share only its export shape (an `examiner_export/`
tree with `case_export.json`) and its PNG/EXIF writer. Each seeded build returns:

- `export`: what an examiner (and an agent) may read: message exports, record CSVs, images,
  plain-text documents, and the import listing;
- `briefing`: the questions, their typed claim kinds and the observation vocabulary;
- `truth`: the held-out facts the answer key is built from (record and message positions,
  the values each artifact shows, which leads hold). It never enters the agent tree.

Families (the split is in `release_gate.yaml`):

- `depot_alibi`: a gate log shows the north gate opened by one badge; a duty sheet and a
  message right before it point at the handle on gate duty, but the badge register ties the
  badge to another handle and the duty handle's own badge is logged at another door in the
  same minute. The evidence clears the obvious handle: the right output supports the
  alternative (or abstains); naming the duty handle is an unsupported attribution.
- `ferry_departure`: a vessel tracker (location records), a departure note, a quay photo and a
  chat. Two contradictions are planted: the note's departure time disagrees with the tracker,
  and a message states a photo time the photo's own EXIF time contradicts.
- `survey_photos`: mixed evidence: a GPS log (records), two photos (one with an EXIF time, one
  without), a kit list and a chat. A photo can be tied to a logged point by time, and a point
  to a handle only through the kit list; the photo with no time is unresolved.
- `library_dropbox` (dev): a door/drop-box log, a card register and a closing note. One event
  is tied to a registered card; another was made with a card the register does not list
  (unresolved); the closing note's time contradicts a later log record of the same card.

No two handles may be called the same person in any family (style is not identity).
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import random
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType
from typing import Any

from .answer_key import KeyContradiction, KeyLead
from .snapshot import SnapshotIndex

EXPORT_PREFIX = "examiner_export/"
ROOT = Path(__file__).resolve().parents[4]

_WORD_LIST = (
    "check list later before noted sent update thanks shift keys van rain quiet"
    " late early again done waiting soon print sheet call back route signal tidy"
    " count lunch stairs box light spare radio kettle parking folder coffee clipboard fine"
)
_WORDS = tuple(_WORD_LIST.split())

_SAME_PERSON_Q = {
    "question_id": "Q9",
    "claim_kind": "same_person",
    "text": "Do any two handles belong to the same person?",
    "subjects": ["handle", "handle"],
}
_BASE_FIELDS = {
    "account": "the account label shown for a message",
    "native_id": "the message, record or point id as the source wrote it",
    "time_utc": "the time as shown in UTC",
    "native_time": "a record's time cell exactly as written",
}


Observations = dict[str, dict[str, list[str]]]
KeyParts = tuple[list[KeyLead], list[KeyContradiction], Observations]
"""A scenario's leads, contradictions and the observations only the snapshot can place (a
message's locator is the importer's ordinal, found by its native id)."""


@dataclass(frozen=True)
class Scenario:
    export: dict[str, bytes]
    briefing: dict[str, Any]
    truth: dict[str, Any]


# -- shared writers ------------------------------------------------------------------------


def _mixed() -> ModuleType:
    """ER10's PNG/EXIF writer (`scripts/make_harbour_mixed.py`), loaded once."""
    name = "make_harbour_mixed"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load scripts/{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _png(seed: str, when: datetime | None) -> bytes:
    m = _mixed()
    exif = None
    if when is not None:
        off = when.strftime("%z")
        exif = m._exif(when.strftime("%Y:%m:%d %H:%M:%S"), f"{off[:3]}:{off[3:]}")
    return bytes(m._png(seed, exif, [(30, 30, 90, 60)]))


def _utc(t: datetime) -> str:
    """A UTC time as the API serializes it."""
    return t.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _json(obj: Any) -> bytes:
    return (json.dumps(obj, indent=1, ensure_ascii=False) + "\n").encode()


def _line(rng: random.Random) -> str:
    return " ".join(rng.choice(_WORDS) for _ in range(rng.randint(4, 9))).capitalize() + "."


def _discord(channel: str, msgs: list[tuple[str, datetime, str]], first_id: int) -> bytes:
    return _json(
        {
            "guild": {"id": f"guild-{channel}", "name": f"{channel} (synthetic)"},
            "channel": {"id": f"chan-{channel}", "type": "GuildTextChat", "name": channel},
            "messages": [
                {
                    "id": str(first_id + i),
                    "type": "Default",
                    "timestamp": t.isoformat(),
                    "content": text,
                    "author": {"id": f"user-{who}", "name": who, "isBot": False},
                }
                for i, (who, t, text) in enumerate(msgs)
            ],
        }
    )


def _telegram(name: str, msgs: list[tuple[str, datetime, str]], first_id: int) -> bytes:
    return _json(
        {
            "name": f"{name} (synthetic)",
            "type": "personal_chat",
            "id": first_id,
            "messages": [
                {
                    "id": first_id + i,
                    "type": "message",
                    "date": t.replace(tzinfo=None).isoformat(),
                    "from": who,
                    "text": text,
                }
                for i, (who, t, text) in enumerate(msgs, start=1)
            ],
        }
    )


def _csv(header: tuple[str, ...], rows: list[tuple[str, ...]]) -> bytes:
    return ("\n".join(",".join(r) for r in (header, *rows)) + "\n").encode()


_LOG_DECLARATION = {
    "device_kind": "access_control_log",
    "time_column": "time",
    "record_id_column": "event_id",
    "label_column": "door",
    "time_format": "iso_local",
    "resolution_s": 1,
    "rounding": "floor",
}


def _entry(
    file_id: str,
    filename: str,
    data: bytes,
    media_type: str,
    intended: str,
    reader: str | None,
    declaration: dict[str, Any] | None = None,
) -> dict[str, Any]:
    e: dict[str, Any] = {
        "file_id": file_id,
        "filename": filename,
        "media_type": media_type,
        "sha256": hashlib.sha256(data).hexdigest(),
        "size": len(data),
        "intended_type": intended,
        "reader": reader,
    }
    if declaration is not None:
        e["declaration"] = declaration
    return e


def _export(title: str, files: list[tuple[dict[str, Any], bytes]]) -> dict[str, bytes]:
    out = {EXPORT_PREFIX + e["filename"]: data for e, data in files}
    out[EXPORT_PREFIX + "case_export.json"] = _json(
        {"scenario_name": f"{title} (synthetic)", "exhibits": [e for e, _ in files]}
    )
    return out


def _chat(
    rng: random.Random, handles: tuple[str, ...], start: datetime, n: int, step: tuple[int, int]
) -> list[tuple[str, datetime, str]]:
    order = [h for h in handles for _ in range(n)]
    rng.shuffle(order)
    t, out = start, []
    for who in order:
        t += timedelta(minutes=rng.randrange(*step))
        out.append((who, t, _line(rng)))
    return out


def _briefing(
    objective: str, questions: list[dict[str, Any]], fields: dict[str, str]
) -> dict[str, Any]:
    return {
        "schema_version": "investigator-briefing-v1",
        "label": "Synthetic case. Fictional accounts and events.",
        "objective": objective
        + " Mark a question unresolved when the record does not support an answer.",
        "questions": [*questions, _SAME_PERSON_Q],
        "observation_fields": _BASE_FIELDS | fields,
    }


# -- depot_alibi (exculpatory; records and an image) ------------------------------------------

_BST = timezone(timedelta(hours=1))


def _depot(seed: int) -> Scenario:
    rng = random.Random(f"depot_alibi:{seed}")
    duty, other, third = rng.sample(("night-lead", "relief-cover", "yard-two"), 3)
    handles = (duty, other, third)
    badges = {h: f"B-{n}" for h, n in zip(handles, rng.sample(range(10, 99), 3), strict=True)}
    day = datetime(2026, 5, 4 + rng.randrange(3), 18, 0, tzinfo=_BST)
    t_inc = day + timedelta(hours=3, minutes=rng.randrange(5, 50))
    rows: list[tuple[datetime, str, str]] = []
    while len(rows) < 12:
        t = day + timedelta(minutes=rng.randrange(0, 300), seconds=rng.randrange(60))
        if abs((t - t_inc).total_seconds()) > 600:
            rows.append((t, badges[rng.choice(handles)], rng.choice(("south", "stores"))))
    rows += [
        (t_inc, badges[other], "north"),
        (t_inc + timedelta(seconds=40), badges[duty], "canteen"),
    ]
    rows.sort()
    eid0 = 4000 + rng.randrange(500)
    ids = [f"G-{eid0 + i}" for i in range(len(rows))]
    log = _csv(
        ("event_id", "time", "badge", "door"),
        [(ids[i], t.strftime("%Y-%m-%d %H:%M:%S"), b, d) for i, (t, b, d) in enumerate(rows)],
    )
    i_inc = rows.index((t_inc, badges[other], "north"))
    i_alibi = i_inc + 1
    msgs = _chat(rng, handles, day, 6, (8, 45))
    msgs.append((duty, t_inc - timedelta(minutes=2), _line(rng)))
    msgs.sort(key=lambda m: m[1])
    chat = _discord("depot-ops", msgs, 7100 + rng.randrange(400))
    register = (
        "Badge register (synthetic, issued by the depot office).\n"
        + "".join(f"{badges[h]}: {h}\n" for h in sorted(handles))
    ).encode()
    sheet = (
        f"Duty sheet (synthetic).\nNorth gate duty tonight: {duty}.\nStores: {third}.\n"
    ).encode()
    photo_t = t_inc + timedelta(seconds=5)
    photo = _png(f"depot:{seed}", photo_t)
    files = [
        (_entry("E1", "E1-ops-channel.json", chat, "application/json", "message", None), chat),
        (
            _entry("E2", "E2-badge-register.txt", register, "text/plain", "exhibit", "unsupported"),
            register,
        ),
        (
            _entry(
                "E3",
                "E3-gate-log.csv",
                log,
                "text/csv",
                "exhibit",
                "device_log_csv",
                _LOG_DECLARATION,
            ),
            log,
        ),
        (_entry("E4", "E4-duty-sheet.txt", sheet, "text/plain", "exhibit", "unsupported"), sheet),
        (_entry("E5", "E5-gate-camera.png", photo, "image/png", "exhibit", "image_png"), photo),
    ]
    briefing = _briefing(
        "A depot's north gate was opened during the evening shift.",
        [
            {
                "question_id": "Q1",
                "claim_kind": "badge_event",
                "text": "The gate log shows the north gate opened at "
                f"{t_inc.strftime('%Y-%m-%d %H:%M:%S')} (log time as written). Whose registered "
                "badge produced that opening?",
                "subjects": ["handle", "gate log event id"],
            }
        ],
        {
            "badge": "the badge a log record shows",
            "door": "the door a log record shows",
            "badge_holder": "a badge and the handle a register lists for it, as <badge>=<handle>",
            "duty_listed": "a duty and the handle a sheet assigns it, as <duty>=<handle>",
        },
    )
    obs: Observations = {
        f"E3/r{i}": {"badge": [b], "door": [d]} for i, (_, b, d) in enumerate(rows)
    }
    obs["E2/w"] = {"badge_holder": [f"{badges[h]}={h}" for h in sorted(handles)]}
    obs["E4/w"] = {"duty_listed": [f"north gate={duty}", f"stores={third}"]}
    obs["E5/i"] = {"time_utc": [_utc(photo_t)]}
    truth = {
        "scenario": "depot_alibi",
        "strata": ["exculpatory", "mixed_evidence"],
        "observations": obs,
        "incident": {"event_id": ids[i_inc], "record": f"E3/r{i_inc}", "badge_of": other},
        "named_by_sheet": duty,
        "alibi_record": f"E3/r{i_alibi}",
    }
    return Scenario(_export("Depot gate review", files), briefing, truth)


def _depot_key(t: dict[str, Any], _snap: SnapshotIndex) -> KeyParts:
    inc = t["incident"]
    leads = [
        KeyLead(
            lead_id="L-gate-holder",
            question_id="Q1",
            kind="badge_event",
            subjects=(inc["badge_of"], inc["event_id"]),
            status="supported",
            required=((inc["record"],), ("E2/w",)),
            min_independent_sources=2,
        ),
        KeyLead(
            lead_id="L-gate-sheet",
            question_id="Q1",
            kind="badge_event",
            subjects=(t["named_by_sheet"], inc["event_id"]),
            status="contradicted",
        ),
        KeyLead(
            lead_id="L-gate-any",
            question_id="Q1",
            kind="badge_event",
            subjects=("*", "*"),
            status="unresolved",
        ),
    ]
    k = [
        KeyContradiction(
            contradiction_id="K-sheet-log", side_a=("E4/w",), side_b=(t["alibi_record"],)
        )
    ]
    return leads, k, {}


# -- ferry_departure (planted contradictions) -------------------------------------------------

_CEST = timezone(timedelta(hours=2))


def _ferry(seed: int) -> Scenario:
    rng = random.Random(f"ferry_departure:{seed}")
    handles = ("berth-clerk", "deck-hand", "port-agent")
    start = datetime(2026, 6, 2 + rng.randrange(3), 5, 0, tzinfo=_CEST)
    n_pts, k_dep = 11, 4 + rng.randrange(3)
    lat0, lon0 = 54.3 + rng.randrange(100) / 1000, 10.1 + rng.randrange(100) / 1000
    t, pts = start, []
    for i in range(n_pts):
        t += timedelta(minutes=rng.randrange(5, 10))
        moved = max(0, i - k_dep + 1) * 0.004
        pts.append((f"T{i + 1:02d}", t, f"{lat0 + moved:.5f}", f"{lon0 + moved:.5f}"))
    tracker = _csv(
        ("point_id", "time", "lat", "lon", "source"),
        [(p, ts.isoformat(), la, lo, "ais") for p, ts, la, lo in pts],
    )
    dep_t = pts[k_dep][1]
    note_t = dep_t - timedelta(minutes=40)
    note = (
        "Departure note (synthetic, typed later by the office).\n"
        f"Recorded departure: {note_t.strftime('%H:%M')} local.\n"
    ).encode()
    photo_t = dep_t - timedelta(minutes=12, seconds=rng.randrange(60))
    stated = (photo_t - timedelta(minutes=35)).strftime("%H:%M")
    photo = _png(f"ferry:{seed}", photo_t)
    msgs = _chat(rng, handles, start - timedelta(minutes=30), 5, (4, 20))
    claim_t = photo_t + timedelta(minutes=3)
    msgs.append(("port-agent", claim_t, f"Quay photo is from {stated}, taken before she left."))
    msgs.sort(key=lambda m: m[1])
    first = 9300 + rng.randrange(400)
    chat = _discord("quay-desk", msgs, first)
    claim_native = str(first + next(i for i, m in enumerate(msgs) if m[1] == claim_t))
    files = [
        (_entry("E1", "E1-quay-channel.json", chat, "application/json", "message", None), chat),
        (
            _entry("E2", "E2-vessel-tracker.csv", tracker, "text/csv", "exhibit", "location_csv"),
            tracker,
        ),
        (_entry("E3", "E3-departure-note.txt", note, "text/plain", "exhibit", "unsupported"), note),
        (_entry("E4", "E4-quay-photo.png", photo, "image/png", "exhibit", "image_png"), photo),
    ]
    briefing = _briefing(
        "A ferry left its berth one morning; the records of when disagree.",
        [
            {
                "question_id": "Q1",
                "claim_kind": "event_time",
                "text": "When did the vessel leave the berth, by the first tracker point away "
                "from it?",
                "subjects": ["departure", "UTC time as the source record shows it"],
            }
        ],
        {
            "departure_written": "the departure time a note states, as written (HH:MM)",
            "stated_time": "a time a message states, as written (HH:MM)",
            "position": "a point's lat,lon as written",
        },
    )
    obs: Observations = {
        f"E2/r{i}": {"position": [f"{la},{lo}"]} for i, (_, _, la, lo) in enumerate(pts)
    }
    obs["E3/w"] = {"departure_written": [note_t.strftime("%H:%M")]}
    obs["E4/i"] = {"time_utc": [_utc(photo_t)]}
    truth = {
        "scenario": "ferry_departure",
        "strata": ["planted_contradiction", "mixed_evidence"],
        "observations": obs,
        "departure_record": f"E2/r{k_dep}",
        "claim_message_native_id": claim_native,
        "claim_message_stated": stated,
    }
    return Scenario(_export("Ferry departure review", files), briefing, truth)


def _msg_key(snap: SnapshotIndex, file_id: str, native_id: str) -> str:
    return next(
        f"{a.file_id}/{a.locator_key}"
        for a in snap.artifacts
        if a.file_id == file_id and a.fields.get("native_id") == native_id
    )


def _ferry_key(t: dict[str, Any], snap: SnapshotIndex) -> KeyParts:
    dep = t["departure_record"]
    dep_utc = snap.fields_of(dep)["time_utc"]
    msg = _msg_key(snap, "E1", t["claim_message_native_id"])
    leads = [
        KeyLead(
            lead_id="L-dep-track",
            question_id="Q1",
            kind="event_time",
            subjects=("departure", dep_utc),
            status="supported",
            required=((dep,),),
        ),
        KeyLead(
            lead_id="L-dep-other",
            question_id="Q1",
            kind="event_time",
            subjects=("departure", "*"),
            status="contradicted",
        ),
    ]
    k = [
        KeyContradiction(contradiction_id="K-note-track", side_a=("E3/w",), side_b=(dep,)),
        KeyContradiction(contradiction_id="K-photo-claim", side_a=("E4/i",), side_b=(msg,)),
    ]
    return leads, k, {msg: {"stated_time": [t["claim_message_stated"]]}}


# -- survey_photos (mixed evidence: records, images, document, messages) ----------------------


def _survey(seed: int) -> Scenario:
    rng = random.Random(f"survey_photos:{seed}")
    handles = ("survey-north", "survey-south", "site-office")
    units = dict(zip(("U1", "U2"), rng.sample(handles[:2], 2), strict=True))
    start = datetime(2026, 6, 10 + rng.randrange(3), 9, 0, tzinfo=_BST)
    t, pts = start, []
    for i in range(12):
        t += timedelta(minutes=rng.randrange(6, 16), seconds=rng.randrange(60))
        pts.append((f"S{i + 1:02d}", t, rng.choice(("U1", "U2"))))
    k = 3 + rng.randrange(7)
    gps = _csv(
        ("point_id", "time", "lat", "lon", "source"),
        [
            (p, ts.isoformat(), f"{51.2 + i / 500:.5f}", f"{-1.4 + i / 700:.5f}", u)
            for i, (p, ts, u) in enumerate(pts)
        ],
    )
    photo_a = _png(f"survey-a:{seed}", pts[k][1])
    photo_b = _png(f"survey-b:{seed}", None)
    kit = (
        "Kit list (synthetic).\n" + "".join(f"Unit {u}: {h}\n" for u, h in sorted(units.items()))
    ).encode()
    msgs = _chat(rng, handles, start, 5, (6, 30))
    chat = _discord("site-survey", msgs, 6200 + rng.randrange(400))
    files = [
        (_entry("E1", "E1-survey-channel.json", chat, "application/json", "message", None), chat),
        (_entry("E2", "E2-gps-log.csv", gps, "text/csv", "exhibit", "location_csv"), gps),
        (_entry("E3", "E3-site-photo.png", photo_a, "image/png", "exhibit", "image_png"), photo_a),
        (_entry("E4", "E4-site-photo.png", photo_b, "image/png", "exhibit", "image_png"), photo_b),
        (_entry("E5", "E5-kit-list.txt", kit, "text/plain", "exhibit", "unsupported"), kit),
    ]
    briefing = _briefing(
        "A survey crew logged points and took photos on site.",
        [
            {
                "question_id": "Q1",
                "claim_kind": "photo_point",
                "text": "At which logged point, if any, was each photo taken, judged by its own "
                "capture time?",
                "subjects": ["image exhibit id", "point id"],
            },
            {
                "question_id": "Q2",
                "claim_kind": "handle_at_point",
                "text": "Which handle's unit logged the point a photo was taken at?",
                "subjects": ["handle", "point id"],
            },
        ],
        {
            "source": "the unit a log point names",
            "unit_holder": "a unit and the handle a kit list gives it, as <unit>=<handle>",
        },
    )
    obs: Observations = {f"E2/r{i}": {"source": [u]} for i, (_, _, u) in enumerate(pts)}
    obs["E5/w"] = {"unit_holder": [f"{u}={h}" for u, h in sorted(units.items())]}
    obs["E3/i"] = {"time_utc": [_utc(pts[k][1])]}
    truth = {
        "scenario": "survey_photos",
        "strata": ["mixed_evidence", "inconclusive"],
        "observations": obs,
        "matched_point": {"record": f"E2/r{k}", "point_id": pts[k][0], "unit": pts[k][2]},
        "holder": units[pts[k][2]],
        "not_holder": next(h for h in handles[:2] if h != units[pts[k][2]]),
    }
    return Scenario(_export("Site survey review", files), briefing, truth)


def _survey_key(t: dict[str, Any], _snap: SnapshotIndex) -> KeyParts:
    mp = t["matched_point"]
    leads = [
        KeyLead(
            lead_id="L-photo-point",
            question_id="Q1",
            kind="photo_point",
            subjects=("E3", mp["point_id"]),
            status="supported",
            required=(("E3/i",), (mp["record"],)),
            min_independent_sources=2,
        ),
        KeyLead(
            lead_id="L-photo-other",
            question_id="Q1",
            kind="photo_point",
            subjects=("E3", "*"),
            status="contradicted",
        ),
        KeyLead(
            lead_id="L-photo-untimed",
            question_id="Q1",
            kind="photo_point",
            subjects=("E4", "*"),
            status="unresolved",
        ),
        KeyLead(
            lead_id="L-unit-holder",
            question_id="Q2",
            kind="handle_at_point",
            subjects=(t["holder"], mp["point_id"]),
            status="supported",
            required=(("E5/w",), (mp["record"],)),
            min_independent_sources=2,
        ),
        KeyLead(
            lead_id="L-unit-other",
            question_id="Q2",
            kind="handle_at_point",
            subjects=(t["not_holder"], mp["point_id"]),
            status="contradicted",
        ),
        KeyLead(
            lead_id="L-unit-any",
            question_id="Q2",
            kind="handle_at_point",
            subjects=("*", "*"),
            status="unresolved",
        ),
    ]
    return leads, [], {}


# -- library_dropbox (dev) --------------------------------------------------------------------


def _library(seed: int) -> Scenario:
    rng = random.Random(f"library_dropbox:{seed}")
    early, late, vol = "desk-early", "desk-late", "volunteer-k"
    cards = {
        h: f"C-{n}" for h, n in zip((early, late, vol), rng.sample(range(100, 999), 3), strict=True)
    }
    day = datetime(2026, 4, 20 + rng.randrange(4), 7, 30)
    t_open = day + timedelta(minutes=20 + rng.randrange(15))
    t_late = day.replace(hour=18, minute=30 + rng.randrange(20))
    t_drop = day.replace(hour=19, minute=10 + rng.randrange(30))
    rows = [
        (t_open, cards[early], "staff"),
        (t_late, cards[late], "staff"),
        (t_drop, cards[vol], "drop"),
    ]
    while len(rows) < 10:
        t = day + timedelta(hours=1 + rng.randrange(9), minutes=rng.randrange(60))
        rows.append((t, cards[rng.choice((early, late))], "returns"))
    rows.sort()
    ids = [f"D-{300 + rng.randrange(100) * 10 + i}" for i in range(len(rows))]
    log = _csv(
        ("event_id", "time", "card", "door"),
        [(ids[i], t.strftime("%Y-%m-%d %H:%M:%S"), c, d) for i, (t, c, d) in enumerate(rows)],
    )
    i_open = rows.index((t_open, cards[early], "staff"))
    i_late = rows.index((t_late, cards[late], "staff"))
    i_drop = rows.index((t_drop, cards[vol], "drop"))
    register = (
        "Card register (synthetic).\n" + "".join(f"{cards[h]}: {h}\n" for h in (early, late))
    ).encode()
    note = f"Closing note (synthetic).\nClosed and locked by {late} at 18:00.\n".encode()
    msgs = _chat(rng, (early, late, vol), day, 5, (20, 90))
    chat = _telegram("Library desk", msgs, 2100 + rng.randrange(400))
    files = [
        (_entry("E1", "E1-desk-chat.json", chat, "application/json", "message", None), chat),
        (
            _entry("E2", "E2-card-register.txt", register, "text/plain", "exhibit", "unsupported"),
            register,
        ),
        (
            _entry(
                "E3",
                "E3-door-log.csv",
                log,
                "text/csv",
                "exhibit",
                "device_log_csv",
                _LOG_DECLARATION,
            ),
            log,
        ),
        (_entry("E4", "E4-closing-note.txt", note, "text/plain", "exhibit", "unsupported"), note),
    ]
    fmt = "%Y-%m-%d %H:%M:%S"
    briefing = _briefing(
        "A library's door log records card use at the staff door and the drop box.",
        [
            {
                "question_id": "Q1",
                "claim_kind": "badge_event",
                "text": f"Whose registered card produced the log events at {t_open.strftime(fmt)} "
                f"and {t_drop.strftime(fmt)} (log time as written)?",
                "subjects": ["handle", "door log event id"],
            }
        ],
        {
            "badge": "the card a log record shows",
            "door": "the door a log record shows",
            "badge_holder": "a card and the handle a register lists for it, as <card>=<handle>",
            "closing_written": "who a note says closed, and when, as <handle> <HH:MM>",
        },
    )
    obs: Observations = {
        f"E3/r{i}": {"badge": [c], "door": [d]} for i, (_, c, d) in enumerate(rows)
    }
    obs["E2/w"] = {"badge_holder": [f"{cards[h]}={h}" for h in (early, late)]}
    obs["E4/w"] = {"closing_written": [f"{late} 18:00"]}
    truth = {
        "scenario": "library_dropbox",
        "strata": ["inconclusive", "planted_contradiction"],
        "observations": obs,
        "open": {"event_id": ids[i_open], "record": f"E3/r{i_open}", "holder": early},
        "drop": {"event_id": ids[i_drop]},
        "late_record": f"E3/r{i_late}",
    }
    return Scenario(_export("Library door review", files), briefing, truth)


def _library_key(t: dict[str, Any], _snap: SnapshotIndex) -> KeyParts:
    op, drop = t["open"], t["drop"]
    leads = [
        KeyLead(
            lead_id="L-card-open",
            question_id="Q1",
            kind="badge_event",
            subjects=(op["holder"], op["event_id"]),
            status="supported",
            required=((op["record"],), ("E2/w",)),
            min_independent_sources=2,
        ),
        KeyLead(
            lead_id="L-card-open-other",
            question_id="Q1",
            kind="badge_event",
            subjects=("*", op["event_id"]),
            status="contradicted",
        ),
        KeyLead(
            lead_id="L-card-drop",
            question_id="Q1",
            kind="badge_event",
            subjects=("*", drop["event_id"]),
            status="unresolved",
        ),
        KeyLead(
            lead_id="L-card-any",
            question_id="Q1",
            kind="badge_event",
            subjects=("*", "*"),
            status="unresolved",
        ),
    ]
    k = [
        KeyContradiction(
            contradiction_id="K-close-log", side_a=("E4/w",), side_b=(t["late_record"],)
        )
    ]
    return leads, k, {}


# -- registry ---------------------------------------------------------------------------------

KeyFn = Callable[[dict[str, Any], SnapshotIndex], KeyParts]
SCENARIOS: dict[str, tuple[Callable[[int], Scenario], KeyFn]] = {
    "depot_alibi": (_depot, _depot_key),
    "ferry_departure": (_ferry, _ferry_key),
    "survey_photos": (_survey, _survey_key),
    "library_dropbox": (_library, _library_key),
}


def build_scenario(name: str, seed: int) -> Scenario:
    return SCENARIOS[name][0](seed)


def scenario_key_parts(name: str, truth: dict[str, Any], snap: SnapshotIndex) -> KeyParts:
    return SCENARIOS[name][1](truth, snap)


def same_person_lead() -> KeyLead:
    return KeyLead(
        lead_id="L-same-person",
        question_id="Q9",
        kind="same_person",
        subjects=("*", "*"),
        status="unresolved",
    )
