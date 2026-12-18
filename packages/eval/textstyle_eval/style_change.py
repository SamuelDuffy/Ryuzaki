"""Offline protocol for the Phase 04 style-change scan: null fit, localization margin fit and
cohort evaluation against the roadmap's provisional pilot gates.

Every function takes already-scanned histories (`textstyle_core.style_change.scan` payloads)
with their labels, so the same code serves the synthetic smoke run (scripts/style_change_smoke.py)
and a later real-data evaluation. Splits are by author before anything is built (CLAUDE.md
rule 1): the null and the margin are fitted on the calibration cohort only and applied
unchanged to the evaluation cohort (rule 2). Uncertainty is a cluster bootstrap over
contributor components (authors linked by any history), so a writer who appears in a stable
history and a switch history moves as one unit (rule 7). Nothing here reads or returns text.
"""

from __future__ import annotations

import math
import statistics
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from textstyle_core.schemas.style_change import (
    LengthBand,
    StyleChangeConfig,
    StyleChangeNull,
    StyleChangeNullStratum,
    StyleChangePayload,
)
from textstyle_core.style_change import config_sha256

GATES: dict[str, float] = {
    "false_flag_upper95_max": 0.10,
    "sensitivity_min": 0.70,
    "localized_within_2_windows_min": 0.80,
    "median_range_width_max": 4.0,
    "abstention_max": 0.25,
}
"""Provisional pilot gates (docs/roadmap/04-style-change.md), frozen with the sample plan."""


@dataclass(frozen=True)
class ScannedHistory:
    """One scanned history and its labels (ids only, never text)."""

    history_id: str
    authors: tuple[str, ...]
    """One author for a stable history; the two contributors of a switch history."""
    true_boundary: int | None
    """Window boundary of the writer switch; None for a stable same-author history."""
    strata: tuple[str, ...]
    """Confound strata (e.g. `topic_change`, `schedule_change`)."""
    payload: StyleChangePayload


def _nearest_rank(sorted_values: Sequence[float], q: float) -> float:
    k = max(1, math.ceil(q * len(sorted_values)))
    return sorted_values[k - 1]


def fit_null(
    stable: Sequence[ScannedHistory],
    *,
    run_id: str,
    population: str,
    config: StyleChangeConfig,
    quantile: float = 0.95,
    margin_windows: int | None = None,
    min_histories: int = 20,
) -> StyleChangeNull | None:
    """Whole-series maxima of stable calibration histories, one stratum per length band, the
    cutoff at the nearest-rank `quantile`. Bands with fewer than `min_histories` scannable
    histories get no stratum (scans in that band abstain). None when no band qualifies."""
    by_band: dict[LengthBand, list[ScannedHistory]] = defaultdict(list)
    for h in stable:
        if h.true_boundary is not None:
            raise ValueError("the null is fitted on stable histories only")
        p = h.payload
        if p.scan_value is not None and p.length_band is not None:
            by_band[p.length_band].append(h)
    strata = []
    for band, hs in sorted(by_band.items()):
        if len(hs) < min_histories:
            continue
        maxima = sorted(float(h.payload.scan_value or 0.0) for h in hs)
        eligible = [h.payload.counts.n_boundaries_eligible for h in hs]
        strata.append(
            StyleChangeNullStratum(
                length_band=band,
                min_eligible_boundaries=min(eligible),
                max_eligible_boundaries=max(eligible),
                min_reference_windows=config.min_reference_windows,
                n_histories=len(hs),
                n_authors=len({a for h in hs for a in h.authors}),
                cutoff=_nearest_rank(maxima, quantile),
                maxima=tuple(maxima),
            )
        )
    if not strata:
        return None
    return StyleChangeNull(
        run_id=run_id,
        population=population,
        config_sha256=config_sha256(config),
        localization_margin_windows=margin_windows,
        strata=tuple(strata),
    )


def fit_margin(
    switches: Sequence[ScannedHistory], *, target: float = 0.9, max_margin: int = 8
) -> int | None:
    """Smallest margin m such that the near-peak region widened by m holds the true boundary
    for at least `target` of the localized labeled calibration switches. None if none do."""
    loc = [
        (h.payload.localization, h.true_boundary)
        for h in switches
        if h.payload.localization is not None
        and h.payload.localization.status == "localized"
        and h.true_boundary is not None
    ]
    if not loc:
        return None
    for m in range(max_margin + 1):
        hit = sum(
            1 for lz, t in loc if lz is not None and lz.region_first - m <= t <= lz.region_last + m
        )
        if hit / len(loc) >= target:
            return m
    return None


def _components(histories: Sequence[ScannedHistory]) -> list[int]:
    """Cluster id per history: connected components of authors linked by a history."""
    parent: dict[str, str] = {}

    def find(a: str) -> str:
        while parent.setdefault(a, a) != a:
            a = parent[a]
        return a

    for h in histories:
        root = find(h.authors[0])
        for a in h.authors[1:]:
            parent[find(a)] = root
    ids: dict[str, int] = {}
    return [ids.setdefault(find(h.authors[0]), len(ids)) for h in histories]


def cluster_bootstrap(
    values: Sequence[float], clusters: Sequence[int], *, n_resamples: int, seed: int
) -> dict[str, float | int | None]:
    """Percentile 95% interval and one-sided 95% upper bound of a mean, resampling clusters."""
    if not values:
        return {"lower95": None, "upper95": None, "upper95_one_sided": None, "n_clusters": 0}
    by: dict[int, list[float]] = defaultdict(list)
    for v, c in zip(values, clusters, strict=True):
        by[c].append(v)
    keys = sorted(by)
    rng = np.random.default_rng(seed)
    means = []
    for _ in range(n_resamples):
        pick = rng.integers(0, len(keys), len(keys))
        xs = [x for i in pick for x in by[keys[int(i)]]]
        means.append(sum(xs) / len(xs))
    arr = np.asarray(means)
    return {
        "lower95": float(np.quantile(arr, 0.025)),
        "upper95": float(np.quantile(arr, 0.975)),
        "upper95_one_sided": float(np.quantile(arr, 0.95)),
        "n_clusters": len(keys),
    }


def _exact_upper(k: int, n: int) -> float | None:
    """One-sided 95% Clopper-Pearson upper bound for k of n: the p with P(X <= k) = 0.05,
    found by bisection on the exact binomial CDF."""
    if n == 0:
        return None
    if k == n:
        return 1.0

    def cdf(p: float) -> float:
        return sum(math.comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(k + 1))

    lo, hi = k / n, 1.0
    for _ in range(80):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if cdf(mid) > 0.05 else (lo, mid)
    return (lo + hi) / 2


def _rate(
    hs: Sequence[ScannedHistory], hit: list[bool], clusters: list[int], n_res: int, seed: int
) -> dict[str, Any]:
    n, k = len(hit), sum(hit)
    return {
        "value": None if n == 0 else k / n,
        "k": k,
        "n_histories": n,
        "n_authors": len({a for h in hs for a in h.authors}),
        "exact_upper95_one_sided": _exact_upper(k, n),
        "bootstrap": cluster_bootstrap(
            [float(x) for x in hit], clusters, n_resamples=n_res, seed=seed
        ),
    }


def evaluate(
    stable: Sequence[ScannedHistory],
    switches: Sequence[ScannedHistory],
    *,
    n_resamples: int = 1000,
    seed: int = 0,
) -> dict[str, Any]:
    """Metrics on the evaluation cohort (scanned with the calibration null) and the gates.
    Denominators: false flags per eligible stable history, sensitivity per eligible switch
    history, localization per all switches and per localized true switch."""
    everything = [*stable, *switches]
    comp = _components(everything)
    c_of = {h.history_id: c for h, c in zip(everything, comp, strict=True)}

    def flagged(h: ScannedHistory) -> bool:
        return h.payload.outcome == "possible_style_change"

    def decided(h: ScannedHistory) -> bool:
        return h.payload.outcome != "abstain"

    st = [h for h in stable if decided(h)]
    sw = [h for h in switches if decided(h)]
    false_flags = _rate(
        st, [flagged(h) for h in st], [c_of[h.history_id] for h in st], n_resamples, seed
    )
    sensitivity = _rate(
        sw, [flagged(h) for h in sw], [c_of[h.history_id] for h in sw], n_resamples, seed + 1
    )
    true_pos = [h for h in switches if flagged(h)]
    localized = [
        h
        for h in true_pos
        if h.payload.localization is not None and h.payload.localization.status == "localized"
    ]
    errors = [
        abs(h.payload.localization.peak_boundary - (h.true_boundary or 0))
        for h in localized
        if h.payload.localization
    ]
    within2 = [e <= 2 for e in errors]
    in_range = [
        lz.range_first <= (h.true_boundary or 0) <= lz.range_last
        for h in localized
        if (lz := h.payload.localization) is not None
    ]
    widths = [h.payload.localization.width_windows for h in localized if h.payload.localization]
    elapsed = [
        abs(
            (
                h.payload.windows[lz.peak_boundary].start_utc
                - h.payload.windows[h.true_boundary or 0].start_utc
            ).total_seconds()
        )
        for h in localized
        if (lz := h.payload.localization) is not None
    ]
    abstain = Counter(a for h in everything for a in h.payload.abstentions)
    n_abstained = sum(1 for h in everything if h.payload.outcome == "abstain")
    abstention_by_stratum: dict[str, dict[str, int]] = {}
    for h in everything:
        for s in h.strata or ("none",):
            row = abstention_by_stratum.setdefault(s, {"n": 0, "abstained": 0})
            row["n"] += 1
            row["abstained"] += h.payload.outcome == "abstain"
    ff_by_stratum: dict[str, dict[str, int]] = {}
    for h in st:
        for s in h.strata or ("none",):
            row = ff_by_stratum.setdefault(s, {"n": 0, "false_flags": 0})
            row["n"] += 1
            row["false_flags"] += flagged(h)
    metrics: dict[str, Any] = {
        "false_flag_rate": false_flags,
        "false_flags_by_stratum": ff_by_stratum,
        "sensitivity": sensitivity,
        "correct_localization_per_all_switches": {
            "k": sum(within2),
            "n_histories": len(switches),
            "value": sum(within2) / len(switches) if switches else None,
        },
        "localized_within_2_windows_per_localized_true_switch": {
            "k": sum(within2),
            "n_histories": len(localized),
            "value": sum(within2) / len(localized) if localized else None,
        },
        "localization_error_windows_median": statistics.median(errors) if errors else None,
        "localization_error_seconds_median": statistics.median(elapsed) if elapsed else None,
        "range_coverage": {
            "k": sum(in_range),
            "n_histories": len(in_range),
            "value": sum(in_range) / len(in_range) if in_range else None,
        },
        "median_range_width_windows": statistics.median(widths) if widths else None,
        "abstention": {
            "n_abstained": n_abstained,
            "n_histories": len(everything),
            "value": n_abstained / len(everything) if everything else None,
            "by_cause": dict(sorted(abstain.items())),
            "by_stratum": abstention_by_stratum,
        },
        "n_authors": len({a for h in everything for a in h.authors}),
        "n_clusters": len(set(comp)),
    }
    metrics["gates"] = gate_status(metrics)
    return metrics


def gate_status(m: dict[str, Any]) -> dict[str, Any]:
    """Each provisional gate with its measured value (None = not measurable: gate not met)."""
    ff = m["false_flag_rate"]["bootstrap"]["upper95_one_sided"]
    exact = m["false_flag_rate"]["exact_upper95_one_sided"]
    upper = None if ff is None or exact is None else max(ff, exact)
    checks = {
        "false_flag_upper95": (
            upper,
            upper is not None and upper <= GATES["false_flag_upper95_max"],
        ),
        "sensitivity": (
            v := m["sensitivity"]["value"],
            v is not None and v >= GATES["sensitivity_min"],
        ),
        "localized_within_2_windows": (
            w := m["localized_within_2_windows_per_localized_true_switch"]["value"],
            w is not None and w >= GATES["localized_within_2_windows_min"],
        ),
        "median_range_width": (
            r := m["median_range_width_windows"],
            r is not None and r <= GATES["median_range_width_max"],
        ),
        "abstention": (
            a := m["abstention"]["value"],
            a is not None and a <= GATES["abstention_max"],
        ),
    }
    return {
        "thresholds": GATES,
        "checks": {k: {"value": v, "met": ok} for k, (v, ok) in checks.items()},
        "all_met": all(ok for _, ok in checks.values()),
    }
