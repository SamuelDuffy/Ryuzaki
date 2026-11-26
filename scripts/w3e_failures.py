"""W3-E: why does the deployed method fail? Validation evaluation half only (never the sealed test).

    uv run python scripts/w3e_failures.py --register forum
    uv run python scripts/w3e_failures.py --register irc

For the deployed profile's reference run (author-counted thresholds), every gated evaluation-half
pair gets the deployed decision, then descriptors computed from its materialized messages:
- topic overlap: Jaccard of content words (alphabetic, >= 4 letters) between the two sides;
- length: median tokens per message, each side;
- shared lines: share of side-B messages whose normalized text also occurs on side A
  (templates, copy-paste, quoted text);
- link / quote share: messages containing a URL, or starting with '>';
- habits: how many X16-confirmed readable habits are 'unusually different';
- time gap: days between the two sides' median timestamps (where timestamps exist).
Error groups are compared with correctly decided pairs of the same label:
false SUPPORTS vs other different-author pairs; false INCONSISTENT vs other same-author pairs.
Counts and medians only (no text, hashed author ids) -> artifacts/analyses/w3e_failures-*.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import pickle
import re
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from textstyle_core.schemas import Corpus
from textstyle_core.windows import count_tokens
from textstyle_eval.artifacts.io import write_json
from textstyle_eval.pairs import materialize_pair
from textstyle_eval.runner.run import _build_dataset

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "explain", ROOT / "apps" / "api" / "textstyle_api" / "explain.py"
)
assert _spec is not None and _spec.loader is not None
explain = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(explain)

C = "packages/eval/textstyle_eval/datasets/configs/"
CFG = {
    "forum": C + "convokit_subreddit_q.yaml",
    "irc": C + "ubuntu_irc.yaml",
    "email": C + "enron_email_adapt_q_v2.yaml",
    "sms": C + "nus_sms.yaml",
}
_WORD = re.compile(r"[a-z]{4,}")
_URL = re.compile(r"https?://|www\.", re.I)


def _norm(t: str) -> str:
    return " ".join(t.lower().split())


def _describe(a: Corpus, b: Corpus, habits: Any) -> dict[str, float]:
    ta, tb = [m.text for m in a.messages], [m.text for m in b.messages]
    wa = {w for t in ta for w in _WORD.findall(t.lower())}
    wb = {w for t in tb for w in _WORD.findall(t.lower())}
    sa = {_norm(t) for t in ta if len(t.strip()) >= 8}
    sf = habits
    tsa = [m.timestamp_utc.timestamp() for m in a.messages if m.timestamp_utc]
    tsb = [m.timestamp_utc.timestamp() for m in b.messages if m.timestamp_utc]
    gap = (
        abs(float(np.median(tsa)) - float(np.median(tsb))) / 86400 if tsa and tsb else float("nan")
    )
    return {
        "time_gap_days": gap,
        "topic_jaccard": len(wa & wb) / len(wa | wb) if wa | wb else 0.0,
        "median_tokens_a": float(np.median([count_tokens(t) for t in ta])),
        "median_tokens_b": float(np.median([count_tokens(t) for t in tb])),
        "shared_line_share_b": sum(_norm(t) in sa for t in tb) / len(tb),
        "link_share": sum(bool(_URL.search(t)) for t in ta + tb) / len(ta + tb),
        "quote_share": sum(t.lstrip().startswith(">") for t in ta + tb) / len(ta + tb),
        "n_habits_unusually_different": float(
            sum(f.difference == "unusually_different" for f in sf.features) if sf else np.nan
        ),
        "n_habits_shared_unusual": float(
            sum(f.shared_unusual for f in sf.features) if sf else np.nan
        ),
    }


def _q(r: Any) -> int:
    q = r.questioned_size
    return int(q) if q == q else int(r.messages_per_side)  # NaN questioned = same as known


def _clean(o: Any) -> Any:
    """NaN (e.g. a median over an empty column) -> None, so the artifact is valid JSON."""
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, float) and not np.isfinite(o):
        return None
    return o


def _summary(df: pd.DataFrame, cols: list[str]) -> dict[str, Any]:
    return {
        "n_pairs": len(df),
        "n_authors": len(set(df.author_a) | set(df.author_b)),
        **{c: {"median": float(df[c].median()), "q75": float(df[c].quantile(0.75))} for c in cols},
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--register", required=True, choices=sorted(CFG))
    ap.add_argument("--profile", type=Path, default=Path("data/models/profile-luar-4ca64b1d.pkl"))
    ap.add_argument("--out", type=Path, default=Path("artifacts/analyses"))
    a = ap.parse_args()
    with a.profile.open("rb") as f:
        bundle = pickle.load(f)
    meta = json.loads((Path("artifacts/models") / (a.profile.stem + ".json")).read_text())[
        "registers"
    ][a.register]
    run = meta["validated_reference_run"]
    pol = bundle["policies"][a.register]
    policy = pol["fitted"].policy
    pred = pd.read_parquet(Path("artifacts/runs") / run / "predictions.parquet")
    assert set(pred.split) == {"val"}, "validation only"
    pred = pred[
        pred.questioned_size.fillna(pred.messages_per_side) >= policy.min_questioned_messages
    ]
    adapter, built = _build_dataset(Path(CFG[a.register]), Path("."))
    by = {m.message_id: m for m in built.messages}
    recs = {r.pair_id: r for r in built.pair_manifest.pairs}
    rows = []
    for r in pred.itertuples():
        p = materialize_pair(recs[r.pair_id], by, adapter.dataset_id)
        sf = explain.compare_style(pol.get("style_features"), a.register, p.corpus_a, p.corpus_b)
        dec = (
            "SUPPORTS"
            if r.score >= policy.support_log10_lr
            else "INCONSISTENT"
            if r.score <= policy.inconsistent_log10_lr
            else "INCONCLUSIVE"
        )
        rows.append(
            {
                "label": int(r.label),
                "stratum": r.stratum,
                "condition": f"{r.messages_per_side}x{_q(r)}",
                "author_a": r.author_a,
                "author_b": r.author_b,
                "llr": float(r.score),
                "decision": dec,
                **_describe(p.corpus_a, p.corpus_b, sf),
            }
        )
    df = pd.DataFrame(rows)
    cols = [
        "llr",
        "time_gap_days",
        "topic_jaccard",
        "median_tokens_a",
        "median_tokens_b",
        "shared_line_share_b",
        "link_share",
        "quote_share",
        "n_habits_unusually_different",
        "n_habits_shared_unusual",
    ]
    neg, pos = df[df.label == 0], df[df.label == 1]
    fs, fi = neg[neg.decision == "SUPPORTS"], pos[pos.decision == "INCONSISTENT"]
    report = {
        "register": a.register,
        "reference_run": run,
        "profile": a.profile.name,
        "split": "val (evaluation half of the reference run)",
        "decisions": {
            "different_author": neg.decision.value_counts().to_dict(),
            "same_author": pos.decision.value_counts().to_dict(),
        },
        "false_supports": {
            "errors": _summary(fs, cols) if len(fs) else None,
            "correct_negatives": _summary(neg[neg.decision != "SUPPORTS"], cols),
            "by_stratum": fs.stratum.value_counts().to_dict(),
            "stratum_base": neg.stratum.value_counts().to_dict(),
            "by_condition": fs.condition.value_counts().to_dict(),
            "distinct_author_pairs": int(fs[["author_a", "author_b"]].drop_duplicates().shape[0]),
            "most_frequent_author_count": int(
                pd.concat([fs.author_a, fs.author_b]).value_counts().max()
            )
            if len(fs)
            else 0,
        },
        "false_inconsistent": {
            "errors": _summary(fi, cols) if len(fi) else None,
            "correct_positives": _summary(pos[pos.decision != "INCONSISTENT"], cols),
            "by_condition": fi.condition.value_counts().to_dict(),
        },
        "spearman_llr_vs_descriptor_negatives": {
            c: float(neg["llr"].rank().corr(neg[c].rank()))
            for c in cols[1:]
            if neg[c].notna().any()
        },
    }
    report = _clean(report)
    h = hashlib.sha256(json.dumps(report, sort_keys=True, default=str).encode()).hexdigest()[:8]
    dest = a.out / f"w3e_failures-{a.register}-{h}"
    dest.mkdir(parents=True, exist_ok=True)
    write_json(dest / "report.json", report)
    print(dest)
    print(json.dumps(report, indent=1, default=str))


if __name__ == "__main__":
    main()
