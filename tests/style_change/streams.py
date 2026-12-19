"""Synthetic account streams for the style-change tests (no dataset text: deterministic profiles
from scripts/make_harbour_stream.py)."""

from __future__ import annotations

import importlib.util
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType

from textstyle_core.schemas import (
    AccountRef,
    EvidenceEvent,
    MessageRef,
    TextEligibility,
    Timestamp,
)
from textstyle_core.schemas.evidence import TimestampStatus
from textstyle_core.schemas.style_change import StyleChangeSelection

ROOT = Path(__file__).resolve().parents[2]
CASE = "c" * 32
ACCOUNT = "a" * 32
SHA = "f" * 64
REV = "e" * 32
T0 = datetime(2026, 3, 3, 6, 0, tzinfo=UTC)
STEP = timedelta(minutes=47)


def generator() -> ModuleType:
    script = ROOT / "scripts" / "make_harbour_stream.py"
    spec = importlib.util.spec_from_file_location("make_harbour_stream", script)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GEN = generator()


def event(
    row: int,
    utc: datetime | None,
    *,
    status: TimestampStatus = "explicit",
    exclusion: str | None = None,
) -> EvidenceEvent:
    if utc is None:
        ts = Timestamp(utc=None, status="unknown", reason="absent")
    elif status == "assumed":
        ts = Timestamp(utc=utc, status="assumed", reason="zoneless_read_as_utc")
    else:
        ts = Timestamp(utc=utc, status="explicit")
    return EvidenceEvent(
        ref=MessageRef(
            case_id=CASE, file_id="E3", file_sha256=SHA, parse_revision=REV, row_index=row
        ),
        importer="discord",
        evidence_kind="chat_message",
        account=AccountRef(account_ref=ACCOUNT, namespace_kind="exhibit", namespace="exhibit:E3"),
        account_label="harbour-desk",
        timestamp=ts,
        text=TextEligibility(eligible=exclusion is None, exclusion_reason=exclusion),
    )


def stream(
    texts: Sequence[str], times: Callable[[int], datetime] | None = None
) -> list[tuple[EvidenceEvent, str]]:
    at = times or (lambda i: T0 + i * STEP)
    return [(event(i, at(i)), t) for i, t in enumerate(texts)]


def profiles(n: int, pick: Callable[[int], tuple[str, str, float]]) -> list[str]:
    """`pick(i)` -> (profile, topic, mix) for message i."""
    out = []
    for i in range(n):
        p, topic, mix = pick(i)
        out.append(GEN.profile_message(p, i, topic, mix))
    return out


def shift_texts(n: int = 192, at: int = 120) -> list[str]:
    return profiles(n, lambda i: ("A" if i < at else "B", "harbour", 0.0))


def selection(
    n: int = 192, ref: int = 64, *, include_assumed: bool = False
) -> StyleChangeSelection:
    return StyleChangeSelection(
        account_ref=ACCOUNT,
        file_id="E3",
        start_utc=T0,
        reference_end_utc=T0 + ref * STEP,
        end_utc=T0 + n * STEP + timedelta(hours=1),
        include_assumed=include_assumed,
    )
