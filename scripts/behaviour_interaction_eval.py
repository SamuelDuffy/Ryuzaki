"""Validate interaction evidence (P2) on #ubuntu IRC nick variants, on exactly the pairs of the
P1 timing evaluation (behaviour_temporal_eval.build_pairs), and test whether it adds to timing.

    uv run python scripts/behaviour_interaction_eval.py [--min-msgs 50] [--neg-per-pos 5]

- Addressee = the "nick: ..." / "nick, ..." prefix of a line, kept only when it names an
  identity (normalized nick) that posted >= --min-partner-msgs lines. Message text is read in
  memory only to find that prefix; nothing textual is stored or written.
- out[raw account][partner identity] = lines it addressed to that identity;
  inc[raw account][sender identity] = lines addressed to that exact raw nick (case-insensitive).
- Same identity-hash split as P1: half A fits logistic regressions (timing only, interaction
  only, timing + interaction); half B evaluates them. The timing+interaction vs timing-only
  difference uses the paired author-grouped bootstrap (CLAUDE.md rule 8).
Counts and metrics only -> artifacts/analyses/behaviour_interaction-<hash8>/report.json.
"""

from __future__ import annotations

import argparse
import bz2
import hashlib
import importlib.util
import json
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.linear_model import LogisticRegression  # type: ignore[import-untyped]
from textstyle_core.behaviour import (
    INTERACTION_FEATURES,
    INTERACTION_VERSION,
    TEMPORAL_FEATURES,
    interaction_features,
    temporal_features,
)
from textstyle_eval.artifacts.io import write_json
from textstyle_eval.datasets.ubuntu_irc import _ADDRESSEE, _BOT, _LINE, ARCHIVE, norm_nick
from textstyle_eval.metrics import (
    PairSet,
    author_grouped_bootstrap,
    paired_bootstrap,
    roc_auc,
    tpr_at_fpr,
)

_spec = importlib.util.spec_from_file_location(
    "behaviour_temporal_eval", Path(__file__).with_name("behaviour_temporal_eval.py")
)
assert _spec is not None and _spec.loader is not None
bt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bt)


def load(
    min_partner_msgs: int,
) -> tuple[
    dict[str, list[datetime]],
    dict[str, Counter[str]],
    dict[str, Counter[str]],
    dict[datetime, Counter[str]],
]:
    lines: list[tuple[str, datetime, str | None]] = []
    with bz2.open(
        Path("data/raw/ubuntu_irc") / ARCHIVE, "rt", encoding="utf-8", errors="replace"
    ) as f:
        for line in f:
            m = _LINE.match(line.rstrip("\n"))
            if m is None or _BOT.match(m.group(6)):
                continue
            y, mo, d, hh, mi = (int(g) for g in m.group(1, 2, 3, 4, 5))
            ad = _ADDRESSEE.match(m.group(7))
            lines.append(
                (m.group(6), datetime(y, mo, d, hh, mi, tzinfo=UTC), ad.group(1) if ad else None)
            )
    times: dict[str, list[datetime]] = defaultdict(list)
    for nick, t, _ in lines:
        times[nick].append(t)
    id_count = Counter(norm_nick(n) for n, _, _ in lines)
    known = {k for k, c in id_count.items() if c >= min_partner_msgs}
    raw_by_lower = {n.lower(): n for n in times}
    out: dict[str, Counter[str]] = defaultdict(Counter)
    inc: dict[str, Counter[str]] = defaultdict(Counter)
    for nick, _, target in lines:
        if target is None or norm_nick(target) not in known:
            continue
        out[nick][norm_nick(target)] += 1
        raw_t = raw_by_lower.get(target.lower())
        if raw_t is not None:
            inc[raw_t][norm_nick(nick)] += 1
    # Ambient control: who posted in the same 10-minute window, addressed or not.
    windows: dict[datetime, Counter[str]] = defaultdict(Counter)
    for nick, t, _ in lines:
        windows[_win(t)][norm_nick(nick)] += 1
    return times, out, inc, windows


def _win(t: datetime) -> datetime:
    return t.replace(minute=t.minute - t.minute % 10)


def ambient(ts: list[datetime], windows: dict[datetime, Counter[str]]) -> Counter[str]:
    """Identities seen in the 10-minute windows where the account posted (one count per window)."""
    c: Counter[str] = Counter()
    for w in {_win(t) for t in ts}:
        c.update(windows[w].keys())
    return c


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-msgs", type=int, default=50)
    ap.add_argument("--neg-per-pos", type=int, default=5)
    ap.add_argument("--min-partner-msgs", type=int, default=20)
    ap.add_argument("--out", type=Path, default=Path("artifacts/analyses"))
    a = ap.parse_args()
    times, out, inc, windows = load(a.min_partner_msgs)
    big, pairs = bt.build_pairs(times, a.min_msgs, a.neg_per_pos)
    tf = np.array(
        [[temporal_features(big[x], big[y])[f] for f in TEMPORAL_FEATURES] for x, y, *_ in pairs]
    )
    xf = np.array(
        [
            [
                interaction_features(out[x], inc[x], out[y], inc[y], ia, ib)[f]
                for f in INTERACTION_FEATURES
            ]
            for x, y, _, ia, ib in pairs
        ]
    )
    amb = {acc: ambient(big[acc], windows) for p in pairs for acc in p[:2]}
    af = np.array(
        [
            [
                (g := interaction_features(amb[x], {}, amb[y], {}, ia, ib))["out_profile_cosine"],
                g["shared_partner_jaccard"],
            ]
            for x, y, _, ia, ib in pairs
        ]
    )
    y = np.array([p[2] for p in pairs])
    half = np.array([bt._half(p[3]) for p in pairs])
    fit, ev = half == "A", half == "B"
    ida, idb = np.array([p[3] for p in pairs]), np.array([p[4] for p in pairs])

    def ps(scores: np.ndarray, name: str = "behaviour") -> PairSet:
        return PairSet.from_arrays(
            scores[ev],
            y[ev],
            ida[ev],
            idb[ev],
            score_semantics="uncalibrated_similarity",
            slice=name,
        )

    def tpr5(p: PairSet) -> Any:
        return tpr_at_fpr(p, 0.05)

    models = {
        "timing": tf,
        "interaction": xf,
        "ambient": af,
        "timing+interaction": np.hstack([tf, xf]),
        "timing+ambient": np.hstack([tf, af]),
        "timing+ambient+interaction": np.hstack([tf, af, xf]),
    }
    scores: dict[str, np.ndarray] = {}
    results: dict[str, Any] = {}
    for name, X in models.items():
        lr = LogisticRegression(max_iter=2000, class_weight="balanced").fit(X[fit], y[fit])
        scores[name] = lr.decision_function(X)
        auc = author_grouped_bootstrap(ps(scores[name]), roc_auc, n_resamples=1000, seed=0)
        tpr = author_grouped_bootstrap(ps(scores[name]), tpr5, n_resamples=1000, seed=0)
        results[name] = {
            "roc_auc": auc.value,
            "roc_auc_ci": [auc.ci_lower, auc.ci_upper],
            "tpr_at_fpr_0p05": tpr.value,
            "tpr_ci": [tpr.ci_lower, tpr.ci_upper],
        }
    added: dict[str, Any] = {}
    for a_name, b_name in (
        ("timing+interaction", "timing"),
        ("timing+ambient+interaction", "timing+ambient"),
    ):
        for mname, fn in (("roc_auc", roc_auc), ("tpr_at_fpr_0p05", tpr5)):
            rec = paired_bootstrap(
                ps(scores[a_name]), ps(scores[b_name]), fn, n_resamples=1000, seed=0
            )
            added[f"{a_name} minus {b_name}: {mname}"] = {
                "diff": rec.value,
                "ci": [rec.ci_lower, rec.ci_upper],
                "warnings": rec.warnings,
            }
    for i, f in enumerate(("ambient_cosine", "ambient_jaccard")):
        r = roc_auc(ps(af[:, i], f)).value
        results[f"feature:{f}"] = {"auc_raw": r}
    per_feature: dict[str, Any] = {}
    for i, f in enumerate(INTERACTION_FEATURES):
        r = roc_auc(ps(xf[:, i], f)).value
        per_feature[f] = {
            "auc_raw": r,
            "auc_best_direction": None if r is None else max(r, 1 - r),
            "direction": None if r is None else ("higher=same" if r >= 0.5 else "lower=same"),
            "mean_pos": float(xf[ev & (y == 1), i].mean()),
            "mean_neg": float(xf[ev & (y == 0), i].mean()),
            "frac_zero_pos": float((xf[ev & (y == 1), i] == 0).mean()),
            "frac_zero_neg": float((xf[ev & (y == 0), i] == 0).mean()),
        }
    report = {
        "version": INTERACTION_VERSION,
        "data": "ubuntu_irc raw nicks (Kummerfeld et al. 2019, CC-BY-4.0)",
        "pairs": "same as behaviour_temporal_eval.build_pairs",
        "min_messages_per_account": a.min_msgs,
        "min_partner_messages": a.min_partner_msgs,
        "n_eval_positive": int(y[ev].sum()),
        "n_eval_negative": int((1 - y[ev]).sum()),
        "n_eval_identities": len(set(ida[ev]) | set(idb[ev])),
        "models_half_b": results,
        "paired_differences_half_b": added,
        "per_feature_eval": per_feature,
        "caveat": (
            "nick variants are weak labels and often reconnect collisions (one online at a "
            "time), which suppresses mutual contact for positives; not deliberate sockpuppets"
        ),
    }
    h = hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()[:8]
    dest = a.out / f"behaviour_interaction-{h}"
    dest.mkdir(parents=True, exist_ok=True)
    write_json(dest / "report.json", report)
    print(dest)
    print(
        json.dumps({k: report[k] for k in ("models_half_b", "paired_differences_half_b")}, indent=1)
    )
    for f, v in per_feature.items():
        print(f, v)


if __name__ == "__main__":
    main()
