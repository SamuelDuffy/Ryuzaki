"""Scenario `harbour_review` (SYNTHETIC ONLY: every account, message and file is invented).

One seeded call builds two separate outputs:

- the examiner export (`examiner_export/`): importable exhibits plus `case_export.json`, which
  lists how to import each one. It carries no ground-truth label;
- the evaluation manifest (`evaluation/manifest.json`): the hidden truth the review features
  (ER02-ER04, ER06-ER09) are scored against. It is never read by the product.

Scenario invariants (hold for every seed, checked by tests):
- GT-P1 writes style A as `harbour-desk` (E1, harbour topic) and as `desk-alt` (E2, office topic):
  the same author under two handles, and the KNOWN CONFOUND is topic. The same-author pair
  differs in topic while the different-author pair (`desk-alt`, `pilot-line`) shares it.
- GT-P2 (`quay-watch`, E1) and GT-P3 (`pilot-line`, E2) write style B, on the harbour and office
  topics. All three are distinct authors.
- E3 is a re-export of the first `n_shared` `harbour-desk` messages of E1 (shared source: the
  texts are verbatim, native ids differ), so it is a derivative, not independent evidence.
- E4 is a PNG with a stated capture time (an image exhibit, no text).
- E5 is an OPTIONAL context release (a roster excerpt). `settings.include_context` drops it.

Message text, styles and topics reuse `make_harbour_stream.profile_message`; the Discord message
shape reuses `make_harbour_demo._dc`; the PNG and EXIF block reuse `make_harbour_mixed`. Nothing
is duplicated here.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import random
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType
from typing import Any

EXPORT_DIR = "examiner_export"
MANIFEST_PATH = "evaluation/manifest.json"
SCENARIO = "harbour_review"
SCENARIO_VERSION = "1"

ROOT = Path(__file__).resolve().parents[4]
EDT = timezone(timedelta(hours=-4))  # New York after the 2026-03-08 change

# Manifest vocabulary that must never reach the examiner export.
_LABEL_TOKENS = (
    "GT-",
    "ground_truth",
    "same_author",
    "persons",
    "confound",
    "shared_source",
    "independent_evidence",
    "hard_negative",
    "expected_flags",
)


@dataclass(frozen=True)
class SimulatorSettings:
    seed: int = 1
    messages_per_account: int = 24
    n_shared: int = 10
    include_context: bool = True

    def __post_init__(self) -> None:
        if self.messages_per_account < 12:
            raise ValueError("messages_per_account must be at least 12")
        if not 1 <= self.n_shared <= self.messages_per_account:
            raise ValueError("n_shared must be between 1 and messages_per_account")


def forbidden_label_tokens() -> tuple[str, ...]:
    return _LABEL_TOKENS


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load scripts/{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses looks the module up by name
    spec.loader.exec_module(mod)
    return mod


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _json(obj: Any) -> bytes:
    return (json.dumps(obj, indent=1, ensure_ascii=False) + "\n").encode()


def _author_messages(
    stream: ModuleType, style: str, topic: str, seed: int, slot: int, n: int
) -> list[str]:
    base = seed * 1_000_003 + slot * 1_009
    return [str(stream.profile_message(style, base + i, topic)) for i in range(n)]


def _entry(
    filename: str, data: bytes, media_type: str, intended: str, reader: str | None
) -> dict[str, Any]:
    """Examiner-visible import entry (route and reader only; no truth)."""
    return {
        "filename": filename,
        "media_type": media_type,
        "sha256": _sha(data),
        "size": len(data),
        "intended_type": intended,
        "reader": reader,
    }


def _manifest(
    s: SimulatorSettings,
    blobs: dict[str, tuple[bytes, dict[str, Any]]],
    shared: list[dict[str, str]],
    x3_msgs: list[dict[str, Any]],
) -> dict[str, Any]:
    n = s.messages_per_account
    return {
        "scenario": SCENARIO,
        "scenario_version": SCENARIO_VERSION,
        "settings": asdict(s),
        "persons": {
            "GT-P1": {"style": "A", "accounts": ["E1:harbour-desk", "E2:desk-alt"]},
            "GT-P2": {"style": "B", "accounts": ["E1:quay-watch"]},
            "GT-P3": {"style": "B", "accounts": ["E2:pilot-line"]},
        },
        "account_counts": {
            "E1:harbour-desk": n,
            "E1:quay-watch": n,
            "E2:desk-alt": n,
            "E2:pilot-line": n,
        },
        "account_pairs": [
            {"a": "E1:harbour-desk", "b": "E2:desk-alt", "same_author": True},
            {"a": "E1:harbour-desk", "b": "E1:quay-watch", "same_author": False},
            {"a": "E1:harbour-desk", "b": "E2:pilot-line", "same_author": False},
            {"a": "E1:quay-watch", "b": "E2:desk-alt", "same_author": False},
            {"a": "E1:quay-watch", "b": "E2:pilot-line", "same_author": False},
            {"a": "E2:desk-alt", "b": "E2:pilot-line", "same_author": False, "hard_negative": True},
        ],
        "confounds": [
            {
                "id": "C1",
                "kind": "topic",
                "topics": {
                    "E1:harbour-desk": "harbour",
                    "E1:quay-watch": "harbour",
                    "E2:desk-alt": "office",
                    "E2:pilot-line": "office",
                },
                "effect": "the same-author pair differs in topic; the hard-negative pair shares it",
            }
        ],
        "shared_source_groups": [
            {
                "id": "GT-S1",
                "source_exhibit": "E1",
                "derivative_exhibits": ["E3"],
                "n_messages": s.n_shared,
                "native_id_map": [
                    {"E1": a["id"], "E3": str(m["id"])}
                    for a, m in zip(shared, x3_msgs, strict=True)
                ],
                "independent_evidence": False,
            }
        ],
        "exhibits": {
            k: {"sha256": e["sha256"], "intended_type": e["intended_type"]}
            for k, (_, e) in blobs.items()
        },
        "context_release": (
            {
                "file_id": "E5",
                "optional": True,
                "supports": [{"account": "E1:harbour-desk", "claim": "day desk handle"}],
                "does_not_cover": ["E2:desk-alt", "E2:pilot-line"],
            }
            if s.include_context
            else None
        ),
        "expected_flags": {
            "shared_source_not_independent": True,
            "topic_confound_present": True,
            "image_has_no_text": True,
        },
    }


def _roster(rng: random.Random) -> bytes:
    shift = rng.choice(("06:00-14:00", "07:00-15:00", "05:30-13:30"))
    return (
        "Roster excerpt (synthetic, supplied by the harbour office).\n"
        f"Day desk shift {shift}: handle harbour-desk.\n"
        "Evening quay shift 18:00-23:00: handle quay-watch.\n"
        "Handles not listed here are not covered by this roster.\n"
    ).encode()


def _reexport(shared: list[dict[str, str]], rng: random.Random) -> list[dict[str, Any]]:
    """Telegram-format copy of `shared` (text verbatim, new native ids, zone dropped)."""
    first = 8000 + rng.randrange(0, 500)
    return [
        {
            "id": first + i,
            "type": "message",
            "date": datetime.fromisoformat(item["t"]).replace(tzinfo=None).isoformat(),
            "from": "harbour-desk",
            "text": item["text"],
        }
        for i, item in enumerate(shared, start=1)
    ]


def build_case(settings: SimulatorSettings | None = None) -> dict[str, dict[str, bytes]]:
    """Return {"export": {relpath: bytes}, "evaluation": {relpath: bytes}}, all deterministic."""
    s = settings or SimulatorSettings()
    stream = _script("make_harbour_stream")
    demo = _script("make_harbour_demo")
    mixed = _script("make_harbour_mixed")
    rng = random.Random(f"{SCENARIO}:{s.seed}")
    n = s.messages_per_account

    p1_x1 = _author_messages(stream, "A", "harbour", s.seed, 1, n)
    p2_x1 = _author_messages(stream, "B", "harbour", s.seed, 2, n)
    p1_x2 = _author_messages(stream, "A", "office", s.seed, 3, n)
    p3_x2 = _author_messages(stream, "B", "office", s.seed, 4, n)

    # E1: Discord group channel, explicit offsets, the two accounts interleaved.
    order = ["harbour-desk"] * n + ["quay-watch"] * n
    rng.shuffle(order)
    day0 = datetime(2026, 3, 10, 6, 0, tzinfo=EDT) + timedelta(days=rng.randrange(0, 3))
    t = day0
    iters = {"harbour-desk": iter(p1_x1), "quay-watch": iter(p2_x1)}
    x1_msgs: list[dict[str, Any]] = []
    x1_desk: list[dict[str, str]] = []
    nid = 1000 + rng.randrange(0, 500)
    for who in order:
        nid += 1
        t += timedelta(minutes=rng.randrange(3, 40))
        text = next(iters[who])
        x1_msgs.append(demo._dc(nid, who, t, text))
        if who == "harbour-desk":
            x1_desk.append({"id": str(nid), "text": text, "t": t.isoformat()})
    x1 = _json(
        {
            "guild": {"id": "guild-harbour-review", "name": "Harbour review (synthetic)"},
            "channel": {"id": "chan-ops-review", "type": "GuildTextChat", "name": "ops-review"},
            "messages": x1_msgs,
        }
    )

    # E2: Telegram direct chat, zoneless local times (assumed), the two other handles.
    x2_msgs: list[dict[str, Any]] = []
    t2 = datetime(2026, 3, 16, 8, 0) + timedelta(
        days=rng.randrange(0, 3), minutes=rng.randrange(60)
    )
    tid = 5000 + rng.randrange(0, 500)
    it2 = {"desk-alt": iter(p1_x2), "pilot-line": iter(p3_x2)}
    order2 = ["desk-alt"] * n + ["pilot-line"] * n
    rng.shuffle(order2)
    for who in order2:
        tid += 1
        t2 += timedelta(minutes=rng.randrange(2, 30))
        x2_msgs.append(
            {
                "id": tid,
                "type": "message",
                "date": t2.isoformat(),
                "from": who,
                "text": next(it2[who]),
            }
        )
    x2 = _json(
        {
            "name": "Desk line DM (synthetic)",
            "type": "personal_chat",
            "id": 4243,
            "messages": x2_msgs,
        }
    )

    # E3: a different tool re-exports the first n_shared harbour-desk messages verbatim.
    shared = x1_desk[: s.n_shared]
    x3_msgs = _reexport(shared, rng)
    x3 = _json(
        {
            "name": "Ops review copy (synthetic)",
            "type": "personal_chat",
            "id": 4244,
            "messages": x3_msgs,
        }
    )

    # E4: a PNG with a stated capture time.
    stamp = (day0 + timedelta(hours=rng.randrange(1, 10), minutes=rng.randrange(60))).strftime(
        "%Y:%m:%d %H:%M:%S"
    )
    x4 = mixed._png(f"{SCENARIO}:{s.seed}:image", mixed._exif(stamp, "-04:00"), [(40, 40, 120, 70)])

    blobs: dict[str, tuple[bytes, dict[str, Any]]] = {
        "E1": (x1, _entry("E1-ops-review-discord.json", x1, "application/json", "message", None)),
        "E2": (x2, _entry("E2-desk-line-telegram.json", x2, "application/json", "message", None)),
        "E3": (x3, _entry("E3-ops-review-copy.json", x3, "application/json", "message", None)),
        "E4": (x4, _entry("E4-gate-camera.png", x4, "image/png", "exhibit", "image_png")),
    }
    if s.include_context:
        roster = _roster(rng)
        entry = _entry("E5-roster-excerpt.txt", roster, "text/plain", "exhibit", "unsupported")
        entry["optional"] = True
        blobs["E5"] = (roster, entry)

    export = {f"{EXPORT_DIR}/{e['filename']}": data for data, e in blobs.values()}
    export[f"{EXPORT_DIR}/case_export.json"] = _json(
        {
            "scenario_name": "Harbour review simulated case (synthetic)",
            "exhibits": [{"file_id": k, **e} for k, (_, e) in blobs.items()],
        }
    )

    manifest = _manifest(s, blobs, shared, x3_msgs)
    return {"export": export, "evaluation": {MANIFEST_PATH: _json(manifest)}}


def write_case(out: Path, settings: SimulatorSettings | None = None) -> dict[str, Path]:
    """Write the case under `out`; returns the export directory and the manifest path."""
    built = build_case(settings)
    for group in ("export", "evaluation"):
        for rel, data in built[group].items():
            path = out / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    return {"export": out / EXPORT_DIR, "manifest": out / MANIFEST_PATH}
