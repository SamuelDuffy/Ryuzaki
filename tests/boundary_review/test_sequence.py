"""Phase 06 boundary review mechanics on synthetic sequences: order, coverage floor,
insufficient states, and segmentation kept separate from grouping. Every text is synthetic."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from ryuzaki_core.boundary_review import build_sequence
from ryuzaki_core.schemas import (
    AccountRef,
    EvidenceEvent,
    MessageRef,
    TextEligibility,
    Timestamp,
)
from ryuzaki_core.schemas.boundary_review import (
    SEGMENT_MIN_TOKENS,
    SEGMENT_MIN_UNITS,
    BoundaryMark,
    StyleGroup,
    StyleGroups,
)

CASE = "c" * 32
ACCOUNT = "a" * 32
SHA = "f" * 64
REV = "e" * 32
T0 = datetime(2026, 3, 3, 6, 0, tzinfo=UTC)
# 100 regex-v1 tokens per message: three messages clear the 256-token floor.
TEXT = " ".join(["harbour"] * 100)


def ref(row: int, rev: str = REV) -> MessageRef:
    return MessageRef(
        case_id=CASE, file_id="E3", file_sha256=SHA, parse_revision=rev, row_index=row
    )


def event(row: int, utc: datetime | None, exclusion: str | None = None) -> EvidenceEvent:
    ts = (
        Timestamp(utc=None, status="unknown", reason="absent")
        if utc is None
        else Timestamp(utc=utc, status="explicit")
    )
    return EvidenceEvent(
        ref=ref(row),
        importer="discord",
        evidence_kind="chat_message",
        account=AccountRef(account_ref=ACCOUNT, namespace_kind="exhibit", namespace="exhibit:E3"),
        account_label="harbour-desk",
        timestamp=ts,
        text=TextEligibility(eligible=exclusion is None, exclusion_reason=exclusion),
    )


def items(n: int, text: str = TEXT) -> list[tuple[EvidenceEvent, str]]:
    return [(event(i, T0 + timedelta(minutes=10 * i)), text) for i in range(n)]


def mark(b: int, a: int, mid: str = "1") -> BoundaryMark:
    return BoundaryMark(
        mark_id=mid * 32, before=ref(b), after=ref(a), basis="punctuation", reason="Synthetic."
    )


def group(*rows: int, label: str = "Style A") -> StyleGroup:
    return StyleGroup(
        group_id="9" * 32, label=label, members=tuple(ref(r) for r in rows), reason="Synthetic."
    )


def build(n: int = 12, marks=(), groups=(), **kw):  # type: ignore[no-untyped-def]
    return build_sequence(
        kw.pop("seq", None) or items(n),
        account_ref=ACCOUNT,
        file_id="E3",
        include_assumed=False,
        marks=list(marks),
        groups=list(groups),
    )


def test_order_is_time_then_source_ordinal_and_counts_exclusions() -> None:
    seq = [
        (event(3, T0 + timedelta(minutes=5)), TEXT),
        (event(1, T0), TEXT),
        (event(2, T0), TEXT),  # same time as row 1: ordinal decides, tie flagged
        (event(4, None), TEXT),
        (event(5, T0 + timedelta(minutes=9), exclusion="media"), "<media>"),
    ]
    s = build(seq=seq)
    assert [u.ref.row_index for u in s.units] == [1, 2, 3]
    assert [u.tied_time_before for u in s.units] == [False, True, False]
    assert dict(s.counts.excluded) == {"undated": 1, "media": 1}
    assert s.counts.n_account_messages == 5 and s.counts.n_units == 3
    assert s.observation_class == "examiner_assertion" and s.claim_enabled is False


def test_no_marks_is_one_segment_and_not_a_finding() -> None:
    s = build()
    assert s.state == "ready"
    assert len(s.segments) == 1 and s.segments[0].n_units == 12
    assert s.segments[0].n_tokens == 1200 and s.segments[0].status == "sufficient"


def test_marks_cut_segments_and_coverage_floor_marks_short_ones() -> None:
    # A/B/A shape: boundaries before rows 5 and 6 leave a one-message middle segment.
    s = build(marks=[mark(4, 5, "1"), mark(5, 6, "2")])
    assert [v.status for v in s.marks] == ["ok", "ok"]
    assert [(g.first_position, g.last_position) for g in s.segments] == [(1, 5), (6, 6), (7, 12)]
    assert [g.status for g in s.segments] == ["sufficient", "insufficient_text", "sufficient"]
    assert s.min_segment_tokens == SEGMENT_MIN_TOKENS and s.min_segment_units == SEGMENT_MIN_UNITS


def test_non_adjacent_or_revised_mark_is_stale_and_cuts_nothing() -> None:
    revised = BoundaryMark(
        mark_id="3" * 32,
        before=ref(4, "d" * 32),
        after=ref(5, "d" * 32),
        basis="other",
        reason="Synthetic.",
    )
    s = build(marks=[mark(2, 7), revised])
    assert [v.status for v in s.marks] == ["stale", "stale"]
    assert len(s.segments) == 1


def test_grouping_never_changes_segmentation() -> None:
    marks = [mark(3, 4, "1"), mark(7, 8, "2")]
    without = build(marks=marks)
    with_group = build(marks=marks, groups=[group(0, 8)])
    assert with_group.segments == without.segments
    assert with_group.marks == without.marks
    members = with_group.groups[0].members
    assert [(m.status, m.segment) for m in members] == [("ok", 1), ("ok", 3)]


def test_removing_a_mark_leaves_the_group_and_reports_its_member_missing() -> None:
    g = group(0, 8)
    s = build(marks=[mark(3, 4, "1")], groups=[g])
    assert s.groups[0].group == g  # kept as saved, never re-mapped
    assert [m.status for m in s.groups[0].members] == ["ok", "segment_missing"]
    assert [m.segment for m in s.groups[0].members] == [1, None]


@pytest.mark.parametrize(
    ("seq", "state"),
    [
        ([], "empty"),
        ([(event(i, None), TEXT) for i in range(4)], "missing_order"),
        (items(5), "insufficient_text"),  # 5 messages < 2 x 3
        (items(8, "short words only"), "insufficient_text"),  # 24 tokens < 2 x 256
        (items(6), "ready"),
    ],
)
def test_sequence_states(seq: list[tuple[EvidenceEvent, str]], state: str) -> None:
    s = build_sequence(
        seq, account_ref=ACCOUNT, file_id="E3", include_assumed=False, marks=[], groups=[]
    )
    assert s.state == state


def test_long_gap_is_a_coverage_break_not_a_boundary() -> None:
    seq = items(6)
    seq.append((event(6, T0 + timedelta(days=200)), TEXT))
    s = build(seq=seq)
    assert s.units[-1].long_gap_before is True
    assert len(s.segments) == 1 and s.segments[0].contains_long_gap is True


def test_contract_rejects_inconsistent_records() -> None:
    with pytest.raises(ValidationError):
        BoundaryMark(mark_id="1" * 32, before=ref(1), after=ref(1), basis="other", reason="x")
    with pytest.raises(ValidationError):
        group(1, 1)
    with pytest.raises(ValidationError):  # one segment in two groups
        StyleGroups(
            case_id=CASE,
            account_ref=ACCOUNT,
            groups=(
                group(0, 4),
                StyleGroup(
                    group_id="8" * 32, label="Style B", members=(ref(4), ref(8)), reason="x"
                ),
            ),
        )
    with pytest.raises(ValidationError):  # a label outside "Style A".."Style Z"
        StyleGroup(group_id="7" * 32, label="Author 1", members=(ref(0), ref(4)), reason="x")


def test_output_is_deterministic() -> None:
    a = build(marks=[mark(3, 4)], groups=[])
    b = build(marks=[mark(3, 4)], groups=[])
    assert a.model_dump_json() == b.model_dump_json()
