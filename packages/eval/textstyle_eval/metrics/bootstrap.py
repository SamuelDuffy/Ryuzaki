"""Author-grouped bootstrap CIs and paired model-vs-model bootstrap (CLAUDE.md rule 7).

GROUPING (a pair has two authors): authors are the resampling unit, as a vertex
("dyadic") bootstrap. Each replicate draws N authors with replacement from the N
distinct authors in the pair set; author i is drawn m_i times. Then:
  - a positive pair (same author a on both sides) is included m_a times;
  - a negative pair (authors a != b) is included m_a * m_b times.
So a pair enters only if all of its authors were drawn, and every pair that shares an
author moves with that author. Expected replicate size equals the original. This is
conservative when authors appear in few pairs: pure pair-level noise is weighted by
Var(m_a m_b) ~ 3 instead of 1, so CIs can be wider than necessary on sparse designs.

Replicates where the metric is not estimable (status != "ok", e.g. no negatives drawn)
are skipped and counted. If fewer than ``min_valid_fraction`` of replicates are valid,
or fewer than ``min_authors`` distinct authors exist, no CI is reported (ci = None) and
a warning says why. Intervals are percentile intervals.

All randomness comes from ``np.random.default_rng(seed)``.
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
from numpy.typing import NDArray
from textstyle_core.schemas.provenance import MetricRecord

from textstyle_eval.metrics._pairs import PairSet

MetricFn = Callable[[PairSet], MetricRecord]
Sampler = Callable[[np.random.Generator], NDArray[np.intp]]


def _author_sampler(pairs: PairSet) -> Sampler:
    authors, inv = np.unique(np.concatenate([pairs.author_a, pairs.author_b]), return_inverse=True)
    n = pairs.n_pairs
    ia, ib = inv[:n], inv[n:]
    same = ia == ib
    base = np.arange(n)

    def sample(rng: np.random.Generator) -> NDArray[np.intp]:
        m = np.bincount(rng.integers(0, authors.size, authors.size), minlength=authors.size)
        w = np.where(same, m[ia], m[ia] * m[ib])
        return np.repeat(base, w)

    return sample


def _iid_sampler(pairs: PairSet) -> Sampler:
    n = pairs.n_pairs

    def sample(rng: np.random.Generator) -> NDArray[np.intp]:
        return rng.integers(0, n, n)

    return sample


def _percentile_ci(values: NDArray[np.float64], level: float) -> tuple[float, float]:
    alpha = (1.0 - level) / 2.0
    lo, hi = np.quantile(values, [alpha, 1.0 - alpha])
    return float(lo), float(hi)


def _with_ci(
    rec: MetricRecord, ci: tuple[float, float] | None, method: str, warnings: list[str]
) -> MetricRecord:
    data = rec.model_dump()
    data["ci_lower"], data["ci_upper"] = ci if ci is not None else (None, None)
    data["estimation_method"] = method
    data["warnings"] = [*rec.warnings, *warnings]
    return MetricRecord.model_validate(data)


def _check_params(n_resamples: int, ci_level: float, min_valid_fraction: float) -> None:
    if n_resamples < 1:
        raise ValueError("n_resamples must be >= 1")
    if not 0.0 < ci_level < 1.0:
        raise ValueError("ci_level must be in (0, 1)")
    if not 0.0 < min_valid_fraction <= 1.0:
        raise ValueError("min_valid_fraction must be in (0, 1]")


def _run(
    pairs: PairSet,
    metric_fn: MetricFn,
    sampler: Sampler,
    method: str,
    extra_warnings: list[str],
    *,
    n_resamples: int,
    seed: int,
    ci_level: float,
    min_authors: int,
    min_valid_fraction: float,
) -> MetricRecord:
    _check_params(n_resamples, ci_level, min_valid_fraction)
    point = metric_fn(pairs)
    if point.result_status != "ok":
        return point
    if pairs.n_authors < min_authors:
        return _with_ci(
            point,
            None,
            method,
            [*extra_warnings, f"no CI: authors {pairs.n_authors} < min_authors {min_authors}"],
        )
    rng = np.random.default_rng(seed)
    values = []
    for _ in range(n_resamples):
        r = metric_fn(pairs.take(sampler(rng)))
        if r.result_status == "ok" and r.value is not None:
            values.append(r.value)
    k = len(values)
    desc = f"{method}; percentile {ci_level:g}; B={n_resamples}; valid={k}; seed={seed}"
    if k < min_valid_fraction * n_resamples:
        return _with_ci(
            point,
            None,
            desc,
            [
                *extra_warnings,
                f"no CI: only {k}/{n_resamples} replicates estimable "
                f"(< min_valid_fraction {min_valid_fraction:g})",
            ],
        )
    return _with_ci(point, _percentile_ci(np.asarray(values), ci_level), desc, extra_warnings)


def author_grouped_bootstrap(
    pairs: PairSet,
    metric_fn: MetricFn,
    *,
    n_resamples: int = 1000,
    seed: int,
    ci_level: float = 0.95,
    min_authors: int = 10,
    min_valid_fraction: float = 0.95,
) -> MetricRecord:
    """Point estimate from all pairs, CI from author-grouped (vertex) resampling."""
    return _run(
        pairs,
        metric_fn,
        _author_sampler(pairs),
        "author-grouped vertex bootstrap",
        [],
        n_resamples=n_resamples,
        seed=seed,
        ci_level=ci_level,
        min_authors=min_authors,
        min_valid_fraction=min_valid_fraction,
    )


def iid_pair_bootstrap(
    pairs: PairSet,
    metric_fn: MetricFn,
    *,
    n_resamples: int = 1000,
    seed: int,
    ci_level: float = 0.95,
    min_authors: int = 10,
    min_valid_fraction: float = 0.95,
) -> MetricRecord:
    """DIAGNOSTIC ONLY: i.i.d. pair resampling, which ignores author reuse.

    Exists to show how much author grouping changes the interval. Do not report it as
    the uncertainty of a TextStyle metric (outline 09A.7).
    """
    return _run(
        pairs,
        metric_fn,
        _iid_sampler(pairs),
        "i.i.d. pair bootstrap (diagnostic; ignores author dependence)",
        ["CI ignores author dependence; not for reporting"],
        n_resamples=n_resamples,
        seed=seed,
        ci_level=ci_level,
        min_authors=min_authors,
        min_valid_fraction=min_valid_fraction,
    )


def _check_aligned(a: PairSet, b: PairSet) -> None:
    if a.n_pairs != b.n_pairs:
        raise ValueError("paired bootstrap needs the same pairs for both models")
    same = (
        np.array_equal(a.labels, b.labels)
        and np.array_equal(a.author_a, b.author_a)
        and np.array_equal(a.author_b, b.author_b)
        and a.slice == b.slice
    )
    pa, pb = a.pair_ids, b.pair_ids
    if (pa is None) != (pb is None) or (
        pa is not None and pb is not None and not np.array_equal(pa, pb)
    ):
        same = False
    if not same:
        raise ValueError("paired bootstrap needs identical, identically ordered pairs")


def paired_bootstrap(
    pairs_a: PairSet,
    pairs_b: PairSet,
    metric_fn: MetricFn,
    *,
    n_resamples: int = 1000,
    seed: int,
    ci_level: float = 0.95,
    min_authors: int = 10,
    min_valid_fraction: float = 0.95,
) -> MetricRecord:
    """Difference metric(A) - metric(B) on identical pairs, author-grouped resampling.

    Both models are evaluated on the SAME resampled pairs in each replicate. The record
    carries a warning "inconclusive" when the CI includes 0 (CLAUDE.md rule 8), and is
    "insufficient" when either point estimate is.
    """
    _check_params(n_resamples, ci_level, min_valid_fraction)
    _check_aligned(pairs_a, pairs_b)
    ra, rb = metric_fn(pairs_a), metric_fn(pairs_b)
    if ra.metric_id != rb.metric_id:
        raise ValueError("metric_fn returned different metric_ids for A and B")
    method = "paired author-grouped vertex bootstrap of A - B"

    def record(
        value: float | None,
        warnings: list[str],
        estimation_method: str = method,
        ci: tuple[float, float] | None = None,
    ) -> MetricRecord:
        return MetricRecord(
            metric_id=f"{ra.metric_id}__diff_a_minus_b",
            human_title=f"Difference A - B in {ra.human_title}",
            direction=ra.direction,
            value=value,
            result_status="ok" if value is not None else "insufficient",
            statistical_unit=ra.statistical_unit,
            slice=ra.slice,
            threshold_source=ra.threshold_source,
            score_semantics=f"A: {pairs_a.score_semantics} | B: {pairs_b.score_semantics}",
            ci_lower=None if ci is None else ci[0],
            ci_upper=None if ci is None else ci[1],
            estimation_method=estimation_method,
            n_authors=pairs_a.n_authors,
            n_pairs=pairs_a.n_pairs,
            defined_at="textstyle_eval.metrics.bootstrap.paired_bootstrap",
            warnings=warnings,
        )

    if ra.value is None or rb.value is None:
        return record(
            None,
            [
                f"insufficient: A status={ra.result_status}, B status={rb.result_status}",
                *ra.warnings,
                *rb.warnings,
            ],
        )
    diff = ra.value - rb.value
    if pairs_a.n_authors < min_authors:
        return record(diff, [f"no CI: authors {pairs_a.n_authors} < min_authors {min_authors}"])
    sampler = _author_sampler(pairs_a)
    rng = np.random.default_rng(seed)
    diffs = []
    for _ in range(n_resamples):
        idx = sampler(rng)
        a, b = metric_fn(pairs_a.take(idx)), metric_fn(pairs_b.take(idx))
        if a.value is not None and b.value is not None:
            diffs.append(a.value - b.value)
    k = len(diffs)
    desc = f"{method}; percentile {ci_level:g}; B={n_resamples}; valid={k}; seed={seed}"
    if k < min_valid_fraction * n_resamples:
        return record(
            diff,
            [
                f"no CI: only {k}/{n_resamples} replicates estimable "
                f"(< min_valid_fraction {min_valid_fraction:g})"
            ],
            desc,
        )
    lo, hi = _percentile_ci(np.asarray(diffs), ci_level)
    warnings = ["inconclusive: CI for A - B includes 0"] if lo <= 0.0 <= hi else []
    return record(diff, warnings, desc, (lo, hi))
