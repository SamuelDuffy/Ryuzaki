"""Expected-information-gain ranking of candidate acquisitions (examination review ER06).

Pure computation over an `AcquisitionPlan` (the examiner's declared priors, outcome
probabilities and costs): no evidence, model or stored score is read. The formula, the
assumptions and the sensitivity sweep are stated in `textstyle_core.schemas.acquisitions`
(`FORMULA`, `ASSUMPTIONS`, `SWEEP_DESCRIPTION`) and returned with every ranking.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from .schemas.acquisitions import (
    SCORE_TIE,
    AcquisitionPlan,
    AcquisitionRanking,
    CandidateAcquisition,
    CandidateScore,
    OutcomeProbability,
    RankingReason,
    Stability,
)

Dist = list[float]
Likelihoods = list[list[float]]
"""`L[o][h]`: P(outcome o | hypothesis h), outcomes in the candidate's order, hypotheses in the
plan's prior order."""


def entropy_bits(p: Sequence[float]) -> float:
    return -math.fsum(x * math.log2(x) for x in p if x > 0.0)


def outcome_probabilities(prior: Sequence[float], lik: Likelihoods) -> list[float]:
    return [math.fsum(ph * row[h] for h, ph in enumerate(prior)) for row in lik]


def expected_information_gain(prior: Sequence[float], lik: Likelihoods) -> float:
    """H(p) - sum_o P(o) H(p(.|o)), in bits: the mutual information between the hypothesis and
    the candidate's outcome. Computed as sum_o sum_h p(h) P(o|h) log2(P(o|h) / P(o)), which is
    the same quantity, and clamped at 0 against rounding."""
    terms: list[float] = []
    for row, po in zip(lik, outcome_probabilities(prior, lik), strict=True):
        if po <= 0.0:
            continue
        terms += [
            ph * row[h] * math.log2(row[h] / po) for h, ph in enumerate(prior) if ph * row[h] > 0
        ]
    return max(math.fsum(terms), 0.0)


def _normalized(values: Sequence[float]) -> Dist:
    s = math.fsum(values)
    return [v / s for v in values]


def shifted(dist: Sequence[float], i: int, delta: float) -> Dist | None:
    """`dist` with entry `i` moved by `delta` (kept within 0 and 1) and the others rescaled in
    proportion so the total stays 1 (shared equally if they were all 0). None if nothing moves."""
    new = min(1.0, max(0.0, dist[i] + delta))
    if abs(new - dist[i]) <= 0.0:
        return None
    rest = 1.0 - dist[i]
    n_others = len(dist) - 1
    out: Dist = []
    for j, x in enumerate(dist):
        if j == i:
            out.append(new)
        elif rest > 0.0:
            out.append(x * (1.0 - new) / rest)
        else:
            out.append((1.0 - new) / n_others)
    return out


def ranks(scores: Sequence[float | None]) -> list[int | None]:
    """Competition ranks, highest score first; scores within `SCORE_TIE` share a rank. None
    (unranked) stays None."""
    vals = [s for s in scores if s is not None]
    return [None if s is None else 1 + sum(1 for t in vals if t > s + SCORE_TIE) for s in scores]


def _likelihoods(c: CandidateAcquisition, hids: list[str]) -> Likelihoods:
    """`L[o][h]`, each hypothesis's column renormalized to sum to exactly 1."""
    raw = [
        [next(x.probability for x in o.likelihoods if x.hypothesis_id == h) for h in hids]
        for o in c.outcomes
    ]
    cols = [_normalized([row[h] for row in raw]) for h in range(len(hids))]
    return [[cols[h][o] for h in range(len(hids))] for o in range(len(raw))]


def _with_column(lik: Likelihoods, h: int, col: Dist) -> Likelihoods:
    return [[col[o] if k == h else row[k] for k in range(len(row))] for o, row in enumerate(lik)]


def _reasons(
    plan: AcquisitionPlan, matrix_hypothesis_ids: list[str] | None, h0: float
) -> list[RankingReason]:
    hids = plan.hypothesis_ids()
    reasons: list[RankingReason] = []
    if matrix_hypothesis_ids is None:
        reasons.append("matrix_deleted")
    elif sorted(matrix_hypothesis_ids) != sorted(hids):
        reasons.append("hypotheses_changed")
    if len(hids) < 2:
        reasons.append("fewer_than_two_hypotheses")
    elif h0 <= 0.0:
        reasons.append("no_uncertainty")
    if not any(c.authorized for c in plan.candidates):
        reasons.append("no_authorized_candidates")
    return reasons


class _Scorer:
    """Scores (EIG / cost) of every candidate for given priors and likelihoods."""

    def __init__(self, plan: AcquisitionPlan, prior: Dist) -> None:
        hids = plan.hypothesis_ids()
        self.plan = plan
        self.prior = prior
        self.liks = [_likelihoods(c, hids) for c in plan.candidates]
        self.base = self.scores(prior)

    def score(self, a: int, prior: Dist, lik: Likelihoods) -> float | None:
        c = self.plan.candidates[a]
        return expected_information_gain(prior, lik) / c.cost if c.authorized else None

    def scores(self, prior: Dist) -> list[float | None]:
        return [self.score(a, prior, lik) for a, lik in enumerate(self.liks)]

    def sweep(self) -> list[tuple[str, list[int | None]]]:
        """The declared sweep, one input moved at a time (SWEEP_DESCRIPTION): each scenario's
        label (ids only) and the ranks it gives."""
        out: list[tuple[str, list[int | None]]] = []
        hids = self.plan.hypothesis_ids()
        for d in _deltas(self.plan.sweep.prior_delta):
            for h, hid in enumerate(hids):
                p2 = shifted(self.prior, h, d)
                if p2 is not None:
                    out.append((f"prior {hid} {d:+g}", ranks(self.scores(p2))))
        for a, c in enumerate(self.plan.candidates):
            if not c.authorized:
                continue
            for h, hid in enumerate(hids):
                col = [row[h] for row in self.liks[a]]
                for o, outcome in enumerate(c.outcomes):
                    for d in _deltas(self.plan.sweep.likelihood_delta):
                        col2 = shifted(col, o, d)
                        if col2 is None:
                            continue
                        s2 = list(self.base)
                        s2[a] = self.score(a, self.prior, _with_column(self.liks[a], h, col2))
                        label = f"{c.candidate_id} {outcome.outcome_id}|{hid} {d:+g}"
                        out.append((label, ranks(s2)))
        return out


def _deltas(delta: float) -> tuple[float, ...]:
    return (delta, -delta) if delta > 0.0 else ()


def rank_plan(
    plan: AcquisitionPlan,
    *,
    plan_revision: int,
    plan_sha256: str,
    matrix_hypothesis_ids: list[str] | None,
) -> AcquisitionRanking:
    """Rank the plan's authorized candidates and run its sensitivity sweep.

    `matrix_hypothesis_ids` are the hypotheses of the matrix now (None: the matrix was deleted);
    if they are not exactly the ones the priors name, there is no ranking."""
    hids = plan.hypothesis_ids()
    prior = _normalized([p.probability for p in plan.priors]) if hids else []
    h0 = entropy_bits(prior)
    reasons = _reasons(plan, matrix_hypothesis_ids, h0)
    if reasons:
        return AcquisitionRanking(
            case_id=plan.case_id,
            matrix_id=plan.matrix_id,
            plan_revision=plan_revision,
            plan_sha256=plan_sha256,
            sweep=plan.sweep,
            cost_unit=plan.cost_unit,
            status="inconclusive",
            reasons=tuple(reasons),
            prior_entropy_bits=h0 if hids else None,
            candidates=tuple(
                CandidateScore(candidate_id=c.candidate_id, authorized=c.authorized, cost=c.cost)
                for c in plan.candidates
            ),
        )
    sc = _Scorer(plan, prior)
    base_ranks = ranks(sc.base)
    scenarios = sc.sweep()
    out = [
        _candidate(a, c, sc, base_ranks[a], [(label, rs[a]) for label, rs in scenarios])
        for a, c in enumerate(plan.candidates)
    ]
    order = {c.candidate_id: i for i, c in enumerate(plan.candidates)}
    out.sort(key=lambda s: (s.rank is None, s.rank or 0, order[s.candidate_id]))
    return AcquisitionRanking(
        case_id=plan.case_id,
        matrix_id=plan.matrix_id,
        plan_revision=plan_revision,
        plan_sha256=plan_sha256,
        sweep=plan.sweep,
        cost_unit=plan.cost_unit,
        status="ready",
        scenarios=len(scenarios),
        prior_entropy_bits=h0,
        candidates=tuple(out),
    )


def _candidate(
    a: int,
    c: CandidateAcquisition,
    sc: _Scorer,
    rank: int | None,
    scenario_ranks: list[tuple[str, int | None]],
) -> CandidateScore:
    lik = sc.liks[a]
    probs = tuple(
        OutcomeProbability(outcome_id=o.outcome_id, probability=min(1.0, max(0.0, po)))
        for o, po in zip(c.outcomes, outcome_probabilities(sc.prior, lik), strict=True)
    )
    eig = expected_information_gain(sc.prior, lik)
    if rank is None:  # not authorized: its gain is shown, it is not ranked
        return CandidateScore(
            candidate_id=c.candidate_id,
            authorized=False,
            cost=c.cost,
            expected_information_gain_bits=eig,
            outcome_probabilities=probs,
        )
    seen = [rank] + [r for _, r in scenario_ranks if r is not None]
    changed = [label for label, r in scenario_ranks if r != rank]
    stability: Stability = "unstable" if changed else "stable"
    return CandidateScore(
        candidate_id=c.candidate_id,
        authorized=True,
        cost=c.cost,
        expected_information_gain_bits=eig,
        gain_per_cost=sc.base[a],
        rank=rank,
        outcome_probabilities=probs,
        stability=stability if scenario_ranks else "not_assessed",
        rank_min=min(seen),
        rank_max=max(seen),
        scenarios_changed=len(changed),
        first_change=changed[0] if changed else None,
    )
