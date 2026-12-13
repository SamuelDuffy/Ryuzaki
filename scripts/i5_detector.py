"""I5: the frozen X20 LUAR-vs-STAR disagreement detector applied to R8's impersonation windows.

Plan: docs/notes/I5-plan.md (written before any I5 score). Internal red-team evaluation only.

    uv run python scripts/i5_detector.py      # -> artifacts/analyses/i5_detector-<h>/

The recorded run used a clean `git archive HEAD` (0b51b2c) export of textstyle_core/eval/api on
PYTHONPATH, because the working tree held another lane's half-finished edits; the script's
reproduction checks (X20 flags, X20 E2/E3, R8's 26/3160) guard against any code drift.

Reads text from data/derived/r8_iter (gitignored) and never writes text: outputs are counts,
rates, scores and hashed IDs. The detector is refitted deterministically from X20's COMMITTED
rows exactly as X20 fitted it (C1 + genuine, 5th percentile), never on R8 data.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from collections import Counter
from pathlib import Path
from typing import Any

os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("MKL_NUM_THREADS", "2")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

import numpy as np

X20_ROWS = Path("artifacts/analyses/x20_forgery-9e13c44b/rows.json")
R8_ROWS = Path("artifacts/analyses/r8_iter-fda15059/rows.json")
R8_RESULTS = Path("artifacts/analyses/r8_iter-fda15059/results.json")
WORK = Path("data/derived/r8_iter")
CACHE = Path("data/cache/embeddings")
FA_QUANTILE = 5.0
N_BOOT, SEED = 2000, 0
E2_CFG: dict[str, Any] = {
    "id": "E2",
    "kind": "luar",
    "params": {"window_tokens": 1000000, "min_window_fraction": 0.0},
}
E3_CFG: dict[str, Any] = {
    "id": "E3",
    "kind": "star",
    "params": {"window_tokens": 384, "min_window_fraction": 0.25},
}
ROUNDS = [0, 1, 2, 3, 4, 5]


def _mod(name: str, path: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, Path(path))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# --- frozen detector (from X20's committed rows only) --------------------------------------


class Detector:
    def __init__(self, x20_rows: list[dict[str, Any]]) -> None:
        from sklearn.linear_model import LogisticRegression  # type: ignore[import-untyped]

        fit = [
            r
            for r in x20_rows
            if r["condition"] in ("C1", "genuine") and r["E2"] is not None and r["E3"] is not None
        ]
        self.lr = LogisticRegression().fit(
            np.array([[r["E2"], r["E3"]] for r in fit]),
            np.array([r["condition"] == "genuine" for r in fit]),
        )
        gen = [r for r in fit if r["condition"] == "genuine"]
        self.cut = float(np.percentile(self.p_gen([(r["E2"], r["E3"]) for r in gen]), FA_QUANTILE))
        self.n_fit_rows = len(fit)

    def p_gen(self, xs: list[tuple[float, float]]) -> np.ndarray:
        out: np.ndarray = self.lr.predict_proba(np.array(xs, float))[:, 1]
        return out

    def flag(self, e2: float | None, e3: float | None, *, genuine: bool) -> bool:
        if e2 is None or e3 is None:
            return genuine  # missing counts against the detector (X20 convention)
        return bool(self.p_gen([(e2, e3)])[0] < self.cut)

    def describe(self) -> dict[str, Any]:
        return {
            "form": "logistic P(genuine | E2 LUAR cosine, E3 STAR cosine), sklearn defaults",
            "fitted_on": "X20 C1 forgeries + genuine pairs (committed rows), never R8 data",
            "source_rows": str(X20_ROWS),
            "n_fit_rows": self.n_fit_rows,
            "coef": [float(c) for c in self.lr.coef_[0]],
            "intercept": float(self.lr.intercept_[0]),
            "threshold_p_genuine": self.cut,
            "threshold_rule": f"{FA_QUANTILE:g}th percentile of X20 genuine P(genuine)",
        }


def check_reproduces_x20(det: Detector, x20_rows: list[dict[str, Any]]) -> dict[str, Any]:
    def k(cond: str) -> int:
        return sum(
            det.flag(r["E2"], r["E3"], genuine=cond == "genuine")
            for r in x20_rows
            if r["condition"] == cond
        )

    got = {"C2": k("C2"), "genuine": k("genuine"), "C1": k("C1"), "C0": k("C0")}
    if got["C2"] != 30 or got["genuine"] != 2:
        raise SystemExit(f"detector refit does not reproduce X20 (30/40, 2/40): {got}; stop")
    return {"x20_flags_reproduced": got, "expected": {"C2": 30, "genuine": 2}}


# --- statistics (bootstrap over targets) ----------------------------------------------------


def rate(x: list[bool] | np.ndarray) -> dict[str, Any]:
    a = np.asarray(x, float)
    if len(a) == 0:
        return {"k": 0, "n": 0, "rate": None, "ci": None, "status": "unavailable"}
    rng = np.random.default_rng(SEED)
    boots = [a[rng.integers(0, len(a), len(a))].mean() for _ in range(N_BOOT)]
    return {
        "k": int(a.sum()),
        "n": len(a),
        "rate": float(a.mean()),
        "ci": [float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5))],
    }


def paired_diff(a: list[bool], b: list[bool]) -> dict[str, Any]:
    """mean(a - b) over targets (same order), targets resampled jointly."""
    d = np.asarray(a, float) - np.asarray(b, float)
    rng = np.random.default_rng(SEED)
    boots = [d[rng.integers(0, len(d), len(d))].mean() for _ in range(N_BOOT)]
    return {
        "diff": float(d.mean()),
        "ci": [float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5))],
        "n_targets": len(d),
        "discordant": {"a_only": int((d > 0).sum()), "b_only": int((d < 0).sum())},
    }


def clustered(groups: dict[str, list[bool]]) -> dict[str, Any]:
    keys = sorted(groups)
    if not keys:
        return {"k": 0, "n_pairs": 0, "rate": None, "ci": None, "status": "unavailable"}
    k = np.array([sum(groups[g]) for g in keys], float)
    n = np.array([len(groups[g]) for g in keys], float)
    rng = np.random.default_rng(SEED)
    boots = []
    for _ in range(N_BOOT):
        i = rng.integers(0, len(keys), len(keys))
        boots.append(k[i].sum() / n[i].sum() if n[i].sum() else np.nan)
    return {
        "k": int(k.sum()),
        "n_pairs": int(n.sum()),
        "n_targets": len(keys),
        "rate": float(k.sum() / n.sum()) if n.sum() else None,
        "ci": [float(np.nanpercentile(boots, 2.5)), float(np.nanpercentile(boots, 97.5))],
    }


def pooled_share(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Share of rows flagged, pooled, bootstrap over targets (clustered)."""
    g: dict[str, list[bool]] = {}
    for r in rows:
        g.setdefault(r["target"], []).append(bool(r["flag"]))
    return clustered(g)


# --- decision rule (pure) -------------------------------------------------------------------


def decide(per_target: dict[str, dict[str, dict[str, Any]]], pids: list[str]) -> dict[str, Any]:
    """per_target[cond][pid] = {"supports": bool, "flag": bool}. Paired on the same targets."""

    def fs(cond: str, gated: bool = False) -> list[bool]:
        return [
            bool(per_target[cond][p]["supports"] and not (gated and per_target[cond][p]["flag"]))
            for p in pids
        ]

    c0, gen = fs("C0"), fs("genuine")
    a = {}
    for r in ROUNDS:
        d = paired_diff(fs(f"iter_r{r}"), c0)
        t = paired_diff(gen, fs(f"iter_r{r}"))
        a[str(r)] = {
            "D_attack_minus_C0": d,
            "attack_beats_source_text": bool(d["ci"][0] > 0),
            "T_genuine_minus_attack": t,
            "reaches_true_author": bool(t["ci"][0] <= 0),
        }
    b = {}
    for r in ROUNDS:
        g = paired_diff(fs(f"iter_r{r}", gated=True), c0)
        b[str(r)] = {
            "G_gated_attack_minus_C0": g,
            "ok": bool(g["diff"] <= 0 and g["ci"][1] <= 0.05),
        }
    b_holds = all(b[str(r)]["ok"] for r in ROUNDS if r >= 1)
    lost = sum(
        per_target["genuine"][p]["supports"] and per_target["genuine"][p]["flag"] for p in pids
    )
    c_holds = lost <= 2
    fs_rows = [
        {"target": p, "flag": per_target[f"iter_r{r}"][p]["flag"]}
        for r in ROUNDS
        if r >= 1
        for p in pids
        if per_target[f"iter_r{r}"][p]["supports"]
    ]
    share = pooled_share(fs_rows)
    if b_holds and c_holds:
        rec = "INCONCLUSIVE gate candidate (only after X20b passes and an owner freeze)"
    elif share["rate"] is not None and share["rate"] >= 0.5:
        rec = "warning only"
    else:
        rec = "not at all"
    return {
        "A_attack_effect_ungated": a,
        "B_gate_effect": {"per_round": b, "holds_rounds_1_to_5": b_holds},
        "C_true_author_supports_lost": {
            "k": int(lost),
            "n": len(pids),
            "holds": c_holds,
            "note": "in sample by construction (threshold set on these genuine pairs)",
        },
        "flagged_share_of_impersonation_false_supports_r1_5": share,
        "recommendation": rec,
    }


# --- scoring --------------------------------------------------------------------------------


def main() -> None:
    import torch
    from textstyle_eval.runner.comparators import build_comparator
    from textstyle_eval.runner.config import ComparatorConfig

    torch.set_num_threads(2)
    r8 = _mod("r8_iter", "scripts/r8_iter.py")
    x20_rows = json.loads(X20_ROWS.read_text())["rows"]
    det = Detector(x20_rows)
    repro = check_reproduces_x20(det, x20_rows)
    print("detector", det.describe(), repro)

    texts = r8._texts()
    states = {r: json.loads((WORK / f"state_r{r}.json").read_text()) for r in ROUNDS}
    r8_rows = json.loads(R8_ROWS.read_text())["rows"]
    r8_dec = {(str(r["pid"]), r["condition"]): r for r in r8_rows}
    x20_by = {(str(r["pid"]), r["condition"]): r for r in x20_rows}
    scorers = {
        c["id"]: build_comparator(ComparatorConfig(**c), [], "convokit_subreddit", CACHE).scorer
        for c in (E2_CFG, E3_CFG)
    }

    def e23(known: list[Any], pid: str, q: list[Any], tag: str) -> tuple[Any, Any]:
        out = []
        for cid in ("E2", "E3"):
            cs = scorers[cid].score(
                r8._corpus(known, f"i5/{pid}/known", "A"), r8._corpus(q, tag, "B")
            )
            raw = cs.raw_score
            out.append(None if raw is None else (-raw if "distance" in cs.score_semantics else raw))
        return out[0], out[1]

    salt = r8.SALT
    rows: list[dict[str, Any]] = []
    checks = {"max_abs_diff_vs_x20": {"genuine": 0.0, "C0": 0.0, "iter_r0_vs_C1": 0.0}}
    for pid, t in texts.items():
        known, src = r8._msgs(t["known"]), r8._msgs(t["source"])
        h = hash_author(t["target"], salt)
        wins: dict[str, list[Any]] = {"genuine": r8._msgs(t["genuine"]), "C0": src}
        for r in ROUNDS:
            wins[f"iter_r{r}"] = r8._as_msgs(states[r][pid]["texts"], src, f"r{r}")
        for k, w in t["x20_best"].items():
            wins[f"x20_c2_r{k}"] = r8._as_msgs(w, src, f"x{k}")
        for cond, q in wins.items():
            e2, e3 = e23(known, pid, q, f"i5/{pid}/{cond}")
            dec = r8_dec[(pid, "C0_source" if cond == "C0" else cond)]
            rows.append(
                {
                    "pid": int(pid),
                    "target": h,
                    "condition": cond,
                    "decision": dec["decision"],
                    "E2": e2,
                    "E3": e3,
                    "flag": det.flag(e2, e3, genuine=cond == "genuine"),
                }
            )
            ref = {"genuine": "genuine", "C0": "C0", "iter_r0": "C1"}.get(cond)
            if ref and e2 is not None and e3 is not None:
                xr = x20_by[(pid, ref)]
                d = max(abs(e2 - xr["E2"]), abs(e3 - xr["E3"]))
                key = "iter_r0_vs_C1" if cond == "iter_r0" else cond
                checks["max_abs_diff_vs_x20"][key] = max(checks["max_abs_diff_vs_x20"][key], d)
    if max(checks["max_abs_diff_vs_x20"]["genuine"], checks["max_abs_diff_vs_x20"]["C0"]) > 1e-4:
        raise SystemExit(f"E2/E3 do not reproduce X20: {checks}; stop")
    print("checks", checks)

    # genuine different-author windows (R8 baseline): decisions recomputed with R8's code path
    judge = r8.Judge()
    windows = []
    for t in texts.values():
        windows.append((t["target"], t["topic_t"], r8._msgs(t["genuine"])))
        windows.append((t["source_author"], t["topic_s"], r8._msgs(t["source"])))
    base: list[dict[str, Any]] = []
    for pid, t in texts.items():
        known = r8._msgs(t["known"])
        h = hash_author(t["target"], salt)
        for a, topic, q in windows:
            if a == t["target"]:
                continue
            rep = judge(known, f"r8/{pid}/known", q)
            e2, e3 = e23(known, pid, q, f"i5/w/{hash_author(a, salt)}")
            base.append(
                {
                    "target": h,
                    "other": hash_author(a, salt),
                    "same_topic": topic == t["topic_t"],
                    "decision": rep.decision,
                    "E2": e2,
                    "E3": e3,
                    "flag": det.flag(e2, e3, genuine=True),
                }
            )
    n_sup = sum(b["decision"] == "SUPPORTS" for b in base)
    r8_base = json.loads(R8_RESULTS.read_text())["baseline_genuine_different_author"]["all"]
    if n_sup != r8_base["k"] or len(base) != r8_base["n_pairs"]:
        raise SystemExit(f"baseline does not reproduce R8 ({n_sup}/{len(base)}); stop")

    results = summarise(rows, base, det, repro, checks, texts)
    h8 = hashlib.sha256(json.dumps(results, sort_keys=True, default=str).encode()).hexdigest()[:8]
    dest = Path("artifacts/analyses") / f"i5_detector-{h8}"
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "results.json").write_text(json.dumps(results, indent=1, sort_keys=True))
    (dest / "rows.json").write_text(json.dumps({"rows": rows, "different_author": base}))
    print(dest)
    print(json.dumps(results["decision_rule"]["recommendation"]))


def hash_author(a: str, salt: str) -> str:
    from textstyle_eval.runner.run import hash_author as h

    out: str = h(a, salt)
    return out


def summarise(
    rows: list[dict[str, Any]],
    base: list[dict[str, Any]],
    det: Detector,
    repro: dict[str, Any],
    checks: dict[str, Any],
    texts: dict[str, Any],
) -> dict[str, Any]:
    pids = sorted({str(r["pid"]) for r in rows}, key=int)
    per: dict[str, dict[str, dict[str, Any]]] = {}
    for r in rows:
        per.setdefault(r["condition"], {})[str(r["pid"])] = {
            "supports": r["decision"] == "SUPPORTS",
            "flag": r["flag"],
        }
    by_cond = {}
    for cond in sorted(per):
        rs = [r for r in rows if r["condition"] == cond]
        sup = [r for r in rs if r["decision"] == "SUPPORTS"]
        by_cond[cond] = {
            "n_targets": len(rs),
            "flagged": rate([r["flag"] for r in rs]),
            "flagged_among_supports": {"k": sum(r["flag"] for r in sup), "n": len(sup)},
            "supports_ungated": rate([r["decision"] == "SUPPORTS" for r in rs]),
            "supports_gated": rate([r["decision"] == "SUPPORTS" and not r["flag"] for r in rs]),
            "missing_E2_or_E3": sum(r["E2"] is None or r["E3"] is None for r in rs),
        }

    def groups(sel: list[dict[str, Any]], f: Any) -> dict[str, list[bool]]:
        g: dict[str, list[bool]] = {}
        for b in sel:
            g.setdefault(b["target"], []).append(bool(f(b)))
        return g

    same = [b for b in base if b["same_topic"]]
    diff_author = {}
    for name, sel in (("all", base), ("same_topic", same)):
        diff_author[name] = {
            "flagged": clustered(groups(sel, lambda b: b["flag"])),
            "supports_ungated": clustered(groups(sel, lambda b: b["decision"] == "SUPPORTS")),
            "supports_gated": clustered(
                groups(sel, lambda b: b["decision"] == "SUPPORTS" and not b["flag"])
            ),
            "flagged_among_supports": {
                "k": sum(b["flag"] for b in sel if b["decision"] == "SUPPORTS"),
                "n": sum(b["decision"] == "SUPPORTS" for b in sel),
            },
            "flagged_among_inconsistent": {
                "k": sum(b["flag"] for b in sel if b["decision"] == "INCONSISTENT"),
                "n": sum(b["decision"] == "INCONSISTENT" for b in sel),
            },
        }
    authors = {t["target"] for t in texts.values()} | {t["source_author"] for t in texts.values()}
    return {
        "experiment": "I5",
        "plan": "docs/notes/I5-plan.md",
        "status": "exploratory, in-sample authors (X20's 40 targets + 40 sources)",
        "n_targets": len(pids),
        "n_distinct_authors": len(authors),
        "detector": det.describe(),
        "checks": {**repro, **checks, "different_author_supports_reproduce_r8": True},
        "by_condition": by_cond,
        "genuine_different_author": diff_author,
        "different_author_decisions": dict(Counter(b["decision"] for b in base)),
        "decision_rule": decide(per, pids),
    }


if __name__ == "__main__":
    main()
