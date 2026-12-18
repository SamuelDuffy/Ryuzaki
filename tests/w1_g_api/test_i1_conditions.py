"""I1 (schema 1.4): ELUB bounds, Cllr split, R7 mismatch cells, not-validated registers, the
long time-gap rule and the language check. Synthetic numbers and text only."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, cast

import numpy as np
import pandas as pd
import pytest
from pydantic import TypeAdapter, ValidationError
from textstyle_api.scoring_wiring import (
    LIMITATIONS,
    LuarPipeline,
    bound_for,
    mostly_non_english,
    time_gap_days,
)
from textstyle_core.calibration import cllr, cllr_min_exact, elub
from textstyle_core.schemas import ComparisonReport, Corpus, Message, MismatchCell, QualityReport
from textstyle_eval.case_validation import (
    language_cell,
    long_gap_evidence,
    lr_bounds,
    mismatch_cells,
)

from .test_case_validation import _powered_tables, _tables
from .test_scoring_wiring import Pipeline, _bundle, _forum, _StubScorer

SRC = "artifacts/analyses/synthetic"


def _rate(k: int, n: int) -> dict[str, Any]:
    return {
        "value": k / n,
        "ci_lower": 0.0,
        "ci_upper": min(1.0, k / n + 0.05),
        "numerator": k,
        "denominator": n,
    }


def _side(n_auth: int, n: int = 100, inc: int = 2) -> dict[str, Any]:
    return {
        "n_authors": n_auth,
        "n_pairs": n,
        "supports": _rate(n - 10 - inc, n),
        "inconclusive": _rate(10, n),
        "inconsistent": _rate(inc, n),
    }


def _diff(n_auth: int, n: int = 100, fs: int = 2) -> dict[str, Any]:
    """Different-author rates: `fs` false SUPPORTS."""
    return {
        "n_authors": n_auth,
        "n_pairs": n,
        "supports": _rate(fs, n),
        "inconclusive": _rate(10, n),
        "inconsistent": _rate(n - 10 - fs, n),
    }


def _r7(**c: Any) -> dict[str, Any]:
    return {
        "axis": "time_gap",
        "register": "forum",
        "cllr": None,
        "same_author": None,
        "different_author": None,
        **c,
    }


def _matrix() -> dict[str, Any]:
    """A synthetic R7 matrix in the artifact's shape."""
    return {
        "profile": "synthetic",
        "cells": [
            _r7(
                axis="baseline",
                cell="all answered sizes",
                status="validated",
                same_author=_side(100),
                different_author=_diff(100),
            ),
            _r7(
                axis="short_questioned",
                cell="q=5",
                status="not validated",
                same_author=_side(100),
                different_author=_diff(100),
            ),
            _r7(cell="<7d", status="validated", same_author=_side(90), different_author=_diff(90)),
            _r7(cell="7-30d", status="insufficient authors", different_author=_diff(5)),
            _r7(cell=">18mo", status="insufficient authors"),
            _r7(
                register="irc",
                cell="<7d",
                status="validated",
                same_author=_side(50),
                different_author=_diff(50),
            ),
            *(
                _r7(
                    register="irc",
                    cell=f"B{i} {b}",
                    status="validated",
                    same_author=_side(150, 150, 3),
                    different_author=_diff(150, 150),
                )
                for i, b in enumerate(["<7d", "7-30d", "1-6mo", "6-18mo"])
            ),
            _r7(
                register="irc",
                cell="B4 >18mo",
                status="not validated",
                same_author=_side(140, 140, 13),
                different_author=_diff(150),
            ),
            _r7(
                register="email",
                axis="baseline",
                cell="all answered sizes",
                status="insufficient authors",
                same_author=_side(18),
                different_author=_diff(18),
            ),
            {
                "axis": "non_english",
                "cell": "questioned or known writing not in English",
                "register": "any",
                "same_author": None,
                "different_author": None,
                "status": "insufficient authors",
            },
        ],
    }


# --- calibration ---------------------------------------------------------------------------


def test_cllr_split_parts_add_up_and_min_is_not_above_cllr() -> None:
    rng = np.random.default_rng(3)
    s = np.r_[rng.normal(1, 1, 40), rng.normal(-1, 1, 40)]
    y = np.r_[np.ones(40), np.zeros(40)].astype(int)
    assert 0.0 <= cllr_min_exact(s, y) <= cllr(s, y) + 1e-12
    t = _tables()[0]
    assert t["cllr_min"] is not None and t["cllr_cal"] is not None
    cal, tot, mn = cast(float, t["cllr_cal"]), cast(float, t["cllr"]), cast(float, t["cllr_min"])
    assert cal == pytest.approx(tot - mn)
    assert cal >= -1e-9


def test_elub_grows_with_data_and_needs_both_classes() -> None:
    rng = np.random.default_rng(0)

    def bound(n: int) -> tuple[float, float]:
        return elub(
            np.r_[rng.normal(3, 1, n), rng.normal(-3, 1, n)], np.r_[np.ones(n), np.zeros(n)]
        )

    small, big = bound(10), bound(1000)
    assert big[1] > small[1] and big[0] < small[0]
    with pytest.raises(ValueError):
        elub([1.0, 2.0], [1, 1])


def test_lr_bounds_pooled_and_per_condition_from_the_calibration_half() -> None:
    rng = np.random.default_rng(1)
    rows = []
    for k, q in ((10, 3), (10, 5), (25, 10)):
        for i in range(40):
            rows.append((rng.normal(2, 1), 1, f"a{i}", f"a{i}", k, q))
            rows.append((rng.normal(-2, 1), 0, f"a{i}", f"b{i}", k, q))
    cal = pd.DataFrame(rows, columns=["llr", "label", "author_a", "author_b", "k", "q"])
    b = lr_bounds(cal, min_questioned_messages=5, run_id="synthetic-val")
    assert b["pooled"]["condition_known_messages"] is None
    assert b["pooled"]["n_same_pairs"] == 80  # q=3 is below the policy minimum: left out
    assert [
        (c["condition_known_messages"], c["condition_questioned_messages"]) for c in b["conditions"]
    ] == [(10, 5), (25, 10)]
    cv = {"condition_known_messages": 25, "condition_questioned_messages": 10}
    assert bound_for(b, cv) == b["conditions"][1]
    assert (
        bound_for(b, {"condition_known_messages": 50, "condition_questioned_messages": 50})
        == (b["pooled"])
    )
    assert bound_for(b, None) == b["pooled"] and bound_for(None, cv) is None


# --- R7 cells --------------------------------------------------------------------------------


def test_r7_cells_become_schema_cells_with_their_own_rates() -> None:
    ta: TypeAdapter[Any] = TypeAdapter(MismatchCell)
    c = mismatch_cells(_matrix(), SRC, "forum")
    assert c["register"]["status"] == "validated"
    gap = [g["cell"] for g in c["time_gap"]]
    assert [g["status"] for g in gap] == [
        "validated",
        "not_validated",
        "no_data",
        "no_data",
        "no_data",
    ]
    assert gap[1]["reasons"] == ["too_few_validation_authors"]
    assert gap[1]["same_author"] is None and gap[1]["different_author"]["n_authors"] == 5
    assert c["short_questioned"]["reasons"] == ["error_rate_above_ceiling"]
    for x in [c["register"], c["short_questioned"], *gap]:
        ta.validate_python(x)
    # IRC has a dedicated gap run (B-bins): its > 18-month cell is used, not the generic one
    irc = mismatch_cells(_matrix(), SRC, "irc")
    assert irc["time_gap"][-1]["cell"]["status"] == "not_validated"
    assert irc["time_gap"][0]["cell"]["cell"] == "under 7 days"  # from the dedicated B0 run
    assert language_cell(_matrix(), SRC)["status"] == "no_data"
    ev = long_gap_evidence(_matrix())
    assert ev == [{"register": "irc", "n_authors": 140, **_rate(13, 140)}]


# --- pipeline --------------------------------------------------------------------------------


def _msgs(texts: list[str], slot: str, start: datetime | None) -> tuple[Corpus, QualityReport]:
    msgs = tuple(
        Message(
            message_id=f"{slot}{i}",
            author_id=slot,
            platform="upload",
            text=t,
            timestamp_utc=None if start is None else start + timedelta(hours=i),
        )
        for i, t in enumerate(texts)
    )
    q = QualityReport(
        eligible_messages=len(msgs), total_tokens=10 * len(msgs), n_windows=1, sufficient=True
    )
    return Corpus(corpus_id=slot, author_slot=slot, messages=msgs, source_dataset="test"), q


def _pipe(*, validated: bool = True, value: float = 0.9) -> LuarPipeline:
    b = _bundle()
    m = _matrix()
    forum = b["policies"]["forum"]  # type: ignore[index]
    cells = mismatch_cells(m, SRC, "forum" if validated else "email")
    cells["time_gap"] = mismatch_cells(m, SRC, "irc")["time_gap"]
    if not validated:
        cells["register"]["reasons"].append("support_threshold_above_lr_bound")
    forum["case_validation"] = _powered_tables()  # pass T03's rule (>= 30 authors per class)
    forum["lr_bounds"] = {
        "pooled": {
            "method": "elub",
            "lower": -1.5,
            "upper": 1.2,
            "source_run": "synthetic-val",
            "condition_known_messages": None,
            "condition_questioned_messages": None,
            "n_same_pairs": 50,
            "n_diff_pairs": 60,
            "n_authors": 30,
        },
        "conditions": [
            {
                "method": "elub",
                "lower": -1.1,
                "upper": 0.9,
                "source_run": "synthetic-val",
                "condition_known_messages": 10,
                "condition_questioned_messages": 5,
                "n_same_pairs": 20,
                "n_diff_pairs": 25,
                "n_authors": 20,
            },
        ],
    }
    forum["mismatch"] = cells
    b["conditions"] = {
        "source_analysis": SRC,
        "language_cell": language_cell(m, SRC),
        "long_gap_days": 547.0,
        "long_gap_evidence": long_gap_evidence(m),
    }
    return Pipeline(b, _StubScorer(value), "test-profile")


T0 = datetime(2020, 1, 1, tzinfo=UTC)


def _case(pipe: LuarPipeline, gap_days: float | None, n_q: int = 8) -> ComparisonReport:
    a, qa = _msgs([_forum(i) for i in range(20)], "A", None if gap_days is None else T0)
    start = None if gap_days is None else T0 + timedelta(days=gap_days)
    b, qb = _msgs([_forum(i + 100) for i in range(n_q)], "B", start)
    return pipe(a, qa, b, qb)


@pytest.mark.parametrize("value", [0.95, 0.05, 0.55])
def test_not_validated_register_never_decides_but_keeps_lr_and_bound(value: float) -> None:
    rep = _case(_pipe(validated=False, value=value), None)
    assert rep.decision == "INCONCLUSIVE"
    assert rep.abstention_reason == "not_validated_register"
    assert rep.log10_likelihood_ratio is not None
    assert rep.log10_lr_bounds is not None and rep.log10_lr_bounds.upper == 0.9  # 10x5 condition
    cells = rep.mismatch_conditions or []
    assert cells[0].axis == "register" and cells[0].status == "not_validated"
    note = next(x for x in rep.limitations if x.startswith("Not validated for this condition"))
    assert "18 people per class" in note and "above the largest log10 LR" in note


def test_not_validated_register_keeps_a_too_little_text_reason() -> None:
    rep = _case(_pipe(validated=False), None, n_q=3)
    assert rep.abstention_reason == "insufficient_questioned_text"


def test_validated_register_is_unchanged_and_reports_its_bound() -> None:
    rep = _case(_pipe(value=0.9), None)
    assert rep.decision == "SUPPORTS" and rep.log10_lr_bounds is not None
    assert rep.log10_likelihood_ratio is not None
    # LR 4.0 is far outside [-1.1, 0.9]: reported, never capped
    assert rep.log10_likelihood_ratio == 4.0
    # 8 questioned messages: the 5-questioned cell applies; no timestamps, so no gap cell
    assert [c.axis for c in rep.mismatch_conditions or []] == ["short_questioned"]


def test_long_gap_withholds_inconsistent_only() -> None:
    rep = _case(_pipe(value=0.05), 600)
    assert rep.decision == "INCONCLUSIVE" and rep.abstention_reason == "time_gap_not_validated"
    note = next(x for x in rep.limitations if x.startswith("Time gap"))
    assert "13 of 140 (9.3%" in note and SRC in note
    gap = [c for c in rep.mismatch_conditions or [] if c.axis == "time_gap"]
    assert gap[0].cell == "more than 18 months" and gap[0].status == "not_validated"
    # SUPPORTS is unaffected by a long gap
    assert _case(_pipe(value=0.95), 600).decision == "SUPPORTS"
    # a shorter gap keeps INCONSISTENT
    rep = _case(_pipe(value=0.05), 300)
    assert rep.decision == "INCONSISTENT"
    assert any(c.cell == "6 to 18 months" for c in rep.mismatch_conditions or [])


def test_time_gap_is_between_spans_and_needs_both_sides() -> None:
    def ms(days: list[float]) -> list[Message]:
        return [
            Message(
                message_id=str(d),
                author_id="x",
                platform="p",
                text="t",
                timestamp_utc=(T0 + timedelta(days=d)).replace(tzinfo=None),
            )
            for d in days
        ]

    assert time_gap_days(ms([0, 10]), ms([40, 50])) == 30.0
    assert time_gap_days(ms([40, 50]), ms([0, 10])) == 30.0  # questioned before known
    assert time_gap_days(ms([0, 50]), ms([10, 20])) == 0.0  # overlapping spans
    no_time = [Message(message_id="n", author_id="x", platform="p", text="t")]
    assert time_gap_days(ms([0]), no_time) is None


def test_non_english_input_is_inconclusive_before_scoring() -> None:
    es = [f"el perro {i} es muy grande y los gatos también están aquí" for i in range(20)]
    assert mostly_non_english(es) and not mostly_non_english([_forum(i) for i in range(5)])
    pipe = _pipe()
    a, qa = _msgs([_forum(i) for i in range(20)], "A", None)
    b, qb = _msgs(es[:8], "B", None)
    rep = pipe(a, qa, b, qb)
    assert rep.decision == "INCONCLUSIVE" and rep.abstention_reason == "language_not_validated"
    assert rep.log10_likelihood_ratio is None
    assert pipe.scorer.seen is None  # type: ignore[attr-defined]
    assert [c.status for c in rep.mismatch_conditions or []] == ["no_data"]


def test_schema_14_rules_and_old_reports_stay_readable() -> None:
    rep = _case(_pipe(value=0.9), None)
    old = rep.model_dump(exclude={"log10_lr_bounds", "mismatch_conditions"})
    old["schema_version"] = "1.3"
    for cv in [old["case_validation"]]:
        cv.pop("cllr_min"), cv.pop("cllr_cal")
    assert ComparisonReport.model_validate(old).log10_lr_bounds is None
    bad = rep.model_dump() | {"log10_likelihood_ratio": None}
    with pytest.raises(ValidationError, match="log10_lr_bounds requires"):
        ComparisonReport.model_validate(bad)


def test_r8_limitation_is_on_every_report() -> None:
    line = next(x for x in LIMITATIONS if "red-team R8" in x)
    assert "1 of 40 targets to 4 of 40" in line and "flagged none" in line


# --- T03: validation eligibility per condition (schema 1.5) ----------------------------------


def _states(rep: ComparisonReport) -> dict[str, Any]:
    assert rep.eligibility is not None
    return {c.condition: c for c in rep.eligibility.conditions}


def _dated(
    pipe: LuarPipeline, gap_days: float, *, undated_known: int = 0, n_q: int = 12
) -> ComparisonReport:
    """Known: 20 messages from T0 (the first `undated_known` carry no time); questioned: n_q
    messages from T0 + gap_days."""
    a, qa = _msgs([_forum(i) for i in range(20)], "A", T0)
    if undated_known:
        msgs = tuple(
            m.model_copy(update={"timestamp_utc": None}) if i < undated_known else m
            for i, m in enumerate(a.messages)
        )
        a = a.model_copy(update={"messages": msgs})
    b, qb = _msgs([_forum(i + 100) for i in range(n_q)], "B", T0 + timedelta(days=gap_days))
    return pipe(a, qa, b, qb)


def test_validated_conditions_carry_both_error_rates_with_source() -> None:
    rep = _dated(_pipe(value=0.95), 3)
    assert rep.decision == "SUPPORTS"
    st = _states(rep)
    assert {k: v.state for k, v in st.items()} == {
        "language": "validated",
        "genre_declaration": "validated",
        "calibration_population": "validated",
        "writing_register": "validated",
        "message_counts": "validated",
        "time_gap": "validated",
        "conversation": "validated",
    }
    reg = st["writing_register"]
    assert reg.source == SRC and reg.withholds == []
    assert reg.false_supports is not None and reg.false_inconsistent is not None
    assert (reg.false_supports.rate.numerator, reg.false_supports.rate.denominator) == (2, 100)
    assert reg.false_supports.n_authors == 100
    assert reg.false_inconsistent.rate.ci_upper is not None
    counts = st["message_counts"]  # 12 questioned: the case-validation table, not R7's q=5 cell
    assert counts.source == "synthetic-run" and counts.false_supports is not None
    gap = st["time_gap"]
    assert gap.false_inconsistent is not None and gap.false_inconsistent.n_authors == 150
    assert st["calibration_population"].source == "synthetic-val"
    assert rep.eligibility is not None and rep.eligibility.coverage_metadata


def test_long_gap_is_outside_validated_scope_and_withholds_inconsistent_only() -> None:
    rep = _dated(_pipe(value=0.05), 600)
    assert rep.decision == "INCONCLUSIVE" and rep.abstention_reason == "time_gap_not_validated"
    gap = _states(rep)["time_gap"]
    assert gap.state == "outside_validated_scope" and gap.reason == "error_rate_above_ceiling"
    assert gap.withholds == ["INCONSISTENT"]
    assert gap.false_inconsistent is not None
    assert (gap.false_inconsistent.rate.numerator, gap.false_inconsistent.n_authors) == (13, 140)
    assert _dated(_pipe(value=0.95), 600).decision == "SUPPORTS"


def test_missing_dates_are_unknown_case_conditions() -> None:
    rep = _case(_pipe(value=0.05), None, n_q=12)
    assert rep.decision == "INCONCLUSIVE" and rep.abstention_reason == "time_gap_unknown"
    gap = _states(rep)["time_gap"]
    assert gap.state == "unknown_case_conditions" and gap.reason == "dates_missing"
    assert "0 of 20 known and 0 of 12 questioned" in gap.detail
    assert any(x.startswith("Time gap: The time between") for x in rep.limitations)
    assert rep.log10_likelihood_ratio is not None  # the LR's population still applies
    assert _case(_pipe(value=0.95), None, n_q=12).decision == "SUPPORTS"


def test_partial_dates_bound_the_gap_from_above() -> None:
    # 5 of 20 known messages undated; dated spans 300 days apart: the true gap is 0-300 days,
    # and every bin up to 6-18 months is validated for eliminations.
    rep = _dated(_pipe(value=0.05), 300, undated_known=5)
    gap = _states(rep)["time_gap"]
    assert gap.state == "validated" and gap.reason == "dates_partial"
    assert "15 of 20 known and 12 of 12 questioned" in gap.detail
    assert rep.decision == "INCONSISTENT"
    # The same with a not-validated bin inside the range (> 18 months): unknown, withheld.
    rep = _dated(_pipe(value=0.05), 600, undated_known=5)
    gap = _states(rep)["time_gap"]
    assert gap.state == "unknown_case_conditions" and gap.reason == "dates_partial"
    assert rep.abstention_reason == "time_gap_unknown"
    # Fully dated in a gap bin without data: insufficient validation data.
    pipe = _pipe(value=0.05)
    pipe.bundle["policies"]["forum"]["mismatch"]["time_gap"][2]["cell"] = {
        "axis": "time_gap",
        "cell": "1 to 6 months",
        "writing_register": "forum",
        "source_analysis": SRC,
        "status": "no_data",
    }
    gap = _states(_dated(pipe, 60))["time_gap"]
    assert gap.state == "insufficient_validation_data" and gap.reason == "no_validation_pairs"
    assert gap.false_inconsistent is None and gap.withholds == ["INCONSISTENT"]


def test_short_gap_without_validation_renders_an_accurate_reason() -> None:
    """A fully dated 20-day gap in a bin with no validation pairs abstains with
    time_gap_not_validated; the rendered reason must not claim an 18-month gap or a measured
    long-gap failure, and the condition detail states the actual gap and the missing data."""
    from textstyle_api.report_format import REASON_TEXT, material_facts

    pipe = _pipe(value=0.05)
    pipe.bundle["policies"]["forum"]["mismatch"]["time_gap"][1]["cell"] = {
        "axis": "time_gap",
        "cell": "7 to 30 days",
        "writing_register": "forum",
        "source_analysis": SRC,
        "status": "no_data",
    }
    rep = _dated(pipe, 20)
    assert rep.decision == "INCONCLUSIVE" and rep.abstention_reason == "time_gap_not_validated"
    gap = _states(rep)["time_gap"]
    assert gap.state == "insufficient_validation_data" and gap.reason == "no_validation_pairs"
    facts = dict(material_facts(rep, None))
    reason = facts["reason"]
    assert reason == REASON_TEXT["time_gap_not_validated"]
    assert "18 months" not in reason and "more than" not in reason
    assert "too little data" in reason
    detail = next(v for k, v in facts.items() if k.endswith(".detail") and v == gap.detail)
    assert "about 1 months apart" in detail
    assert "No validation pairs exist for a gap of 7 to 30 days" in detail
    assert not any("18 months" in v for k, v in facts.items() if k.startswith("elig."))


def test_insufficient_register_withholds_both_and_keeps_the_lr() -> None:
    rep = _case(_pipe(validated=False, value=0.95), None)
    reg = _states(rep)["writing_register"]
    assert reg.state == "insufficient_validation_data"
    assert reg.reason == "too_few_validation_authors"
    assert reg.withholds == ["SUPPORTS", "INCONSISTENT"]
    assert reg.false_supports is not None and reg.false_supports.n_authors == 18
    assert rep.abstention_reason == "not_validated_register"
    assert rep.log10_likelihood_ratio is not None


@pytest.mark.parametrize("value", [0.95, 0.05])
def test_register_without_baseline_abstains_with_insufficient_data(value: float) -> None:
    """A register whose R7 baseline cell is missing (mismatch_cells gives a reasonless no_data
    cell) abstains with an explicit insufficient-data state; it must not crash scoring."""
    m = _matrix()
    m["cells"] = [
        c for c in m["cells"] if not (c["axis"] == "baseline" and c["register"] == "forum")
    ]
    pipe = _pipe(value=value)
    pipe.bundle["policies"]["forum"]["mismatch"]["register"] = mismatch_cells(m, SRC, "forum")[
        "register"
    ]
    assert pipe.bundle["policies"]["forum"]["mismatch"]["register"]["status"] == "no_data"
    rep = _dated(pipe, 3)
    assert rep.decision == "INCONCLUSIVE"
    assert rep.abstention_reason == "not_validated_register"
    reg = _states(rep)["writing_register"]
    assert reg.state == "insufficient_validation_data" and reg.reason == "no_validation_pairs"
    assert reg.withholds == ["SUPPORTS", "INCONSISTENT"]
    assert reg.false_supports is None and reg.false_inconsistent is None
    assert rep.log10_likelihood_ratio is not None
    assert (rep.mismatch_conditions or [])[0].status == "no_data"
    note = next(x for x in rep.limitations if x.startswith("Not validated for this condition"))
    assert "no validation pairs" in note and "insufficient validation data" in note


def test_short_questioned_cell_withholds_only_the_decision_it_fails() -> None:
    pipe = _pipe(value=0.95)
    short = pipe.bundle["policies"]["forum"]["mismatch"]["short_questioned"]
    short["different_author"] = _diff(100, 100, 9) | {
        "supports": {**_rate(9, 100), "ci_upper": 0.11}
    }
    rep = _case(pipe, None, n_q=8)
    counts = _states(rep)["message_counts"]
    assert counts.state == "outside_validated_scope" and counts.withholds == ["SUPPORTS"]
    assert rep.decision == "INCONCLUSIVE"
    assert rep.abstention_reason == "message_counts_not_validated"
    assert any(x.startswith("Not validated for this condition: Measured") for x in rep.limitations)


def _irc_case(confirmed: bool) -> tuple[ComparisonReport, LuarPipeline]:
    from .test_scoring_wiring import _irc

    pipe = _pipe(value=0.95)
    a, qa = _msgs([_irc(i) for i in range(20)], "A", None)
    b, qb = _msgs([_irc(i + 50) for i in range(12)], "B", None)
    return pipe(a, qa, b, qb, declared_register="forum", genre_confirmed=confirmed), pipe


def test_reliable_genre_disagreement_needs_confirmation() -> None:
    rep, pipe = _irc_case(False)
    assert rep.decision == "INCONCLUSIVE" and rep.abstention_reason == "genre_not_confirmed"
    assert rep.log10_likelihood_ratio is None and rep.calibration_population is None
    assert pipe.scorer.seen is None  # type: ignore[attr-defined]
    assert rep.eligibility is not None and rep.eligibility.genre_check is not None
    g = rep.eligibility.genre_check
    assert (g.declared, g.detected_known, g.detected_questioned) == ("forum", "irc", "irc")
    assert g.challenged and not g.confirmed
    st = _states(rep)
    assert st["genre_declaration"].state == "unknown_case_conditions"
    assert st["genre_declaration"].withholds == ["SUPPORTS", "INCONSISTENT"]
    assert st["calibration_population"].withholds == ["LIKELIHOOD_RATIO"]
    rep, _ = _irc_case(True)
    assert rep.decision == "SUPPORTS" and rep.log10_likelihood_ratio is not None
    assert rep.eligibility is not None and rep.eligibility.genre_check is not None
    assert rep.eligibility.genre_check.confirmed
    assert _states(rep)["genre_declaration"].reason == "confirmed_by_examiner"


def test_unreliable_genre_disagreement_does_not_challenge() -> None:
    from types import SimpleNamespace

    from textstyle_api.scoring_wiring import genre_check

    split = SimpleNamespace(known_register="forum", questioned_register="irc")
    assert not genre_check("forum", split, None, (20, 12), False)["challenged"]
    same = SimpleNamespace(known_register="irc", questioned_register="irc")
    assert genre_check("forum", same, None, (20, 12), False)["challenged"]
    assert not genre_check("forum", same, None, (20, 4), False)["challenged"]  # short side
    assert not genre_check("forum_technical", same, "irc", (20, 12), False)["challenged"]
    assert not genre_check(None, same, None, (20, 12), True)["confirmed"]


def test_legacy_profile_records_missing_coverage_and_decides_nothing() -> None:
    from .test_scoring_wiring import _bundle as synthetic_bundle

    pipe = Pipeline(synthetic_bundle(covered=False), _StubScorer(0.95), "test-profile")
    rep = _case(pipe, 30)
    assert rep.decision == "INCONCLUSIVE"
    assert rep.abstention_reason == "coverage_metadata_missing"
    assert rep.log10_likelihood_ratio is not None
    assert rep.eligibility is not None and not rep.eligibility.coverage_metadata
    st = _states(rep)
    assert st["writing_register"].reason == "coverage_metadata_missing"
    assert st["writing_register"].state == "insufficient_validation_data"
    assert st["time_gap"].reason == "coverage_metadata_missing"
    assert st["message_counts"].state == "insufficient_validation_data"  # no 1.2 tables


def test_schema_15_withholding_is_enforced_and_old_reports_load() -> None:
    rep = _dated(_pipe(value=0.95), 3)
    old = rep.model_dump(exclude={"eligibility"}) | {"schema_version": "1.4"}
    assert ComparisonReport.model_validate(old).eligibility is None
    bad = rep.model_dump()
    bad["eligibility"]["conditions"][0]["withholds"] = ["SUPPORTS"]
    with pytest.raises(ValidationError, match="eligibility withholds SUPPORTS"):
        ComparisonReport.model_validate(bad)
    bad = rep.model_dump()
    bad["eligibility"]["conditions"][0]["withholds"] = ["LIKELIHOOD_RATIO"]
    with pytest.raises(ValidationError, match="withholds the likelihood ratio"):
        ComparisonReport.model_validate(bad)


def test_direct_comparison_genre_confirmation_round_trip(
    make_client: Any,
) -> None:
    """API: a reliably challenged declaration gives genre_not_confirmed with no LR; the same
    comparison sent with the confirmation is scored and records it; a confirmation that names
    another genre is refused."""
    from textstyle_api.scoring import MockScorer, ModelProfile

    from .test_scoring_wiring import _irc

    pipe = _pipe(value=0.95)
    real = ModelProfile("real", "test-profile", False, "synthetic", MockScorer(), pipeline=pipe)
    c = make_client(profiles={"real": real})

    def chat(speaker: str, texts: list[str]) -> bytes:
        lines = [
            f"[2026-01-01 10:{i // 60:02d}:{i % 60:02d}] {speaker}: {t}"
            for i, t in enumerate(texts)
        ]
        return ("\n".join(lines) + "\n").encode()

    files = {
        "file_a": ("a.txt", chat("Ana Synth", [_irc(i) for i in range(20)]), "text/plain"),
        "file_b": ("b.txt", chat("Cy Synth", [_irc(i + 50) for i in range(12)]), "text/plain"),
    }
    form = {
        "speaker_a": "Ana Synth",
        "speaker_b": "Cy Synth",
        "model_profile": "real",
        "writing_register": "forum",
    }

    def run(**extra: str) -> Any:
        r = c.post("/v1/comparisons", files=files, data=form | extra)
        return r if r.status_code != 201 else c.get(f"/v1/comparisons/{r.json()['job_id']}/report")

    body = run().json()
    assert body["report"]["abstention_reason"] == "genre_not_confirmed"
    assert body["report"]["log10_likelihood_ratio"] is None
    assert body["evidence"]["genre_confirmed"] is None
    body = run(confirm_declared_register="forum").json()
    assert body["report"]["log10_likelihood_ratio"] is not None
    assert body["report"]["eligibility"]["genre_check"]["confirmed"] is True
    assert body["evidence"]["genre_confirmed"] == "forum"
    r = run(confirm_declared_register="irc")
    assert r.status_code == 422 and r.json()["code"] == "genre_not_declared"


# --- T03 x T07: evidence-quality checks as eligibility ----------------------------------------


def _issue(code: str, effect: str, side: str = "across") -> dict[str, Any]:
    return {
        "code": code,
        "severity": "review",
        "effect": effect,
        "side": side,
        "counts": {},
        "message": "synthetic",
        "effect_text": f"Synthetic effect sentence for {code}.",
    }


def _apply(
    rep: ComparisonReport, issues: list[dict[str, Any]], reviewed: set[str] | None = None
) -> ComparisonReport:
    from textstyle_api.eligibility import apply_evidence

    return ComparisonReport.model_validate(apply_evidence(rep.model_dump(), issues, reviewed))


def test_not_comparable_evidence_withholds_decision_and_lr() -> None:
    rep = _apply(_dated(_pipe(value=0.95), 3), [_issue("identical_evidence", "not_comparable")])
    assert rep.decision == "INCONCLUSIVE" and rep.abstention_reason == "evidence_not_comparable"
    assert rep.log10_likelihood_ratio is None and rep.log10_lr_bounds is None
    ev = _states(rep)["evidence_quality"]
    assert ev.state == "outside_validated_scope" and ev.reason == "identical_evidence"
    assert ev.withholds == ["SUPPORTS", "INCONSISTENT", "LIKELIHOOD_RATIO"]
    assert ev.false_supports is None and ev.false_inconsistent is None  # no rates invented
    assert any(
        x.startswith("Not validated for this condition: The evidence") for x in rep.limitations
    )


def test_undated_evidence_makes_a_dated_subsample_gap_unknown() -> None:
    base = _dated(_pipe(value=0.05), 3)
    assert base.decision == "INCONSISTENT"
    rep = _apply(base, [_issue("dates_partial", "conditions_unknown", "known")])
    gap = _states(rep)["time_gap"]
    assert gap.state == "unknown_case_conditions" and gap.reason == "dates_partial"
    assert rep.decision == "INCONCLUSIVE" and rep.abstention_reason == "time_gap_unknown"
    assert rep.log10_likelihood_ratio is not None
    # A gap already bounded from partial dates keeps its state.
    bounded = _dated(_pipe(value=0.05), 300, undated_known=5)
    rep = _apply(bounded, [_issue("dates_partial", "conditions_unknown", "known")])
    assert _states(rep)["time_gap"].reason == "dates_partial" and rep.decision == "INCONSISTENT"


def test_unreviewed_similarity_and_sample_issues_add_caveats_only() -> None:
    base = _dated(_pipe(value=0.95), 3)
    issues = [
        _issue("copied_text", "may_inflate_similarity"),
        _issue("duplicate_messages", "distorts_sample", "known"),
        _issue("unbalanced_writing", "outside_scope_possible"),
    ]
    rep = _apply(base, issues)
    assert rep.decision == "SUPPORTS"
    caveats = [x for x in rep.limitations if x.startswith("Evidence check (")]
    assert len(caveats) == 3
    assert any("copied_text, not reviewed" in x for x in caveats)
    assert any("unbalanced_writing" in x and "within a validated condition" in x for x in caveats)
    rep = _apply(base, issues, {"copied_text", "duplicate_messages"})
    assert [x for x in rep.limitations if x.startswith("Evidence check (")] == [
        c for c in caveats if "unbalanced" in c
    ]


def test_api_identical_evidence_is_not_comparable(make_client: Any) -> None:
    from textstyle_api.scoring import MockScorer, ModelProfile

    pipe = _pipe(value=0.95)
    real = ModelProfile("real", "test-profile", False, "synthetic", MockScorer(), pipeline=pipe)
    c = make_client(profiles={"real": real})
    lines = [f"[2026-01-01 10:00:{i:02d}] Ana Synth: {_forum(i)}" for i in range(20)]
    same = ("\n".join(lines) + "\n").encode()
    other = same.replace(b"Ana Synth", b"Cy Synth")
    r = c.post(
        "/v1/comparisons",
        files={"file_a": ("a.txt", same, "text/plain"), "file_b": ("b.txt", other, "text/plain")},
        data={"speaker_a": "Ana Synth", "speaker_b": "Cy Synth", "model_profile": "real"},
    )
    assert r.status_code == 201, r.text
    body = c.get(f"/v1/comparisons/{r.json()['job_id']}/report").json()
    assert body["report"]["abstention_reason"] == "evidence_not_comparable"
    assert body["report"]["log10_likelihood_ratio"] is None
    codes = {i["code"] for i in body["evidence"]["evidence_quality"]["issues"]}
    assert "identical_evidence" in codes
