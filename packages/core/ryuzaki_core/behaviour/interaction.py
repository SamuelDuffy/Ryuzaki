"""P2 interaction evidence: who two accounts talk to (docs/backlog/behavioural-evidence.md).

Inputs are per-account partner counts that the caller has already built from reply links or
addressee mentions (`RawMessage.reply_to`, IRC "nick: ..." prefixes): `out` = partners this
account addresses, `inc` = partners who address it. Partner keys are identities chosen by the
caller (e.g. normalized nicks). The pair's own identities are removed from every profile before
comparing, so A and B addressing each other cannot count as a "shared partner"; that contact is
reported separately as `mutual_rate`.

Platform-neutral and text-free: only counts go in, only numbers come out.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping

INTERACTION_VERSION = "interaction-v1"
INTERACTION_FEATURES = (
    "out_profile_cosine",
    "in_profile_cosine",
    "shared_partner_jaccard",
    "mutual_rate",
)


def _cos(x: Mapping[str, int], y: Mapping[str, int]) -> float:
    dot = sum(v * y.get(k, 0) for k, v in x.items())
    nx = math.sqrt(sum(v * v for v in x.values()))
    ny = math.sqrt(sum(v * v for v in y.values()))
    return dot / (nx * ny) if nx and ny else 0.0


def _drop(c: Mapping[str, int], exclude: Collection[str]) -> dict[str, int]:
    return {k: v for k, v in c.items() if k not in exclude and v > 0}


def interaction_features(
    out_a: Mapping[str, int],
    inc_a: Mapping[str, int],
    out_b: Mapping[str, int],
    inc_b: Mapping[str, int],
    id_a: str,
    id_b: str,
) -> dict[str, float]:
    """Pairwise interaction features for accounts with partner identities id_a and id_b.

    mutual_rate = (A->B + B->A) / (all addressed messages of A and B); when id_a == id_b
    (aliases under one identity) it counts addresses between the two accounts' shared identity.
    """
    excl = {id_a, id_b}
    oa, ob = _drop(out_a, excl), _drop(out_b, excl)
    ia, ib = _drop(inc_a, excl), _drop(inc_b, excl)
    pa, pb = set(oa) | set(ia), set(ob) | set(ib)
    union = pa | pb
    total = sum(out_a.values()) + sum(out_b.values())
    mutual = out_a.get(id_b, 0) + out_b.get(id_a, 0)
    return {
        "out_profile_cosine": _cos(oa, ob),
        "in_profile_cosine": _cos(ia, ib),
        "shared_partner_jaccard": len(pa & pb) / len(union) if union else 0.0,
        "mutual_rate": mutual / total if total else 0.0,
    }
