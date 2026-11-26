"""X18: should the report warn when the two sides share unusually many content words?

    uv run python scripts/x18_topic_warning.py --register forum

Validation only (never the sealed test). W3-E found forum false SUPPORTS concentrated in
same-topic pairs. Here, per genre:
- topic overlap = Jaccard of content words (alphabetic, >= 4 letters) between the two sides;
- the CUT-OFF is chosen on the CALIBRATION half (90th percentile of different-author pairs),
  the half the thresholds were fitted on;
- on the held-out EVALUATION half, with the deployed LR and thresholds: false-SUPPORTS rate of
  different-author pairs with overlap >= cut-off vs below it, and how often the warning also
  fires on true same-author SUPPORTS (its cost). Author-grouped bootstrap CIs.
Counts and rates only -> artifacts/analyses/x18_topic_warning-<reg>-<hash8>/report.json.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pickle
import re
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from textstyle_core.schemas import MetricRecord
from textstyle_eval.artifacts.io import write_json
from textstyle_eval.metrics import PairSet, author_grouped_bootstrap
from textstyle_eval.metrics._pairs import make_record
from textstyle_eval.pairs import materialize_pair
from textstyle_eval.runner.run import _build_dataset

C = "packages/eval/textstyle_eval/datasets/configs/"
CFG = {
    "forum": C + "convokit_subreddit_q.yaml",
    "irc": C + "ubuntu_irc.yaml",
    "email": C + "enron_email_adapt_q_v2.yaml",
    "sms": C + "nus_sms.yaml",
}
_WORD = re.compile(r"[a-z]{4,}")
QUANTILE = 0.9


def jaccard(a: list[str], b: list[str]) -> float:
    wa = {w for t in a for w in _WORD.findall(t.lower())}
    wb = {w for t in b for w in _WORD.findall(t.lower())}
    return len(wa & wb) / len(wa | wb) if wa | wb else 0.0


def _rate(df: pd.DataFrame, name: str) -> dict[str, Any]:
    if df.empty:
        return {"value": None, "numerator": 0, "denominator": 0, "ci": [None, None]}
    p = PairSet.from_arrays(
        df.hit.astype(float).to_numpy(),
        df.label.to_numpy(),
        df.author_a.to_numpy(),
        df.author_b.to_numpy(),
        score_semantics="indicator",
        slice=name,
    )

    def fn(ps: PairSet) -> MetricRecord:
        n = ps.n_pairs
        return make_record(
            ps,
            metric_id="rate",
            human_title=name,
            direction="lower_is_better",
            defined_at="x18",
            value=float(ps.scores.mean()) if n else None,
            problems=[] if n else ["no pairs"],
        )

    r = author_grouped_bootstrap(p, fn, n_resamples=1000, seed=0)
    return {
        "value": r.value,
        "numerator": int(df.hit.sum()),
        "denominator": len(df),
        "n_authors": p.n_authors,
        "ci": [r.ci_lower, r.ci_upper],
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--register", required=True, choices=sorted(CFG))
    ap.add_argument("--profile", type=Path, default=Path("data/models/profile-luar-4ca64b1d.pkl"))
    ap.add_argument("--out", type=Path, default=Path("artifacts/analyses"))
    a = ap.parse_args()
    meta = json.loads((Path("artifacts/models") / (a.profile.stem + ".json")).read_text())
    reg = meta["registers"][a.register]
    with a.profile.open("rb") as f:
        fitted = pickle.load(f)["policies"][a.register]["fitted"]
    pol = fitted.policy
    ref = pd.read_parquet(
        Path("artifacts/runs") / reg["validated_reference_run"] / "predictions.parquet"
    )
    val = pd.read_parquet(Path("artifacts/runs") / reg["val_run"] / "predictions.parquet")
    assert set(ref.split) == {"val"} and set(val.split) == {"val"}, "validation only"
    val = val[val.comparator == "E2"].copy()
    val["q"] = val.questioned_size.fillna(val.messages_per_side).astype(int)
    val = val[(val.q >= pol.min_questioned_messages) & val.raw_score.notna()]
    eval_ids = set(ref.pair_id)
    eval_authors = set(ref.author_a) | set(ref.author_b)
    val["half"] = np.where(
        val.pair_id.isin(eval_ids),
        "eval",
        np.where(
            ~val.author_a.isin(eval_authors) & ~val.author_b.isin(eval_authors), "cal", "drop"
        ),
    )
    val = val[val.half != "drop"].copy()
    # deployed LR for every pair (calibration half included), exactly as the API computes it
    val["llr"] = [
        fitted.log10_lr({"E2": float(s)}, int(k), int(q))
        for s, k, q in zip(val.raw_score, val.messages_per_side, val.q, strict=True)
    ]
    adapter, built = _build_dataset(Path(CFG[a.register]), Path("."))
    by = {m.message_id: m for m in built.messages}
    recs = {r.pair_id: r for r in built.pair_manifest.pairs}

    def pair_topic(pid: str) -> float:
        p = materialize_pair(recs[pid], by, adapter.dataset_id)
        return jaccard([m.text for m in p.corpus_a.messages], [m.text for m in p.corpus_b.messages])

    val["topic"] = [pair_topic(pid) for pid in val.pair_id]
    cal_neg = val[(val.half == "cal") & (val.label == 0)]
    cut = float(cal_neg.topic.quantile(QUANTILE))
    ev = val[val.half == "eval"].copy()
    ev["supports"] = ev.llr >= pol.support_log10_lr
    ev["warn"] = ev.topic >= cut
    neg, pos = ev[ev.label == 0], ev[ev.label == 1]
    report = {
        "register": a.register,
        "profile": a.profile.name,
        "reference_run": reg["validated_reference_run"],
        "cutoff_rule": f"{QUANTILE:.0%} quantile of calibration-half different-author overlap",
        "cutoff": cut,
        "n_cal_negative_pairs": len(cal_neg),
        "eval": {
            "false_supports_warned": _rate(
                neg[neg.warn].assign(hit=neg[neg.warn].supports), "fs_warn"
            ),
            "false_supports_not_warned": _rate(
                neg[~neg.warn].assign(hit=neg[~neg.warn].supports), "fs_nowarn"
            ),
            "warning_rate_different_author": _rate(neg.assign(hit=neg.warn), "warn_neg"),
            "warning_rate_same_author": _rate(pos.assign(hit=pos.warn), "warn_pos"),
            "share_of_false_supports_warned": float(neg[neg.supports].warn.mean())
            if neg.supports.any()
            else None,
            "n_false_supports": int(neg.supports.sum()),
            "share_of_true_supports_warned": float(pos[pos.supports].warn.mean())
            if pos.supports.any()
            else None,
        },
    }
    h = hashlib.sha256(json.dumps(report, sort_keys=True, default=str).encode()).hexdigest()[:8]
    dest = a.out / f"x18_topic_warning-{a.register}-{h}"
    dest.mkdir(parents=True, exist_ok=True)
    write_json(dest / "report.json", report)
    e = report["eval"]
    print(dest)
    print(f"{a.register}: cut-off {cut:.3f} (cal negatives {len(cal_neg)})")
    for k in (
        "false_supports_warned",
        "false_supports_not_warned",
        "warning_rate_different_author",
        "warning_rate_same_author",
    ):
        v = e[k]
        ci = v["ci"]
        pct = "" if v["value"] is None else f"{100 * v['value']:.1f}%"
        print(f"  {k:32s} {v['numerator']}/{v['denominator']}  {pct}  CI {ci}")
    print(
        f"  false SUPPORTS that carried the warning: {e['share_of_false_supports_warned']} "
        f"(of {e['n_false_supports']}); true SUPPORTS warned: {e['share_of_true_supports_warned']}"
    )


if __name__ == "__main__":
    main()
