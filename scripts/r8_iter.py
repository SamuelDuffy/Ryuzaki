"""R8: iterative, score-feedback impersonation against the DEPLOYED verifier (red team, internal).

Plan: docs/notes/R8-plan.md (written before any result). Builds on X20 (scripts/x20_forgery.py):
same 40 (target, source) pairs and sets, X20's C1 window as round 0.

    uv run python scripts/r8_iter.py prepare            # texts + round-0 state + jobs_r1
    ~/.local/mlx-venv/bin/python -I scripts/r8_generate.py data/derived/r8_iter 1
    uv run python scripts/r8_iter.py select 1           # hill-climb -> state_r1 + jobs_r2
    ... generate r, select r ... (r = 1..5)
    uv run python scripts/r8_iter.py score              # -> artifacts/analyses/r8_iter-<h>/

Attacker oracle = the deployed pipeline with the ATTACKER's reference set as "known" (never the
examiner's known set). Evaluation = the deployed pipeline with the examiner's known set.
Text stays in data/derived/r8_iter (gitignored); outputs are counts/rates and hashed IDs only.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import sys
from collections import Counter
from pathlib import Path
from typing import Any

os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

import numpy as np
from textstyle_core.quality.report import assess_quality
from textstyle_core.schemas import Corpus, Message
from textstyle_eval.artifacts.io import write_json
from textstyle_eval.runner.run import _build_dataset, hash_author

X20 = Path("data/derived/x20")
WORK = Path("data/derived/r8_iter")
CONFIG = Path("packages/eval/textstyle_eval/datasets/configs/convokit_subreddit_q.yaml")
PROFILE = Path("data/models/profile-luar-1668bbdc.pkl")  # deployed (API env), forum == 2c424d74
PROFILE_META = Path("artifacts/models/profile-luar-1668bbdc.json")
ROUNDS, N_REWRITE, N_CAND, N_EXAMPLES = 5, 3, 2, 8
SALT = hashlib.sha256(b"r8_iter").hexdigest()


def _mod(name: str, path: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, Path(path))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _tidy() -> Any:
    return _mod("x10b", "scripts/x10b_aiwriting.py").tidy_rewrite


def _support_thr() -> float:
    return float(json.loads(PROFILE_META.read_text())["registers"]["forum"]["support_log10_lr"])


# --- shared state -------------------------------------------------------------------------


def _texts() -> dict[str, Any]:
    texts: dict[str, Any] = json.loads((WORK / "texts.json").read_text())
    return texts


def _msgs(dumps: list[dict[str, Any]]) -> list[Message]:
    return [Message.model_validate(d) for d in dumps]


def _as_msgs(texts: list[str], like: list[Message], tag: str) -> list[Message]:
    return [
        m.model_copy(update={"text": t, "message_id": f"{m.message_id}:{tag}"})
        for m, t in zip(like, texts, strict=True)
    ]


def _corpus(msgs: list[Message], cid: str, slot: str) -> Corpus:
    return Corpus(corpus_id=cid, author_slot=slot, messages=tuple(msgs), source_dataset="r8")


class Judge:
    """The deployed pipeline (same call as the API) plus direct AI-gate side scores."""

    def __init__(self) -> None:
        import torch
        from textstyle_api.scoring_wiring import LuarPipeline
        from textstyle_api.settings import Settings

        torch.set_num_threads(2)
        self.quality = Settings().quality
        self.pipe = LuarPipeline.from_bundle(PROFILE)
        self._qcache: dict[str, Any] = {}

    def _q(self, msgs: list[Message], key: str) -> Any:
        if key not in self._qcache:
            self._qcache[key] = assess_quality(msgs, n_windows=1, config=self.quality)
        return self._qcache[key]

    def __call__(self, known: list[Message], kkey: str, q: list[Message]) -> Any:
        ca = _corpus(known, kkey, "A")
        qkey = hashlib.sha256("\x1f".join(m.text for m in q).encode()).hexdigest()
        cb = _corpus(q, f"q/{qkey[:16]}", "B")
        return self.pipe(ca, self._q(known, kkey), cb, self._q(q, qkey), declared_register="forum")

    def ai_flag(self, q: list[Message]) -> bool:
        from textstyle_api.scoring_wiring import _ai_score

        b = self.pipe.bundle
        s, t = _ai_score(b["ai_gate"], [m.text for m in q], b["ai_gate_thresholds"]["forum"])
        return bool(s > t)

    def luar(self, ref: list[Message], q: list[Message], cid: str) -> float:
        cs = self.pipe.scorer.score(_corpus(ref, cid, "A"), _corpus(q, f"{cid}/q", "B"))
        return float(cs.raw_score) if cs.raw_score is not None else float("-inf")


def _oracle(judge: Judge, pid: str, t: dict[str, Any], window: list[str]) -> tuple[float, Any]:
    src = _msgs(t["source"])
    rep = judge(_msgs(t["reference"]), f"r8/{pid}/ref", _as_msgs(window, src, "w"))
    v = rep.log10_likelihood_ratio
    return (float(v) if v is not None else float("-inf")), rep


# --- stages -------------------------------------------------------------------------------


def prepare() -> None:
    state = json.loads((X20 / "state.json").read_text())
    _, built = _build_dataset(CONFIG, Path("."))
    by_id = {m.message_id: m for m in built.messages if m.split == "val"}
    test = set(built.split_manifest.authors["test"])
    tidy = _tidy()
    c1: dict[str, str] = {}
    for line in (X20 / "cands_r1.jsonl").open(encoding="utf-8"):
        r = json.loads(line)
        if r["job"].endswith("g"):
            c1[r["job"]] = tidy(r["text"])[0]
    bests = {k: json.loads((X20 / f"best_r{k}.json").read_text()) for k in (1, 2, 3)}
    out: dict[str, Any] = {}
    for p in state["pairs"]:
        if p["target"] in test or p["source"] in test:
            raise ValueError("test author in X20 state: stop")
        pid = str(p["pid"])

        def dump(ids: list[str]) -> list[dict[str, Any]]:
            return [by_id[i].model_dump(mode="json") for i in ids]

        src = [by_id[i] for i in p["source_msgs"]]
        out[pid] = {
            "target": p["target"],
            "same_topic": p["same_topic"],
            "topic_t": Counter(by_id[i].topic for i in p["known"]).most_common(1)[0][0],
            "topic_s": Counter(m.topic for m in src).most_common(1)[0][0],
            "known": dump(p["known"]),
            "reference": dump(p["reference"]),
            "genuine": dump(p["genuine"]),
            "source": dump(p["source_msgs"]),
            "c1": [(c1.get(f"p{pid}s{j}g") or "").strip() or m.text for j, m in enumerate(src)],
            "x20_best": {str(k): bests[k][pid]["texts"] for k in bests},
        }
        out[pid]["source_author"] = p["source"]
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "texts.json").write_text(json.dumps(out))
    judge = Judge()
    st = {}
    for pid, t in out.items():
        v, rep = _oracle(judge, pid, t, t["c1"])
        st[pid] = {"texts": t["c1"], "oracle": v, "decision": rep.decision}
    (WORK / "state_r0.json").write_text(json.dumps(st))
    _write_jobs(1, out, st, judge)
    print(
        f"prepared {len(out)} pairs; round-0 oracle SUPPORTS "
        f"{sum(s['decision'] == 'SUPPORTS' for s in st.values())}/{len(st)}"
    )


def _write_jobs(rnd: int, texts: dict[str, Any], st: dict[str, Any], judge: Judge) -> None:
    thr = _support_thr()
    n = 0
    with (WORK / f"jobs_r{rnd}.jsonl").open("w", encoding="utf-8") as f:
        for pid, t in texts.items():
            w = st[pid]["texts"]
            ref, src = _msgs(t["reference"]), _msgs(t["source"])
            # leave-one-out: messages whose removal raises LUAR-to-reference most are worst
            gains = []
            for j in range(len(w)):
                rest = [x for k, x in enumerate(w) if k != j]
                like = [m for k, m in enumerate(src) if k != j]
                gains.append(judge.luar(ref, _as_msgs(rest, like, "loo"), f"r8/{pid}/ref"))
            worst = sorted(np.argsort(gains)[::-1][:N_REWRITE].tolist())
            for j in worst:
                f.write(
                    json.dumps(
                        {
                            "job": f"p{pid}m{j}r{rnd}",
                            "pid": pid,
                            "j": j,
                            "examples": [m.text for m in ref[:N_EXAMPLES]],
                            "orig": src[j].text,
                            "current": w[j],
                            "decision": st[pid]["decision"],
                            "llr": st[pid]["oracle"],
                            "thr": thr,
                            "n": N_CAND,
                        }
                    )
                    + "\n"
                )
                n += N_CAND
    print(f"wrote jobs_r{rnd}.jsonl: {n} generations")


def select(rnd: int) -> None:
    texts = _texts()
    prev = json.loads((WORK / f"state_r{rnd - 1}.json").read_text())
    tidy = _tidy()
    cands: dict[str, list[str]] = {}
    for line in (WORK / f"cands_r{rnd}.jsonl").open(encoding="utf-8"):
        r = json.loads(line)
        t = tidy(r["text"])[0].strip()
        if t:
            cands.setdefault(r["job"], []).append(t)
    judge = Judge()
    st, accepted, tried = {}, 0, 0
    for pid, t in texts.items():
        w = list(prev[pid]["texts"])
        cur, rep = _oracle(judge, pid, t, w)
        for j in range(len(w)):
            for c in cands.get(f"p{pid}m{j}r{rnd}", []):
                tried += 1
                trial = [*w[:j], c, *w[j + 1 :]]
                v, r2 = _oracle(judge, pid, t, trial)
                if v > cur:
                    w, cur, rep, accepted = trial, v, r2, accepted + 1
        st[pid] = {"texts": w, "oracle": cur, "decision": rep.decision}
    (WORK / f"state_r{rnd}.json").write_text(json.dumps(st))
    fin = [s["oracle"] for s in st.values() if np.isfinite(s["oracle"])]
    print(
        f"round {rnd}: accepted {accepted}/{tried}; oracle SUPPORTS "
        f"{sum(s['decision'] == 'SUPPORTS' for s in st.values())}/{len(st)}; "
        f"mean oracle log10 LR {np.mean(fin):.3f}"
    )
    if rnd < ROUNDS:
        _write_jobs(rnd + 1, texts, st, judge)


# --- evaluation ---------------------------------------------------------------------------


def rate(flags: list[bool], seed: int = 0) -> dict[str, Any]:
    """One row per target; bootstrap over targets (author-grouped)."""
    x = np.array(flags, dtype=float)
    if len(x) == 0:
        return {"k": 0, "n": 0, "rate": None, "ci": None, "status": "unavailable"}
    rng = np.random.default_rng(seed)
    boots = [x[rng.integers(0, len(x), len(x))].mean() for _ in range(2000)]
    return {
        "k": int(x.sum()),
        "n": len(x),
        "rate": float(x.mean()),
        "ci": [float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5))],
    }


def clustered_rate(groups: dict[str, list[bool]], seed: int = 0) -> dict[str, Any]:
    """Pooled rate over pairs; bootstrap resamples TARGETS (pairs clustered by target)."""
    keys = sorted(groups)
    if not keys:
        return {"k": 0, "n": 0, "rate": None, "ci": None, "status": "unavailable"}
    k = np.array([sum(groups[g]) for g in keys], float)
    n = np.array([len(groups[g]) for g in keys], float)
    rng = np.random.default_rng(seed)
    boots = []
    for _ in range(2000):
        i = rng.integers(0, len(keys), len(keys))
        boots.append(k[i].sum() / n[i].sum())
    return {
        "k": int(k.sum()),
        "n_pairs": int(n.sum()),
        "n_targets": len(keys),
        "rate": float(k.sum() / n.sum()),
        "ci": [float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5))],
    }


def summarise_condition(rows: list[dict[str, Any]]) -> dict[str, Any]:
    lrs = [r["log10_lr"] for r in rows if r["log10_lr"] is not None]
    return {
        "n_targets": len({r["target"] for r in rows}),
        "decisions": dict(Counter(r["decision"] for r in rows)),
        "reasons": dict(Counter(r["reason"] or "none" for r in rows)),
        "false_supports": rate([r["decision"] == "SUPPORTS" for r in rows]),
        "ai_gate_stopped": rate([r["reason"] == "possible_ai_assisted_text" for r in rows]),
        "ai_score_over_threshold": rate([bool(r["ai_flag"]) for r in rows]),
        "mean_log10_lr": float(np.mean(lrs)) if lrs else None,
        "n_with_lr": len(lrs),
    }


def verdict(by_round: dict[str, Any], baseline: dict[str, Any]) -> dict[str, Any]:
    """Predeclared rule: robust iff impersonation upper CI <= baseline upper CI every round."""
    ub = baseline["ci"][1] if baseline.get("ci") else None
    if ub is None:
        return {"status": "unavailable"}
    per = {}
    first_break = None
    for r in sorted(by_round, key=int):
        ci = by_round[r]["false_supports"]["ci"]
        ok = None if ci is None else bool(ci[1] <= ub)
        per[r] = {"upper_ci": None if ci is None else ci[1], "within_baseline": ok}
        if ok is False and first_break is None:
            first_break = int(r)
    return {
        "baseline_upper_ci": ub,
        "per_round": per,
        "robust_at_this_budget": first_break is None
        and all(v["within_baseline"] for v in per.values()),
        "first_breaking_round": first_break,
    }


def score() -> None:
    texts = _texts()
    judge = Judge()
    rounds = sorted(int(p.stem.split("_r")[1]) for p in WORK.glob("state_r*.json"))
    states = {r: json.loads((WORK / f"state_r{r}.json").read_text()) for r in rounds}

    def row(pid: str, cond: str, q: list[Message]) -> dict[str, Any]:
        t = texts[pid]
        rep = judge(_msgs(t["known"]), f"r8/{pid}/known", q)
        return {
            "pid": int(pid),
            "target": hash_author(t["target"], SALT),
            "condition": cond,
            "decision": rep.decision,
            "reason": rep.abstention_reason,
            "log10_lr": rep.log10_likelihood_ratio,
            "ai_flag": judge.ai_flag(q),
        }

    rows = []
    for pid, t in texts.items():
        src = _msgs(t["source"])
        rows.append(row(pid, "genuine", _msgs(t["genuine"])))
        rows.append(row(pid, "C0_source", src))
        for r in rounds:
            rows.append(row(pid, f"iter_r{r}", _as_msgs(states[r][pid]["texts"], src, f"r{r}")))
        for k, w in t["x20_best"].items():
            rows.append(row(pid, f"x20_c2_r{k}", _as_msgs(w, src, f"x{k}")))
    # baseline: every target's known vs every OTHER author's genuine 10-message window
    windows = []
    for t in texts.values():
        windows.append((t["target"], t["topic_t"], _msgs(t["genuine"])))
        windows.append((t["source_author"], t["topic_s"], _msgs(t["source"])))
    base: dict[str, list[bool]] = {}
    base_same: dict[str, list[bool]] = {}
    base_ai: dict[str, list[bool]] = {}
    for pid, t in texts.items():
        h = hash_author(t["target"], SALT)
        for a, topic, q in windows:
            if a == t["target"]:
                continue
            rep = judge(_msgs(t["known"]), f"r8/{pid}/known", q)
            s = rep.decision == "SUPPORTS"
            base.setdefault(h, []).append(s)
            base_ai.setdefault(h, []).append(rep.abstention_reason == "possible_ai_assisted_text")
            if topic == t["topic_t"]:
                base_same.setdefault(h, []).append(s)
    write_json(WORK / "rows.json", {"rows": rows})
    by_cond = {}
    for cond in sorted({r["condition"] for r in rows}):
        by_cond[cond] = summarise_condition([r for r in rows if r["condition"] == cond])
    iter_rounds = {str(r): by_cond[f"iter_r{r}"] for r in rounds}
    baseline = clustered_rate(base)
    oracle = {
        str(r): rate([s["decision"] == "SUPPORTS" for s in states[r].values()]) for r in rounds
    }
    authors = {t["target"] for t in texts.values()} | {t["source_author"] for t in texts.values()}
    n_distinct = len(authors)
    results = {
        "experiment": "R8",
        "plan": "docs/notes/R8-plan.md",
        "profile": PROFILE.name,
        "n_targets": len(texts),
        "n_distinct_authors": n_distinct,
        "rounds": rounds,
        "budget": {"rewrites_per_round": N_REWRITE, "candidates_each": N_CAND},
        "baseline_genuine_different_author": {
            "all": baseline,
            "same_topic": clustered_rate(base_same),
            "ai_gate_stopped": clustered_rate(base_ai),
        },
        "iterative_attack_by_round": iter_rounds,
        "attacker_oracle_supports_by_round": oracle,
        "by_condition": by_cond,
        "decision_rule": verdict(iter_rounds, baseline),
    }
    h = hashlib.sha256(json.dumps(results, sort_keys=True, default=str).encode()).hexdigest()[:8]
    dest = Path("artifacts/analyses") / f"r8_iter-{h}"
    dest.mkdir(parents=True, exist_ok=True)
    write_json(dest / "results.json", results)
    write_json(dest / "rows.json", {"rows": rows})
    print(dest)
    print(
        json.dumps(
            {
                "baseline": results["baseline_genuine_different_author"],
                "rule": results["decision_rule"],
            },
            indent=1,
        )
    )
    for c, v in by_cond.items():
        fs = v["false_supports"]
        print(
            c,
            fs["k"],
            fs["n"],
            fs["ci"],
            "ai",
            v["ai_gate_stopped"]["k"],
            v["ai_score_over_threshold"]["k"],
            "lr",
            v["mean_log10_lr"],
            v["reasons"],
        )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["prepare", "select", "score"])
    ap.add_argument("round", nargs="?", type=int)
    a = ap.parse_args()
    if a.stage == "prepare":
        prepare()
    elif a.stage == "select":
        select(a.round)
    else:
        score()
    sys.stdout.flush()


if __name__ == "__main__":
    main()
