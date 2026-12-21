"""Sequence view for the examiner's boundary review (roadmap Phase 06, EXPERIMENTAL).

`build_sequence()` orders one account's messages (UTC, then source ordinal), drops the ones
that cannot be ordered or are not authored text (counted by code), counts tokens per message,
and then applies the examiner's saved records in two independent steps:

1. segmentation: each `BoundaryMark` whose two messages are adjacent units now is `ok` and cuts
   the sequence; any other mark is `stale` and cuts nothing;
2. grouping: each `StyleGroup` member is `ok` when it is the first message of a current
   segment, else `segment_missing`. Groups never change the segments.

Deterministic and pure: no I/O, no logging, and no text leaves this module (units carry refs,
times and token counts). There is no model, no prediction and no score here.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from ryuzaki_core.normalize import classify
from ryuzaki_core.schemas import EvidenceEvent, MessageRef
from ryuzaki_core.schemas.boundary_review import (
    LONG_GAP_DAYS,
    SEGMENT_MIN_TOKENS,
    SEGMENT_MIN_UNITS,
    SEQUENCE_UNITS_MAX,
    BoundaryMark,
    BoundarySequence,
    GroupMemberView,
    GroupView,
    MarkView,
    SegmentStatus,
    SequenceCounts,
    SequenceExclusion,
    SequenceSegment,
    SequenceState,
    SequenceUnit,
    StyleGroup,
)
from ryuzaki_core.windows.tokenizer import TOKENIZER_NAME, count_tokens

_EXCLUSION_ORDER: tuple[SequenceExclusion, ...] = (
    "undated",
    "assumed_time",
    "system",
    "bot",
    "quote",
    "forward",
    "empty",
    "media",
)
_CLASSIFY: dict[str, SequenceExclusion] = {
    c: c for c in ("system", "bot", "quote", "forward", "empty", "media")
}


@dataclass(frozen=True)
class _Item:
    utc: datetime
    assumed: bool
    ref: MessageRef
    n_tokens: int

    def __repr__(self) -> str:  # never expose text (there is none, but keep the habit)
        return f"_Item(row={self.ref.row_index})"


def ref_key(r: MessageRef) -> tuple[str, str, str, str, int]:
    """Exact identity of a message ref (a revised source gives another key)."""
    return (r.case_id, r.file_id, r.file_sha256, r.parse_revision, r.row_index)


def segment_status(n_units: int, n_tokens: int) -> SegmentStatus:
    if n_units < SEGMENT_MIN_UNITS or n_tokens < SEGMENT_MIN_TOKENS:
        return "insufficient_text"
    return "sufficient"


def order_units(
    items: Sequence[tuple[EvidenceEvent, str]], include_assumed: bool
) -> tuple[list[_Item], Counter[SequenceExclusion]]:
    """The account's usable messages in order, and the excluded ones counted by code."""
    excluded: Counter[SequenceExclusion] = Counter()
    kept: list[_Item] = []
    for event, text in items:
        ts = event.timestamp
        if ts.utc is None:
            excluded["undated"] += 1
            continue
        if ts.status == "assumed" and not include_assumed:
            excluded["assumed_time"] += 1
            continue
        if not event.text.eligible:
            excluded[_CLASSIFY.get(event.text.exclusion_reason or "", "system")] += 1
            continue
        tokens = count_tokens(classify(text).text)
        kept.append(_Item(ts.utc, ts.status == "assumed", event.ref, tokens))
    kept.sort(key=lambda x: (x.utc, x.ref.row_index))
    return kept, excluded


def _units(items: list[_Item]) -> list[SequenceUnit]:
    out: list[SequenceUnit] = []
    long_gap = timedelta(days=LONG_GAP_DAYS)
    for i, it in enumerate(items):
        prev = items[i - 1] if i else None
        gap = (it.utc - prev.utc) if prev else None
        out.append(
            SequenceUnit(
                position=i + 1,
                ref=it.ref,
                utc=it.utc,
                assumed_time=it.assumed,
                n_tokens=it.n_tokens,
                gap_before_s=None if gap is None else gap.total_seconds(),
                long_gap_before=gap is not None and gap > long_gap,
                tied_time_before=gap is not None and gap == timedelta(0),
            )
        )
    return out


def mark_views(units: Sequence[SequenceUnit], marks: Sequence[BoundaryMark]) -> list[MarkView]:
    """Each mark with its status: `ok` only when its two messages are adjacent units now."""
    at = {ref_key(u.ref): u.position for u in units}
    out: list[MarkView] = []
    for m in marks:
        b, a = at.get(ref_key(m.before)), at.get(ref_key(m.after))
        if b is not None and a is not None and a == b + 1:
            tied = units[a - 1].tied_time_before
            out.append(MarkView(mark=m, status="ok", position=a, tied_time=tied))
        else:
            out.append(MarkView(mark=m, status="stale"))
    return sorted(out, key=lambda v: (v.position is None, v.position or 0, v.mark.mark_id))


def segments_of(units: Sequence[SequenceUnit], marks: Sequence[MarkView]) -> list[SequenceSegment]:
    """Segments cut by the `ok` marks only (segmentation; groups play no part)."""
    if not units:
        return []
    cuts = sorted({v.position for v in marks if v.status == "ok" and v.position is not None})
    starts = [1, *cuts]
    ends = [c - 1 for c in cuts] + [len(units)]
    out: list[SequenceSegment] = []
    for i, (s, e) in enumerate(zip(starts, ends, strict=True)):
        part = units[s - 1 : e]
        n_tokens = sum(u.n_tokens for u in part)
        out.append(
            SequenceSegment(
                index=i + 1,
                first_position=s,
                last_position=e,
                first_ref=part[0].ref,
                last_ref=part[-1].ref,
                n_units=len(part),
                n_tokens=n_tokens,
                start_utc=part[0].utc,
                end_utc=part[-1].utc,
                status=segment_status(len(part), n_tokens),
                contains_long_gap=any(u.long_gap_before for u in part[1:]),
            )
        )
    return out


def group_views(
    segments: Sequence[SequenceSegment], groups: Sequence[StyleGroup]
) -> list[GroupView]:
    """Each group's members against the current segments (grouping; never edits segments)."""
    starts = {ref_key(s.first_ref): s for s in segments}
    out: list[GroupView] = []
    for g in groups:
        members = []
        for m in g.members:
            seg = starts.get(ref_key(m))
            if seg is None:
                members.append(GroupMemberView(ref=m, status="segment_missing"))
            else:
                members.append(
                    GroupMemberView(
                        ref=m, status="ok", segment=seg.index, segment_status=seg.status
                    )
                )
        out.append(GroupView(group=g, members=tuple(members)))
    return out


def _state(
    n_messages: int, items: list[_Item], excluded: Counter[SequenceExclusion]
) -> SequenceState:
    if n_messages == 0:
        return "empty"
    if not items:
        return "missing_order" if excluded["undated"] or excluded["assumed_time"] else "empty"
    if len(items) > SEQUENCE_UNITS_MAX:
        return "input_cap"
    total = sum(i.n_tokens for i in items)
    if len(items) < 2 * SEGMENT_MIN_UNITS or total < 2 * SEGMENT_MIN_TOKENS:
        return "insufficient_text"
    return "ready"


def build_sequence(
    items: Sequence[tuple[EvidenceEvent, str]],
    *,
    account_ref: str,
    file_id: str,
    include_assumed: bool,
    marks: Sequence[BoundaryMark],
    groups: Sequence[StyleGroup],
) -> BoundarySequence:
    ordered, excluded = order_units(items, include_assumed)
    state = _state(len(items), ordered, excluded)
    units = [] if state == "input_cap" else _units(ordered)
    views = mark_views(units, marks)
    segments = segments_of(units, views)
    return BoundarySequence(
        state=state,
        account_ref=account_ref,
        file_id=file_id,
        include_assumed=include_assumed,
        tokenizer=TOKENIZER_NAME,
        counts=SequenceCounts(
            n_account_messages=len(items),
            n_units=len(ordered),
            n_tokens=sum(i.n_tokens for i in ordered),
            excluded=tuple((c, excluded[c]) for c in _EXCLUSION_ORDER if excluded[c]),
        ),
        units=tuple(units),
        segments=tuple(segments),
        marks=tuple(views),
        groups=tuple(group_views(segments, groups)),
    )
