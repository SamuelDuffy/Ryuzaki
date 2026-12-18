"""Phase 04 style-change scan mechanics on synthetic streams (deterministic profiles only).

Covers the roadmap's fixture list: a known shift after window 14 with its source anchors,
unchanged text under altered times, steady style, topic-only change, gradual drift, long gaps,
sparse samples, timestamp ties, duplicate exports, shuffled rows with preserved timestamps,
competing peaks, and that scan-interval controls never change the reference fit.
"""

from __future__ import annotations

import random
from datetime import timedelta
from typing import Any

import pytest
from textstyle_core.schemas.style_change import (
    StyleChangeConfig,
    StyleChangeNull,
    StyleChangeNullStratum,
    StyleChangePayload,
)
from textstyle_core.style_change import config_sha256, scan

from .streams import REV, SHA, STEP, T0, event, profiles, selection, shift_texts, stream


def _scan(items: Any, sel: Any = None, **kw: Any) -> StyleChangePayload:
    n = len(items)
    return scan(
        items,
        sel or selection(n),
        importer="discord",
        file_sha256=SHA,
        parse_revision=REV,
        **kw,
    )


def _stats(p: StyleChangePayload) -> list[float | None]:
    return [b.statistic for b in p.boundaries]


def _null(cutoff: float, **kw: Any) -> StyleChangeNull:
    stratum = StyleChangeNullStratum(
        length_band="medium",
        min_eligible_boundaries=1,
        max_eligible_boundaries=100,
        min_reference_windows=8,
        n_histories=3,
        n_authors=3,
        cutoff=cutoff,
        maxima=(0.2, 0.3, cutoff),
    )
    fields: dict[str, Any] = {
        "run_id": "synthetic-test-null",
        "population": "synthetic steady profile-A streams (test only)",
        "config_sha256": config_sha256(StyleChangeConfig()),
        "strata": (stratum,),
    } | kw
    return StyleChangeNull(**fields)


SHIFT = _scan(stream(shift_texts()))


def test_known_shift_after_window_14_is_localized_with_its_source_anchors() -> None:
    p = SHIFT
    assert p.counts.n_reference_windows == 8 and p.counts.n_scan_windows == 16
    assert all(w.n_messages == 8 for w in p.windows)
    loc = p.localization
    assert loc is not None and loc.status == "localized"
    # Median of four windows: the boundary one before the shift scores about the same; the
    # near-peak region holds the true boundary and the earliest equal peak is the estimate.
    assert loc.region_first <= 15 <= loc.region_last
    assert abs(loc.peak_boundary - 15) <= 1 and loc.width_windows <= 4
    assert p.windows[14].last_ref.row_index == 119 and p.windows[15].first_ref.row_index == 120
    assert p.scan_value is not None and p.scan_value > 4 * max(
        s for b in p.boundaries if abs(b.index - 15) > 3 for s in [b.statistic] if s is not None
    )
    # No calibration has passed the gate: the claim is off and the outcome abstains.
    assert p.claim_enabled is False and p.exploratory is True
    assert p.outcome == "abstain" and p.abstentions == ("null_not_calibrated",)
    assert p.null_score is None and loc.coverage_claim is False and loc.margin_windows is None
    assert set(p.excluded_from) == {"comparison_verdict", "comparison_report"}


def test_scan_replay_is_deterministic() -> None:
    again = _scan(stream(shift_texts()))
    assert again.model_dump(mode="json") == SHIFT.model_dump(mode="json")


def test_altered_times_with_the_same_order_give_identical_text_scores() -> None:
    rng = random.Random(4)
    steps = [timedelta(minutes=rng.randint(1, 3000)) for _ in range(192)]
    times = [T0 + sum(steps[: i + 1], timedelta(0)) for i in range(192)]
    items = stream(shift_texts(), lambda i: times[i])
    sel = selection(192).model_copy(
        update={
            "reference_end_utc": times[63] + timedelta(seconds=1),
            "end_utc": times[-1] + timedelta(hours=1),
        }
    )
    p = _scan(items, sel)
    assert _stats(p) == _stats(SHIFT)
    assert [w.row_indices for w in p.windows] == [w.row_indices for w in SHIFT.windows]


def test_scan_controls_cannot_change_the_reference_fit() -> None:
    """Changing the scan end, scan-interval text or the assumed-time policy for scan rows keeps
    every reference window and its standardized summary exactly as before."""
    texts = shift_texts()
    other = texts[:64] + profiles(128, lambda i: ("B", "office", 0.0))
    shorter = selection(192).model_copy(update={"end_utc": T0 + 150 * STEP})
    items = stream(texts)
    assumed = [
        (event(e.ref.row_index, e.timestamp.utc, status="assumed"), t) if i >= 64 else (e, t)
        for i, (e, t) in enumerate(items)
    ]
    runs = [
        _scan(stream(other)),
        _scan(items, shorter),
        _scan(assumed, selection(192, include_assumed=False)),
        _scan(assumed, selection(192, include_assumed=True)),
    ]
    ref = [w for w in SHIFT.windows if w.role == "reference"]
    for p in runs:
        assert [w for w in p.windows if w.role == "reference"] == ref
        assert p.length_band == SHIFT.length_band
    assert runs[2].counts.n_scan_windows == 0 and runs[2].abstentions[0] == "insufficient_scan"
    assert dict(runs[2].counts.n_excluded)["assumed_time"] == 128
    assert _stats(runs[3]) == _stats(SHIFT)


def test_steady_style_and_topic_only_change_stay_far_below_a_style_shift() -> None:
    steady = _scan(stream(profiles(192, lambda i: ("A", "harbour", 0.0)))).scan_value
    topic = _scan(
        stream(profiles(192, lambda i: ("A", "harbour" if i < 120 else "office", 0.0)))
    ).scan_value
    assert steady is not None and topic is not None and SHIFT.scan_value is not None
    assert max(steady, topic) < SHIFT.scan_value / 4


def test_gradual_drift_is_scanned_without_a_sharp_region() -> None:
    drift = _scan(
        stream(profiles(192, lambda i: ("A", "harbour", min(1.0, max(0.0, (i - 64) / 128)))))
    )
    assert drift.scan_value is not None and SHIFT.scan_value is not None
    assert drift.scan_value < SHIFT.scan_value
    assert drift.outcome == "abstain"


def test_long_gap_makes_boundaries_ineligible_and_can_block_the_scan() -> None:
    texts = shift_texts()
    gap = [T0 + i * STEP + (timedelta(days=200) if i >= 120 else timedelta(0)) for i in range(192)]
    sel = selection(192).model_copy(update={"end_utc": gap[-1] + timedelta(hours=1)})
    p = _scan(stream(texts, lambda i: gap[i]), sel)
    gapped = [b.index for b in p.boundaries if b.ineligible_reason == "gap"]
    assert gapped == list(range(12, 19))  # every boundary whose 8 windows span the gap
    assert _stats(p) == _stats(SHIFT)  # the statistic itself ignores times
    every = [T0 + i * timedelta(days=100) for i in range(192)]
    sel_all = selection(192).model_copy(
        update={"reference_end_utc": every[64], "end_utc": every[-1] + timedelta(days=1)}
    )
    blocked = _scan(stream(texts, lambda i: every[i]), sel_all)
    assert blocked.outcome == "abstain" and "gap_across_candidate" in blocked.abstentions
    assert blocked.scan_value is None and blocked.localization is None


def test_sparse_samples_abstain_on_insufficient_reference() -> None:
    p = _scan(stream(shift_texts(40, 30)), selection(40, ref=20))
    assert p.abstentions[0] == "insufficient_reference"
    assert p.boundaries == () and p.scan_value is None


def test_tie_at_the_peak_boundary_is_unlocalizable() -> None:
    assert SHIFT.localization is not None
    b = SHIFT.localization.peak_boundary
    last, first = SHIFT.windows[b - 1].last_ref.row_index, SHIFT.windows[b].first_ref.row_index
    times = [T0 + i * STEP for i in range(192)]
    times[first] = times[last]
    p = _scan(stream(shift_texts(), lambda i: times[i]))
    assert p.localization is not None and p.localization.status == "unresolved_chronology"
    assert "unresolved_chronology" in p.abstentions
    assert _stats(p) == _stats(SHIFT)


def test_duplicate_export_rows_are_excluded_as_repeats() -> None:
    items = stream(shift_texts())
    dup = items + [(event(1000 + i, e.timestamp.utc), t) for i, (e, t) in enumerate(items)]
    p = _scan(dup)
    assert dict(p.counts.n_excluded)["repeated"] == 192
    assert _stats(p) == _stats(SHIFT)


def test_shuffled_rows_with_preserved_timestamps_give_the_same_scan() -> None:
    items = stream(shift_texts())
    rows = list(range(192))
    random.Random(9).shuffle(rows)
    shuffled = [(event(rows[i], e.timestamp.utc), t) for i, (e, t) in enumerate(items)]
    random.Random(10).shuffle(shuffled)
    p = _scan(shuffled)
    assert _stats(p) == _stats(SHIFT)


def test_competing_regions_abstain_on_localization() -> None:
    texts = profiles(256, lambda i: ("A" if i < 96 or 160 <= i < 200 else "B", "harbour", 0.0))
    p = _scan(stream(texts), selection(256))
    assert p.localization is not None and p.localization.status == "ambiguous_peaks"
    assert "ambiguous_peaks" in p.abstentions


def test_counts_partition_exclusions_undated_and_assumed() -> None:
    items = stream(shift_texts())
    extra = [
        (event(500, None), "an undated synthetic line that has no time at all"),
        (event(501, T0 + timedelta(minutes=1), status="assumed"), "assumed synthetic line"),
        (event(502, T0 - timedelta(days=1)), "a synthetic line before the range starts"),
        (event(503, T0 + timedelta(minutes=2), exclusion="media"), "<attachment>"),
        (event(504, T0 + timedelta(minutes=3), exclusion="bot"), "synthetic bot notice"),
    ]
    p = _scan(items + extra)
    c = p.counts
    assert c.n_account_messages == 197 and c.n_outside_range == 1
    assert dict(c.n_excluded) == {"undated": 1, "assumed_time": 1, "media": 1, "bot": 1}
    assert _stats(p) == _stats(SHIFT)


def test_null_calibration_decides_only_when_supplied_and_matching() -> None:
    shift = _scan(stream(shift_texts()), null=_null(1.0))
    assert shift.outcome == "possible_style_change" and shift.abstentions == ()
    assert shift.null_run_id == "synthetic-test-null" and shift.null_score == 0.0
    steady = _scan(stream(profiles(192, lambda i: ("A", "harbour", 0.0))), null=_null(1.0))
    assert steady.outcome in ("no_supported_change", "abstain")
    long_band = _null(1.0).model_copy(
        update={"strata": (_null(1.0).strata[0].model_copy(update={"length_band": "long"}),)}
    )
    other = _scan(stream(shift_texts()), null=long_band)
    assert other.outcome == "abstain" and "unsupported_length_band" in other.abstentions
    with pytest.raises(ValueError, match="another config"):
        _scan(stream(shift_texts()), null=_null(1.0, config_sha256="0" * 64))


def test_payload_never_holds_message_text() -> None:
    body = SHIFT.model_dump_json()
    assert not any(t in body for t in shift_texts() if len(t) > 20)
    assert "harbour-desk" not in body
