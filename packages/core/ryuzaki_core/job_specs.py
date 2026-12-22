"""Rules of approved job specs (schemas/job_specs.py) and of the throughput summary. Pure
functions; the API stores, audits and reads the trail."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence

from .schemas.job_specs import InvalidationReason, JobScope, JobSource
from .schemas.lab import RoleLabel

# Which role labels may take each step. Recorded, not authenticated.
SUBMIT_ROLES: frozenset[RoleLabel] = frozenset({"examiner", "lab_manager"})
APPROVE_ROLES: frozenset[RoleLabel] = frozenset({"lab_manager"})
EXECUTE_ROLES: frozenset[RoleLabel] = frozenset({"examiner", "lab_manager"})

# Below this many samples a 95th percentile is not reported (it would be the maximum).
P95_MIN_SAMPLES = 20


def compare_sources(
    scope: JobScope, observed: Iterable[JobSource]
) -> tuple[InvalidationReason, int] | None:
    """None when every declared source was observed with its declared size and SHA-256. Else
    the reason (a changed source wins over a missing one) and how many sources are affected.
    Observed files the scope does not declare are ignored: they are outside the request."""
    seen = {o.name: o for o in observed}
    changed = missing = 0
    for s in scope.sources:
        o = seen.get(s.name)
        if o is None:
            missing += 1
        elif (o.size, o.sha256) != (s.size, s.sha256):
            changed += 1
    if changed:
        return "source_changed", changed + missing
    if missing:
        return "source_missing", missing
    return None


def nearest_rank(sorted_values: Sequence[float], q: float) -> float:
    """The q-quantile (0 < q <= 1) by the nearest-rank method: an observed value, never an
    interpolation."""
    if not sorted_values:
        raise ValueError("no values")
    k = max(1, math.ceil(q * len(sorted_values)))
    return sorted_values[k - 1]
