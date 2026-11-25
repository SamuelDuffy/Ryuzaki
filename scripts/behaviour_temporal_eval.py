"""Validate temporal behaviour evidence (P1) on real same-person alt accounts: #ubuntu IRC nick
variants (e.g. `bob` / `bob_` / `bob|away`), against different people active in the same period.

    uv run python scripts/behaviour_temporal_eval.py [--min-msgs 50] [--neg-per-pos 5]

- Positives: for each normalized nick with >= 2 raw variants that each have >= min_msgs lines,
  its two most active variants. These are weak labels: almost always the same person, but
  variants often arise from reconnect collisions, which may be easier than deliberate
  sockpuppets (stated in the report).
- Hard negatives: for each positive, neg_per_pos pairs (its first variant, another person's
  most active raw nick) where the other person's active period overlaps it (same era), so
  "were they around at the same time" alone cannot separate them.
- Identities are split by hash: half A fits a logistic regression on the temporal features,
  half B evaluates (ROC-AUC, TPR at FPR <= 5%, author-grouped bootstrap). Each feature's own
  AUC on half B is also reported.
Counts and metrics only -> artifacts/analyses/behaviour_temporal-<hash8>/report.json.
"""

from __future__ import annotations

import argparse
import bz2
import hashlib
import json
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.linear_model import LogisticRegression  # type: ignore[import-untyped]
from textstyle_core.behaviour import TEMPORAL_FEATURES, TEMPORAL_VERSION, temporal_features
from textstyle_eval.artifacts.io import write_json
from textstyle_eval.datasets.ubuntu_irc import _BOT, _LINE, ARCHIVE, norm_nick
from textstyle_eval.metrics import PairSet, author_grouped_bootstrap, roc_auc, tpr_at_fpr

SEED = 13


def _half(key: str) -> str:
    return "A" if int(hashlib.sha256(f"bt:{key}".encode()).hexdigest(), 16) % 2 == 0 else "B"


def load_times() -> dict[str, list[datetime]]:
    times: dict[str, list[datetime]] = defaultdict(list)
    with bz2.open(
        Path("data/raw/ubuntu_irc") / ARCHIVE, "rt", encoding="utf-8", errors="replace"
    ) as f:
        for line in f:
            m = _LINE.match(line.rstrip("\n"))
            if m is None or _BOT.match(m.group(6)):
                continue
            y, mo, d, hh, mi = (int(g) for g in m.group(1, 2, 3, 4, 5))
            times[m.group(6)].append(datetime(y, mo, d, hh, mi, tzinfo=UTC))
    return times


def build_pairs(
    times: dict[str, list[datetime]], min_msgs: int, neg_per_pos: int
) -> tuple[dict[str, list[datetime]], list[tuple[str, str, int, str, str]]]:
    """Alt pairs (nick variants of one identity) + time-overlapping hard negatives.
    Returns (accounts with >= min_msgs, [(raw_a, raw_b, label, id_a, id_b)]). Shared with
    behaviour_interaction_eval.py so both evaluate the same pairs."""
    rng = np.random.default_rng(SEED)
    big = {r: ts for r, ts in times.items() if len(ts) >= min_msgs}
    groups: dict[str, list[str]] = defaultdict(list)
    for raw in big:
        groups[norm_nick(raw)].append(raw)
    # one representative (most active raw nick) per identity for negatives
    rep = {k: max(v, key=lambda r: len(big[r])) for k, v in groups.items()}
    span = {k: (min(big[rep[k]]), max(big[rep[k]])) for k in groups}
    pairs: list[tuple[str, str, int, str, str]] = []  # raw_a, raw_b, label, id_a, id_b
    keys = sorted(groups)
    for k in keys:
        v = sorted(groups[k], key=lambda r: -len(big[r]))
        if len(v) < 2:
            continue
        pairs.append((v[0], v[1], 1, k, k))
        s0, e0 = min(big[v[0]]), max(big[v[0]])
        cands = [o for o in keys if o != k and span[o][0] < e0 and span[o][1] > s0]
        for o in rng.choice(cands, size=min(neg_per_pos, len(cands)), replace=False):
            pairs.append((v[0], rep[str(o)], 0, k, str(o)))
    return big, pairs


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-msgs", type=int, default=50)
    ap.add_argument("--neg-per-pos", type=int, default=5)
    ap.add_argument("--out", type=Path, default=Path("artifacts/analyses"))
    a = ap.parse_args()
    big, pairs = build_pairs(load_times(), a.min_msgs, a.neg_per_pos)
    feats = np.array(
        [[temporal_features(big[x], big[y])[f] for f in TEMPORAL_FEATURES] for x, y, *_ in pairs]
    )
    y = np.array([p[2] for p in pairs])
    half = np.array([_half(p[3]) for p in pairs])
    fit, ev = half == "A", half == "B"
    lr = LogisticRegression(max_iter=2000, class_weight="balanced").fit(feats[fit], y[fit])
    score = lr.decision_function(feats)

    def ps(scores: np.ndarray, name: str) -> PairSet:
        return PairSet.from_arrays(
            scores[ev],
            y[ev],
            np.array([p[3] for p in pairs])[ev],
            np.array([p[4] for p in pairs])[ev],
            score_semantics="uncalibrated_similarity",
            slice=name,
        )

    combined = ps(score, "temporal_lr")
    auc = author_grouped_bootstrap(combined, roc_auc, n_resamples=1000, seed=0)
    tpr = author_grouped_bootstrap(
        combined, lambda p: tpr_at_fpr(p, 0.05), n_resamples=1000, seed=0
    )
    per_feature: dict[str, Any] = {}
    for i, f in enumerate(TEMPORAL_FEATURES):
        r = roc_auc(ps(feats[:, i], f)).value
        per_feature[f] = {
            "auc_raw": r,
            "auc_best_direction": None if r is None else max(r, 1 - r),
            "direction": None if r is None else ("higher=same" if r >= 0.5 else "lower=same"),
            "mean_pos": float(feats[ev & (y == 1), i].mean()),
            "mean_neg": float(feats[ev & (y == 0), i].mean()),
        }
    report = {
        "version": TEMPORAL_VERSION,
        "data": "ubuntu_irc raw nicks (Kummerfeld et al. 2019, CC-BY-4.0)",
        "min_messages_per_account": a.min_msgs,
        "n_positive_pairs": int(y.sum()),
        "n_negative_pairs": int((1 - y).sum()),
        "n_eval_positive": int(y[ev].sum()),
        "n_eval_negative": int((1 - y[ev]).sum()),
        "n_eval_identities": len({p[3] for p, e in zip(pairs, ev, strict=True) if e}),
        "lr_coefficients": dict(zip(TEMPORAL_FEATURES, lr.coef_.ravel().tolist(), strict=True)),
        "combined": {
            "roc_auc": auc.value,
            "roc_auc_ci": [auc.ci_lower, auc.ci_upper],
            "tpr_at_fpr_0p05": tpr.value,
            "tpr_ci": [tpr.ci_lower, tpr.ci_upper],
        },
        "per_feature_eval": per_feature,
        "caveat": (
            "nick variants are weak labels and often reconnect collisions; "
            "not deliberate sockpuppets"
        ),
    }
    h = hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()[:8]
    out = a.out / f"behaviour_temporal-{h}"
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "report.json", report)
    print(out)
    print(
        json.dumps(
            {
                k: report[k]
                for k in ("n_eval_positive", "n_eval_negative", "combined", "lr_coefficients")
            },
            indent=1,
        )
    )
    for f, v in per_feature.items():
        print(f, v)


if __name__ == "__main__":
    main()
