"""ER06: expected-information-gain ranking of candidate acquisitions (pure computation).

The two acceptance fixtures are synthetic declared inputs
(`tests/fixtures/synthetic_only/acquisitions/`): a two-hypothesis case where one candidate
distinguishes the hypotheses and an equal-cost one is expected to give the same result under
both, and a three-hypothesis case whose ranking flips with the declared priors.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from textstyle_core.acquisitions import (
    entropy_bits,
    expected_information_gain,
    rank_plan,
    ranks,
    shifted,
)
from textstyle_core.schemas.acquisitions import (
    ASSUMPTIONS,
    BASIS_NOTE,
    FORMULA,
    AcquisitionPlan,
    AcquisitionRanking,
)

FIX = Path(__file__).resolve().parent / "fixtures" / "synthetic_only" / "acquisitions"
CASE = "0" * 32
MATRIX = "1" * 32


def _fixture(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIX / name).read_text(encoding="utf-8"))
    assert data["synthetic_only"] is True
    return data


def _plan(inputs: dict[str, Any], **over: Any) -> AcquisitionPlan:
    return AcquisitionPlan(case_id=CASE, matrix_id=MATRIX, matrix_revision=1, **{**inputs, **over})


def _rank(plan: AcquisitionPlan, hids: list[str] | None = None) -> AcquisitionRanking:
    return rank_plan(
        plan,
        plan_revision=1,
        plan_sha256="a" * 64,
        matrix_hypothesis_ids=plan.hypothesis_ids() if hids is None else hids,
    )


def _with_priors(inputs: dict[str, Any], priors: list[float]) -> dict[str, Any]:
    return {
        **inputs,
        "priors": [{"hypothesis_id": f"H{i + 1}", "probability": p} for i, p in enumerate(priors)],
    }


# -- formula ----------------------------------------------------------------------------------


def test_entropy_and_gain_match_the_documented_formula() -> None:
    assert entropy_bits([0.5, 0.5]) == pytest.approx(1.0)
    assert entropy_bits([1.0, 0.0]) == 0.0
    # A perfect test on a 50/50 question resolves it: one bit.
    assert expected_information_gain([0.5, 0.5], [[1.0, 0.0], [0.0, 1.0]]) == pytest.approx(1.0)
    # The same outcome probabilities under every hypothesis: nothing to learn.
    assert expected_information_gain([0.5, 0.5], [[0.95, 0.95], [0.05, 0.05]]) == 0.0
    # H(p) - sum_o P(o) H(p(.|o)) computed the long way equals the closed form.
    prior, lik = [0.3, 0.7], [[0.9, 0.2], [0.1, 0.8]]
    po = [sum(prior[h] * row[h] for h in range(2)) for row in lik]
    post = [[prior[h] * lik[o][h] / po[o] for h in range(2)] for o in range(2)]
    long = entropy_bits(prior) - sum(po[o] * entropy_bits(post[o]) for o in range(2))
    assert expected_information_gain(prior, lik) == pytest.approx(long)
    assert "EIG(a) = H(p) - sum_o P(o) H(p(.|o))" in FORMULA


def test_shift_keeps_a_distribution_and_ranks_share_ties() -> None:
    assert shifted([0.5, 0.4, 0.1], 1, 0.1) == pytest.approx(
        [0.5 * 0.5 / 0.6, 0.5, 0.1 * 0.5 / 0.6]
    )
    assert shifted([1.0, 0.0], 0, 0.1) is None  # already at the bound
    assert shifted([1.0, 0.0, 0.0], 0, -0.2) == pytest.approx([0.8, 0.1, 0.1])
    assert math.fsum(shifted([0.2, 0.3, 0.5], 2, -0.3) or []) == pytest.approx(1.0)
    assert ranks([0.5, None, 0.5, 0.7]) == [2, None, 2, 1]


# -- acceptance -------------------------------------------------------------------------------


def test_a_distinguishing_candidate_ranks_above_an_equal_cost_uninformative_one() -> None:
    fx = _fixture("two_hypotheses.json")
    r = _rank(_plan(fx["inputs"]))
    assert r.status == "ready" and r.observation_class == "derived_measurement"
    assert r.basis == "declared_probabilities" and r.basis_note == BASIS_NOTE
    by = {c.candidate_id: c for c in r.candidates}
    distinguishing, same = by[fx["distinguishing"]], by[fx["same_under_both"]]
    assert distinguishing.cost == same.cost
    assert distinguishing.rank == 1 and same.rank == 2
    assert same.expected_information_gain_bits == 0.0
    assert (distinguishing.expected_information_gain_bits or 0) > 0.5
    # The sweep cannot make "the same result under both" informative enough to overtake.
    assert distinguishing.stability == same.stability == "stable"
    assert r.scenarios > 0
    # The unauthorized candidate is listed with its gain but not ranked.
    off = by[fx["not_authorized"]]
    assert off.rank is None and off.gain_per_cost is None and off.stability == "not_assessed"
    assert r.candidates[-1].candidate_id == off.candidate_id


def test_changing_the_declared_priors_changes_the_ranking() -> None:
    fx = _fixture("prior_sensitive.json")
    inputs = fx["inputs"]
    order = []
    for priors in (fx["priors_favour_h1"], fx["priors_favour_h2"]):
        r = _rank(_plan(_with_priors(inputs, priors)))
        assert r.status == "ready"
        order.append([c.candidate_id for c in r.candidates if c.rank is not None])
        assert all(c.stability == "stable" for c in r.candidates)
    assert order[0] == ["A1", "A2"] and order[1] == ["A2", "A1"]


def test_a_near_tie_is_flagged_unstable_by_the_sweep() -> None:
    fx = _fixture("prior_sensitive.json")
    r = _rank(_plan(_with_priors(fx["inputs"], fx["priors_near_tie"])))
    by = {c.candidate_id: c for c in r.candidates}
    assert by["A1"].rank == 1 and by["A2"].rank == 2
    for c in by.values():
        assert c.stability == "unstable"
        assert c.rank_min == 1 and c.rank_max == 2
        assert c.scenarios_changed >= 1 and c.first_change
    assert by["A1"].first_change and by["A1"].first_change.startswith("prior H")


def test_no_sweep_is_not_assessed() -> None:
    fx = _fixture("two_hypotheses.json")
    r = _rank(_plan(fx["inputs"], sweep={"prior_delta": 0, "likelihood_delta": 0}))
    assert r.scenarios == 0
    assert {c.stability for c in r.candidates} == {"not_assessed"}


# -- inconclusive -----------------------------------------------------------------------------


def test_insufficient_inputs_are_inconclusive_not_ranked() -> None:
    fx = _fixture("two_hypotheses.json")
    plan = _plan(fx["inputs"])
    for hids, reason in ((None, "matrix_deleted"), (["H1", "H3"], "hypotheses_changed")):
        r = rank_plan(plan, plan_revision=1, plan_sha256="a" * 64, matrix_hypothesis_ids=hids)
        assert r.status == "inconclusive" and reason in r.reasons
        assert all(c.rank is None and c.gain_per_cost is None for c in r.candidates)
    certain = _rank(_plan(_with_priors(fx["inputs"], [1.0, 0.0])))
    assert certain.reasons == ("no_uncertainty",)
    off = [{**c, "authorized": False} for c in fx["inputs"]["candidates"]]
    assert _rank(_plan(fx["inputs"], candidates=off)).reasons == ("no_authorized_candidates",)
    one = {
        **fx["inputs"],
        "priors": [{"hypothesis_id": "H1", "probability": 1.0}],
        "candidates": [],
    }
    assert "fewer_than_two_hypotheses" in _rank(_plan(one)).reasons


# -- contract ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("patch", "message"),
    [
        (lambda d: d["priors"][0].update(probability=0.7), "priors do not sum to 1"),
        (lambda d: d["priors"].append(dict(d["priors"][0])), "more than once"),
        (
            lambda d: d["candidates"][0]["outcomes"][0]["likelihoods"].pop(),
            "one probability for each hypothesis",
        ),
        (
            lambda d: d["candidates"][0]["outcomes"][0]["likelihoods"][0].update(probability=0.2),
            "do not sum to 1",
        ),
        (lambda d: d["candidates"].append(dict(d["candidates"][0])), "duplicate candidate"),
        (lambda d: d["candidates"][0].update(cost=0), "greater than 0"),
    ],
)
def test_inconsistent_inputs_are_refused(patch: Any, message: str) -> None:
    inputs = json.loads(json.dumps(_fixture("two_hypotheses.json")["inputs"]))
    patch(inputs)
    with pytest.raises(ValidationError, match=message):
        _plan(inputs)


def test_every_assumption_is_stated() -> None:
    r = _rank(_plan(_fixture("two_hypotheses.json")["inputs"]))
    assert r.assumptions == ASSUMPTIONS and r.formula == FORMULA
    assert r.dependency_scoring == "not_available"
    assert any("ER09" in a for a in r.assumptions)
    assert "decision" in r.decision_note
