"""Speaker listing and explicit speaker selection (outline 06.2 steps 5-8).

Speakers are identified by their EXACT parsed name. No case folding, whitespace
collapsing or confusable-character merging is ever applied: ``Rina Vell``,
``Rina VeIl`` and ``Rina  Vell`` are three different speakers. Merging is a user
decision, made by selecting several names explicitly.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from textstyle_core.normalize import EXCLUSION_REASONS, EligibilityConfig, classify
from textstyle_core.schemas import Message

from .parsers import ParseResult, RawMessage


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


def group_by_speaker(parsed: ParseResult) -> dict[str, tuple[RawMessage, ...]]:
    """Each speaker's messages in file order, speakers in order of first appearance.

    One pass over the file. Pass the result to `select_speaker(groups=...)` when selecting
    many speakers from the same file, so each selection reads only its own messages.
    """
    groups: dict[str, list[RawMessage]] = {}
    for m in parsed.messages:
        groups.setdefault(m.speaker, []).append(m)
    return {name: tuple(msgs) for name, msgs in groups.items()}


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
    groups: Mapping[str, Sequence[RawMessage]] | None = None,
) -> SpeakerSelection:
    """Keep only messages whose speaker is exactly one of `speakers`.

    Other participants' messages never enter the result. Ineligible messages
    (system/bot/quote/forward/empty/media) are dropped and counted by reason.
    Message IDs are ``{source_id}_m{index:06d}`` (index in the parsed file).

    `groups` is `group_by_speaker(parsed)`, computed once by a caller selecting many
    speakers: a single-speaker selection then reads only that speaker's messages instead
    of the whole file. The result is identical with or without it.
    """
    wanted = {speakers} if isinstance(speakers, str) else set(speakers)
    if not wanted:
        raise SpeakerSelectionError("at least one speaker must be selected")
    if groups is None:
        missing = wanted - {m.speaker for m in parsed.messages}
    else:
        missing = {w for w in wanted if w not in groups}
    if missing:
        raise SpeakerSelectionError(f"{len(missing)} selected speaker(s) not present in input")

    raws: Iterable[RawMessage]
    if groups is not None and len(wanted) == 1:
        raws = groups[next(iter(wanted))]
    else:
        raws = (m for m in parsed.messages if m.speaker in wanted)

    reasons: Counter[str] = Counter()
    kept: list[Message] = []
    n_total = n_partial = 0
    for raw in raws:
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
