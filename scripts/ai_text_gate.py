"""AI-assisted-text gate (X10c): detect locally-LLM-rewritten message windows, and measure what
gating does to the X10b failure (both sides AI-rewritten -> different people "match").

    uv run python scripts/ai_text_gate.py --fit enron [--eval sms] [--out artifacts/analyses]

Data: data/derived/x10b/<ds>/{to_rewrite.jsonl, rewrites.jsonl} (originals + polish/regenerate
rewrites of the SAME messages; rewrites tidied exactly as in X10b scoring). Authors of the fit
dataset are split by hash: half A fits the classifier (textstyle_core.quality.register
.RegisterGate with labels human/ai), half B is the in-domain evaluation. --eval adds a
cross-genre evaluation on another dataset's rewrites (never fit on).

Reports (counts/rates only, no text):
  1. window detection: AUC and flag rates for human vs polish vs regenerate windows (5 and 10
     messages), in-domain (half B) and cross-genre;
  2. gate effect on X10b pairs among half-B authors (10 vs 10 messages, LUAR E2 and the other
     comparators from scores.parquet): for each condition, share of pairs gated (either side
     flagged -> INCONCLUSIVE) and the false-match / hit rate among the pairs that remain, at the
     X10b fixed threshold.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import pickle
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score  # type: ignore[import-untyped]
from textstyle_core.quality.register import RegisterGate
from textstyle_eval.artifacts.io import write_json
from textstyle_eval.runner.run import hash_author

_spec = importlib.util.spec_from_file_location(
    "x10b", Path(__file__).with_name("x10b_aiwriting.py")
)
assert _spec is not None and _spec.loader is not None
x10b = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(x10b)

THRESHOLDS = (0.5, 0.7, 0.9)


def _half(author: str) -> str:
    return "A" if int(hashlib.sha256(f"ai:{author}".encode()).hexdigest(), 16) % 2 == 0 else "B"


def load(ds: str) -> dict[str, dict[str, dict[str, list[str]]]]:
    """{author: {side: {mode: [texts in a fixed order]}}} using the X10b samples."""
    spec = x10b.DATASETS[ds]
    d = Path("data/derived/x10b") / ds
    rw: dict[tuple[str, str], str] = {}
    for line in (d / "rewrites.jsonl").open(encoding="utf-8"):
        r = json.loads(line)
        rw[(r["id"], r["mode"])] = x10b.tidy_rewrite(r["text"])[0]
    _, built = x10b._build_dataset(Path(spec["config"]), Path("."))
    samples = x10b._samples(list(built.messages), spec["k"])
    out: dict[str, dict[str, dict[str, list[str]]]] = {}
    for a, s in samples.items():
        out[a] = {}
        for side in ("known", "questioned"):
            out[a][side] = {"orig": [m.text for m in s[side]]}
            for mode in ("polish", "regenerate"):
                out[a][side][mode] = [rw[(m.message_id, mode)] for m in s[side]]
    out["__salt__"] = {"_": {"_": [built.split_manifest.manifest_hash]}}
    return out


def _windows(texts: list[str], w: int) -> list[list[str]]:
    return [texts[i : i + w] for i in range(0, len(texts) - w + 1, w)]


def detection(gate: RegisterGate, data: dict[str, Any], authors: list[str]) -> dict[str, Any]:
    ai_col = gate.classes.index("ai")
    res: dict[str, Any] = {}
    for w in (5, 10):
        scores: dict[str, list[float]] = defaultdict(list)
        for a in authors:
            for side in ("known", "questioned"):
                for mode, texts in data[a][side].items():
                    wins = _windows(texts, w)
                    if wins:
                        scores[mode] += gate.predict_proba(wins)[:, ai_col].tolist()
        h = np.array(scores["orig"])
        row: dict[str, Any] = {"n_windows": {m: len(v) for m, v in scores.items()}}
        for mode in ("polish", "regenerate"):
            ai = np.array(scores[mode])
            row[f"auc_human_vs_{mode}"] = float(
                roc_auc_score(np.r_[np.zeros(len(h)), np.ones(len(ai))], np.r_[h, ai])
            )
        row["flag_rate"] = {
            m: {str(t): float((np.array(v) >= t).mean()) for t in THRESHOLDS}
            for m, v in scores.items()
        }
        res[f"w{w}"] = row
    return res


def gate_effect(
    gate: RegisterGate, data: dict[str, Any], authors: list[str], ds: str
) -> dict[str, Any]:
    salt = data["__salt__"]["_"]["_"][0]
    results_dirs = sorted(
        Path("artifacts/analyses").glob(f"x10b_{ds}-*"), key=lambda p: p.stat().st_mtime
    )
    if not results_dirs:
        return {"status": "unavailable", "reason": f"no x10b_{ds} analysis yet"}
    rdir = results_dirs[-1]
    res_json = json.loads((rdir / "results.json").read_text())
    scores = pd.read_parquet(rdir / "scores.parquet")
    ai_col = gate.classes.index("ai")
    p_ai = {  # P(ai) of each (author hash, side, mode) 10-message side
        (hash_author(a, salt), side, mode): float(gate.predict_proba([texts])[0, ai_col])
        for a in authors
        for side in ("known", "questioned")
        for mode, texts in data[a][side].items()
    }
    keep = {hash_author(a, salt) for a in authors}
    sc = scores[scores.author_a.isin(keep) & scores.author_b.isin(keep)].copy()
    out: dict[str, Any] = {"source": str(rdir), "n_authors": len(keep)}
    for cid, g0 in sc.groupby("comparator"):
        thr = next(r["fixed_threshold"] for r in res_json["results"] if r["comparator"] == cid)
        per: dict[str, Any] = {}
        for cond, (kmode, qmode) in x10b.CONDITIONS.items():
            g = g0[g0.condition == cond]
            pk = g.author_a.map(lambda h, m=kmode: p_ai[(h, "known", m)])
            pq = g.author_b.map(lambda h, m=qmode: p_ai[(h, "questioned", m)])
            row: dict[str, Any] = {"n_pairs": len(g)}
            for t in THRESHOLDS:
                gated = (pk >= t) | (pq >= t)
                rest = g[~gated]
                neg, pos = rest[rest.label == 0], rest[rest.label == 1]
                row[str(t)] = {
                    "share_gated": float(gated.mean()),
                    "false_match_rate_ungated": float((neg.score >= thr).mean())
                    if len(neg)
                    else None,
                    "n_neg_ungated": len(neg),
                    "hit_rate_ungated": float((pos.score >= thr).mean()) if len(pos) else None,
                    "n_pos_ungated": len(pos),
                }
            neg_all, pos_all = g[g.label == 0], g[g.label == 1]
            row["no_gate"] = {
                "false_match_rate": float((neg_all.score >= thr).mean()),
                "hit_rate": float((pos_all.score >= thr).mean()),
            }
            per[cond] = row
        out[str(cid)] = per
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fit", default="enron")
    ap.add_argument("--eval", default=None)
    ap.add_argument("--out", type=Path, default=Path("artifacts/analyses"))
    args = ap.parse_args()
    data = load(args.fit)
    authors = sorted(a for a in data if a != "__salt__")
    fit_a = [a for a in authors if _half(a) == "A"]
    eval_b = [a for a in authors if _half(a) == "B"]
    xs, ys = [], []
    for a in fit_a:
        for side in ("known", "questioned"):
            for mode, texts in data[a][side].items():
                for win in _windows(texts, 5):
                    xs.append(win)
                    ys.append("human" if mode == "orig" else "ai")
    gate = RegisterGate().fit(xs, ys)
    report: dict[str, Any] = {
        "fit_dataset": args.fit,
        "n_fit_authors": len(fit_a),
        "n_eval_authors": len(eval_b),
        "fit_windows": {"human": ys.count("human"), "ai": ys.count("ai")},
        "generator": "Qwen2.5-7B-Instruct-4bit (local, greedy); polish + regenerate prompts (X10b)",
        "in_domain_detection": detection(gate, data, eval_b),
        "in_domain_gate_effect": gate_effect(gate, data, eval_b, args.fit),
    }
    if args.eval:
        ev = load(args.eval)
        ev_authors = sorted(a for a in ev if a != "__salt__")
        report["cross_genre"] = {
            "dataset": args.eval,
            "n_authors": len(ev_authors),
            "detection": detection(gate, ev, ev_authors),
            "gate_effect": gate_effect(gate, ev, ev_authors, args.eval),
        }
    h = hashlib.sha256(json.dumps(report, sort_keys=True, default=str).encode()).hexdigest()[:8]
    out = args.out / f"ai_text_gate-{h}"
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "report.json", report)
    Path("data/models").mkdir(parents=True, exist_ok=True)
    with Path(f"data/models/ai_text_gate-{h}.pkl").open("wb") as f:
        pickle.dump(gate, f)
    print(out)
    print(json.dumps(report["in_domain_detection"], indent=1)[:1500])


if __name__ == "__main__":
    main()
