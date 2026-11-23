"""Speaker listing and explicit speaker selection (outline 06.2 steps 5-8).

Speakers are identified by their EXACT parsed name. No case folding, whitespace
collapsing or confusable-character merging is ever applied: ``Rina Vell``,
``Rina VeIl`` and ``Rina  Vell`` are three different speakers. Merging is a user
decision, made by selecting several names explicitly.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

from textstyle_core.normalize import EXCLUSION_REASONS, EligibilityConfig, classify
from textstyle_core.schemas import Message

from .parsers import ParseResult


class SpeakerSelectionError(ValueError):
    """Raised for invalid selections. Never includes speaker names or content."""


@dataclass(frozen=True)
class SpeakerSummary:
    name: str
    n_messages: int


def list_speakers(parsed: ParseResult) -> list[SpeakerSummary]:
    """Distinct speakers in order of first appearance, with message counts."""
    counts = Counter(m.speaker for m in parsed.messages)
    seen: dict[str, None] = dict.fromkeys(m.speaker for m in parsed.messages)
    return [SpeakerSummary(name, counts[name]) for name in seen]


@dataclass(frozen=True)
class SpeakerSelection:
    """Eligible messages of the selected speaker(s) plus exclusion accounting."""

    messages: tuple[Message, ...]
    excluded_reason_counts: dict[str, int]
    n_total: int
    n_partial_quotes: int


def select_speaker(
    parsed: ParseResult,
    speakers: str | Iterable[str],
    *,
    author_id: str,
    platform: str,
    eligibility: EligibilityConfig | None = None,
) -> SpeakerSelection:
    """Keep only messages whose speaker is exactly one of `speakers`.

    Other participants' messages never enter the result. Ineligible messages
    (system/bot/quote/forward/empty/media) are dropped and counted by reason.
    Message IDs are ``{source_id}_m{index:06d}`` (index in the parsed file).
    """
    wanted = {speakers} if isinstance(speakers, str) else set(speakers)
    if not wanted:
        raise SpeakerSelectionError("at least one speaker must be selected")
    present = {m.speaker for m in parsed.messages}
    missing = wanted - present
    if missing:
        raise SpeakerSelectionError(f"{len(missing)} selected speaker(s) not present in input")

    reasons: Counter[str] = Counter()
    kept: list[Message] = []
    n_total = n_partial = 0
    for raw in parsed.messages:
        if raw.speaker not in wanted:
            continue
        n_total += 1
        result = classify(raw.text, raw.speaker, eligibility)
        if result.reason is not None:
            reasons[result.reason] += 1
            continue
        n_partial += result.partial_quote
        kept.append(
            Message(
                message_id=f"{parsed.source_id}_m{raw.index:06d}",
                author_id=author_id,
                conversation_id=raw.conversation_id,
                platform=platform,
                timestamp_utc=raw.timestamp_utc,
                text=result.text,
            )
        )
    counts: dict[str, int] = {r: reasons[r] for r in EXCLUSION_REASONS if reasons[r]}
    return SpeakerSelection(tuple(kept), counts, n_total, n_partial)
