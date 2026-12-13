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

from .test_case_validation import _tables
from .test_scoring_wiring import _bundle, _forum, _StubScorer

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
                different_author=_side(100),
            ),
            _r7(
                axis="short_questioned",
                cell="q=5",
                status="not validated",
                same_author=_side(100),
                different_author=_side(100),
            ),
            _r7(cell="<7d", status="validated", same_author=_side(90), different_author=_side(90)),
            _r7(cell="7-30d", status="insufficient authors", different_author=_side(5)),
            _r7(cell=">18mo", status="insufficient authors"),
            _r7(
                register="irc",
                cell="<7d",
                status="validated",
                same_author=_side(50),
                different_author=_side(50),
            ),
            _r7(
                register="irc",
                cell="B4 >18mo",
                status="not validated",
                same_author=_side(140, 140, 13),
                different_author=_side(150),
            ),
            _r7(
                register="email",
                axis="baseline",
                cell="all answered sizes",
                status="insufficient authors",
                same_author=_side(18),
                different_author=_side(18),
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
    assert irc["time_gap"][0]["cell"]["status"] == "no_data"  # no "B0 <7d" cell in this matrix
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
    forum["case_validation"] = _tables()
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
    return LuarPipeline(b, _StubScorer(value), "test-profile")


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
