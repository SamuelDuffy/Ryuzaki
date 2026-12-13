"""Schema 1.2 case-condition validation: tables (textstyle_eval) + per-case lookup (API)."""

from __future__ import annotations

from typing import Any

import pandas as pd
import pytest
from textstyle_api.scoring_wiring import LuarPipeline, lookup
from textstyle_core.schemas import CaseValidation
from textstyle_eval.case_validation import condition_tables

from .test_scoring_wiring import _bundle, _forum, _side, _StubScorer


def _preds() -> pd.DataFrame:
    rows = []
    for k in (10, 25):
        for q in (3, 5, 10):
            for i in range(12):
                a, b = f"s{i}", f"d{i}"
                # same author: 6 strong (SUPPORTS), 4 middle, 2 below -1 (INCONSISTENT, misleading)
                same = 2.0 if i < 6 else (0.5 if i < 10 else -2.0)
                rows.append((k, None if q == k else q, 1, a, a, same))
                # different authors: none reach SUPPORTS; two have LR > 1 (misleading)
                rows.append((k, None if q == k else q, 0, a, b, 0.5 if i < 2 else -2.0))
    return pd.DataFrame(
        rows,
        columns=["messages_per_side", "questioned_size", "label", "author_a", "author_b", "score"],
    )


def _tables() -> list[dict[str, object]]:
    return condition_tables(
        _preds(),
        support_log10_lr=1.0,
        inconsistent_log10_lr=-1.0,
        min_questioned_messages=5,
        register="forum",
        population="synthetic forum population",
        run_id="synthetic-run",
    )


def _powered_tables() -> list[dict[str, object]]:
    """Tables that pass T03's rule: 40 authors per class (at least 30) and no false SUPPORTS
    or false INCONSISTENT, so both upper bounds are 1 - 0.025^(1/40), about 8.8% (at most 10%)."""
    rows = []
    for k in (10, 25):
        for q in (5, 10):
            for i in range(40):
                a, b = f"s{i}", f"d{i}"
                rows.append((k, None if q == k else q, 1, a, a, 2.0 if i < 30 else 0.5))
                rows.append((k, None if q == k else q, 0, a, b, -2.0 if i < 30 else 0.5))
    preds = pd.DataFrame(
        rows,
        columns=["messages_per_side", "questioned_size", "label", "author_a", "author_b", "score"],
    )
    return condition_tables(
        preds,
        support_log10_lr=1.0,
        inconsistent_log10_lr=-1.0,
        min_questioned_messages=5,
        register="forum",
        population="synthetic forum population",
        run_id="synthetic-run",
    )


def test_tables_count_decisions_and_bound_zero_rates() -> None:
    t = _tables()
    assert {(x["condition_known_messages"], x["condition_questioned_messages"]) for x in t} == {
        (10, 5),
        (10, 10),
        (25, 5),
        (25, 10),
    }  # q=3 is below the policy minimum: always INCONCLUSIVE, so no table
    cv = CaseValidation.model_validate(
        {**t[0], "case_known_messages": 10, "case_questioned_messages": 5, "note": "n"}
    )
    s, d = cv.same_author, cv.different_author
    assert (s.supports.numerator, s.inconclusive.numerator, s.inconsistent.numerator) == (6, 4, 2)
    assert s.misleading_lr.numerator == 2 and s.n_authors == 12
    assert d.supports.value == 0.0 and d.misleading_lr.numerator == 2
    # 0 of 12 authors: exact one-sided bound, not a collapsed [0, 0] bootstrap
    assert d.supports.ci_lower == 0.0
    assert d.supports.ci_upper == pytest.approx(1 - 0.025 ** (1 / d.n_authors))
    assert cv.cllr is not None


def test_lookup_never_reports_a_condition_with_more_text_than_the_case() -> None:
    t = _tables()
    c = lookup(t, 20, 8)
    assert c is not None
    assert (c["condition_known_messages"], c["condition_questioned_messages"]) == (10, 5)
    c = lookup(t, 25, 25)
    assert c is not None
    assert (c["condition_known_messages"], c["condition_questioned_messages"]) == (25, 10)
    assert lookup(t, 9, 25) is None and lookup(t, 25, 4) is None


def test_report_carries_case_validation_for_scored_cases_only() -> None:
    bundle = _bundle()
    bundle["policies"]["forum"]["case_validation"] = _tables()  # type: ignore[index]
    pipe = LuarPipeline(bundle, _StubScorer(0.9), "test-profile")
    a, qa = _side([_forum(i) for i in range(20)], "A")
    b, qb = _side([_forum(i + 100) for i in range(8)], "B")
    rep = pipe(a, qa, b, qb)
    assert rep.case_validation is not None
    assert rep.case_validation.validated_run == "synthetic-run"
    assert rep.case_validation.condition_known_messages == 10
    b3, qb3 = _side([_forum(i + 100) for i in range(3)], "B")
    assert pipe(a, qa, b3, qb3).case_validation is None


# --- T03: eligibility from the committed R7 matrix and the case-validation tables -------------

R7_MATRIX = "artifacts/analyses/r7_mismatch_matrix-7090ffa5/matrix.json"


def _r7() -> dict[str, object]:
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    return json.loads((root / R7_MATRIX).read_text())  # type: ignore[no-any-return]


def test_eligibility_rule_reproduces_r7_per_error_verdicts() -> None:
    """The API's per-error-type check (textstyle_api.eligibility) gives the verdicts R7 itself
    recorded for every cell that has them: the rule is copied, not re-tuned."""
    from textstyle_api import eligibility as elig
    from textstyle_eval.case_validation import decision_rule

    m = _r7()
    rule = decision_rule(m)
    assert rule == elig.R7_RULE
    checked = 0
    for c in m["cells"]:  # type: ignore[attr-defined]
        if "supports_validated" not in c:
            continue
        bad = elig.bad_types(c, rule, elig.BOTH)
        assert ("SUPPORTS" not in bad) == c["supports_validated"], (c["register"], c["cell"])
        assert ("INCONSISTENT" not in bad) == c["eliminations_validated"], (
            c["register"],
            c["cell"],
        )
        checked += 1
    assert checked >= 20
    with pytest.raises(ValueError, match="decision_rule"):
        decision_rule({"cells": []})


def test_message_counts_eligibility_cites_the_case_validation_table() -> None:
    bundle = _bundle()
    bundle["policies"]["forum"]["case_validation"] = _tables()  # type: ignore[index]
    pipe = LuarPipeline(bundle, _StubScorer(0.9), "test-profile")
    a, qa = _side([_forum(i) for i in range(20)], "A")
    b, qb = _side([_forum(i + 100) for i in range(12)], "B")
    rep = pipe(a, qa, b, qb)
    assert rep.eligibility is not None and rep.case_validation is not None
    counts = next(c for c in rep.eligibility.conditions if c.condition == "message_counts")
    # The synthetic tables have 12 authors per class, fewer than the rule's 30: the table is
    # cited (its run and rates) but cannot validate either decision.
    assert counts.source == "synthetic-run"
    assert counts.state == "insufficient_validation_data"
    assert counts.reason == "too_few_validation_authors"
    assert counts.withholds == ["SUPPORTS", "INCONSISTENT"]
    assert rep.decision == "INCONCLUSIVE"
    cv = rep.case_validation
    assert counts.false_supports is not None and counts.false_inconsistent is not None
    assert counts.false_supports.rate == cv.different_author.supports
    assert counts.false_supports.n_authors == cv.different_author.n_authors
    assert counts.false_inconsistent.rate == cv.same_author.inconsistent
    # A table with enough authors and low upper bounds validates both decisions.
    bundle["policies"]["forum"]["case_validation"] = _powered_tables()  # type: ignore[index]
    rep = LuarPipeline(bundle, _StubScorer(0.9), "test-profile")(a, qa, b, qb)
    assert rep.eligibility is not None
    counts = next(c for c in rep.eligibility.conditions if c.condition == "message_counts")
    assert counts.state == "validated" and counts.source == "synthetic-run"
    assert counts.withholds == [] and counts.false_supports is not None
    assert counts.false_supports.n_authors >= 30
    # No table at or below the case's sizes: insufficient, both decisions withheld.
    bundle["policies"]["forum"]["case_validation"] = []  # type: ignore[index]
    rep = LuarPipeline(bundle, _StubScorer(0.9), "test-profile")(a, qa, b, qb)
    counts = next(
        c
        for c in (rep.eligibility.conditions if rep.eligibility else [])
        if c.condition == "message_counts"
    )
    assert counts.state == "insufficient_validation_data"
    assert counts.reason == "no_matching_size_condition"
    assert rep.abstention_reason == "message_counts_not_validated"


COMMITTED_PROFILE = "artifacts/models/profile-luar-bac18e3a.json"


def _committed_profile() -> dict[str, Any]:
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    return json.loads((root / COMMITTED_PROFILE).read_text())  # type: ignore[no-any-return]


def _table(reg: dict[str, Any], k: int, q: int) -> dict[str, Any]:
    return next(
        t
        for t in reg["case_validation"]
        if (t["condition_known_messages"], t["condition_questioned_messages"]) == (k, q)
    )


def test_committed_forum_25_25_table_withholds_supports() -> None:
    """The committed profile's forum 25-known/25-questioned table measures false SUPPORTS with
    an upper 95% CI above the 10% ceiling: SUPPORTS is withheld there, INCONSISTENT is not, and
    the table's run stays the cited source."""
    from textstyle_api import eligibility as elig
    from textstyle_api.scoring_wiring import _counts_entry

    prof = _committed_profile()
    rule = prof["conditions"]["decision_rule"]
    forum = prof["registers"]["forum"]
    cv = _table(forum, 25, 25)
    assert cv["different_author"]["supports"]["ci_upper"] > rule["false_supports_upper_ci_max"]
    e = _counts_entry(None, cv, [], rule)
    assert e["state"] == "outside_validated_scope"
    assert e["reason"] == "error_rate_above_ceiling"
    assert e["withholds"] == ["SUPPORTS"]
    assert e["source"] == cv["validated_run"]
    assert e["false_supports"]["rate"] == cv["different_author"]["supports"]
    assert e["false_supports"]["n_authors"] == cv["different_author"]["n_authors"]
    assert elig.withhold("SUPPORTS", None, [e])[:2] == (
        "INCONCLUSIVE",
        "message_counts_not_validated",
    )
    assert elig.withhold("INCONSISTENT", None, [e])[:2] == ("INCONSISTENT", None)
    # The forum 10/10 table passes the same rule and stays validated.
    ten = _table(forum, 10, 10)
    ok = _counts_entry(None, ten, [], rule)
    assert ok["state"] == "validated" and ok["withholds"] == []
    assert ok["source"] == ten["validated_run"]


def test_underpowered_case_validation_table_withholds_both_decisions() -> None:
    """A table whose classes have fewer than 30 distinct authors validates neither decision,
    however low its measured rates."""
    from textstyle_api.scoring_wiring import _counts_entry

    rule = _committed_profile()["conditions"]["decision_rule"]
    cv = next(t for t in _tables() if t["condition_questioned_messages"] == 10)
    assert cv["same_author"]["n_authors"] < rule["min_distinct_authors_per_class"]  # type: ignore[index]
    e = _counts_entry(None, cv, [], rule)
    assert e["state"] == "insufficient_validation_data"
    assert e["reason"] == "too_few_validation_authors"
    assert e["withholds"] == ["SUPPORTS", "INCONSISTENT"]
    assert e["source"] == "synthetic-run"
    assert "30 per class" in e["detail"]
