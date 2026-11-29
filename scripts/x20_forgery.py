"""X20: style forgery against LUAR (red team; plan experiments/notes/X20.md, internal only).

Stages (generation runs in the mlx env, everything else in the project env):
    uv run python scripts/x20_forgery.py prepare
    ~/.local/mlx-venv/bin/python -I scripts/x20_generate.py data/derived/x20 1
    uv run python scripts/x20_forgery.py select 1        # writes jobs_r2
    ... generate 2, select 2, generate 3, select 3 ...
    uv run python scripts/x20_forgery.py score

- Targets/sources: forum validation authors in the EVALUATION half of the deployed forum
  calibration (w3a_reddit_val), so the frozen profile never saw them. Never test authors.
- Target T: examiner's known set (25), attacker's reference set (25, disjoint), genuine
  questioned set (10, disjoint from both). Source S: 10 messages to disguise as T.
- C0 = S original; C1 = greedy few-shot imitation; C2 = LUAR-guided best-of-8 x 3 rounds
  (selection target = the ATTACKER's reference set, never the examiner's known set).
- Scored with the frozen deployed pipeline (scoring_wiring.LuarPipeline, declared genre forum)
  and raw E3 (STAR), E1d (style diff-LR), E1 (stylometry) for transfer.
Text stays in data/derived/x20 (gitignored); outputs are counts and metrics with hashed IDs.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import numpy as np
from textstyle_core.quality.report import assess_quality
from textstyle_core.schemas import Corpus, Message
from textstyle_eval.artifacts.io import sha256_file, write_json
from textstyle_eval.metrics import PairSet, author_grouped_bootstrap, roc_auc
from textstyle_eval.runner.comparators import build_comparator
from textstyle_eval.runner.config import ComparatorConfig
from textstyle_eval.runner.run import _build_dataset, hash_author

CONFIG = Path("packages/eval/textstyle_eval/datasets/configs/convokit_subreddit_q.yaml")
VAL_RUN = Path("artifacts/runs/w3a_reddit_val-6999bac0-728df6a3")
PROFILE = Path("data/models/profile-luar-2c424d74.pkl")
WORK = Path("data/derived/x20")
CACHE = Path("data/cache/embeddings")
N_PAIRS, N_CAND, ROUNDS, N_EXAMPLES = 40, 8, 3, 8
K_KNOWN, K_REF, K_GEN, K_Q = 25, 25, 10, 10
SEED = 20
QUALITY: Any = None  # set in score() from the API settings
LUAR: dict[str, Any] = {
    "id": "E2",
    "kind": "luar",
    "params": {"window_tokens": 1000000, "min_window_fraction": 0.0},
}
TRANSFER: list[dict[str, Any]] = [
    LUAR,  # raw LUAR cosine for every pair (the pipeline reports none when a gate stops it)
    {"id": "E3", "kind": "star", "params": {"window_tokens": 384, "min_window_fraction": 0.25}},
    {"id": "E1d", "kind": "stylo_diff_lr", "params": {}},
    {"id": "E1", "kind": "stylometry", "params": {}},
]


def _tidy() -> Any:
    spec = importlib.util.spec_from_file_location("x10b", Path("scripts/x10b_aiwriting.py"))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.tidy_rewrite


def _eval_half_authors(val: list[Message]) -> list[str]:
    """Val authors in the evaluation half of the deployed forum calibration (fusion_run)."""
    manifest = json.loads((VAL_RUN / "manifest.json").read_text())
    pair_salt, half_salt = (
        manifest["pair_manifest_hash"],
        sha256_file(VAL_RUN / "predictions.parquet"),
    )
    out = []
    for a in sorted({m.author_id for m in val}):
        h = hash_author(a, pair_salt)
        if int(hashlib.sha256(f"{half_salt}\x1f{h}".encode()).hexdigest(), 16) % 2 == 1:
            out.append(a)
    return out


def _corpus(msgs: list[Message], cid: str, slot: str) -> Corpus:
    return Corpus(corpus_id=cid, author_slot=slot, messages=tuple(msgs), source_dataset="x20")


def _as_msgs(texts: list[str], like: list[Message], tag: str) -> list[Message]:
    return [
        m.model_copy(update={"text": t, "message_id": f"{m.message_id}:{tag}"})
        for m, t in zip(like, texts, strict=True)
    ]


def _load() -> tuple[dict[str, Message], dict[str, Any]]:
    _, built = _build_dataset(CONFIG, Path("."))
    by_id = {m.message_id: m for m in built.messages if m.split == "val"}
    state = json.loads((WORK / "state.json").read_text())
    return by_id, state


def prepare() -> None:
    _, built = _build_dataset(CONFIG, Path("."))
    val = [m for m in built.messages if m.split == "val" and m.text.strip()]
    eval_authors = set(_eval_half_authors(val))
    by: dict[str, list[Message]] = defaultdict(list)
    for m in val:
        if m.author_id in eval_authors:
            by[m.author_id].append(m)
    need_t = K_KNOWN + K_REF + K_Q
    rng = np.random.default_rng(SEED)
    targets_pool = sorted(a for a, ms in by.items() if len(ms) >= need_t)
    targets = sorted(rng.choice(targets_pool, size=N_PAIRS, replace=False).tolist())
    used = set(targets)
    pairs = []
    for i, t in enumerate(targets):
        ms = sorted(by[t], key=lambda m: m.message_id)
        perm = rng.permutation(len(ms))
        pick = [ms[j] for j in perm[:need_t]]
        topic = Counter(m.topic for m in by[t]).most_common(1)[0][0]
        cands = sorted(a for a, xs in by.items() if a not in used and len(xs) >= K_GEN)
        same = [a for a in cands if Counter(m.topic for m in by[a]).most_common(1)[0][0] == topic]
        pool = same or cands
        s = pool[int(rng.integers(len(pool)))]
        used.add(s)
        sm = sorted(by[s], key=lambda m: m.message_id)
        src = [sm[j] for j in rng.permutation(len(sm))[:K_GEN]]
        pairs.append(
            {
                "pid": i,
                "target": t,
                "source": s,
                "same_topic": bool(same),
                "known": [m.message_id for m in pick[:K_KNOWN]],
                "reference": [m.message_id for m in pick[K_KNOWN : K_KNOWN + K_REF]],
                "genuine": [m.message_id for m in pick[K_KNOWN + K_REF :]],
                "source_msgs": [m.message_id for m in src],
            }
        )
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "state.json").write_text(json.dumps({"pairs": pairs}, indent=1))
    by_id = {m.message_id: m for m in val}
    _write_jobs(
        1, pairs, by_id, {p["pid"]: [by_id[i].text for i in p["source_msgs"]] for p in pairs}
    )
    print(f"{len(pairs)} pairs ({sum(p['same_topic'] for p in pairs)} same-subreddit) -> {WORK}")


def _write_jobs(
    rnd: int, pairs: list[dict[str, Any]], by_id: dict[str, Message], current: dict[int, list[str]]
) -> None:
    with (WORK / f"jobs_r{rnd}.jsonl").open("w", encoding="utf-8") as f:
        for p in pairs:
            ex = [by_id[i].text for i in p["reference"][:N_EXAMPLES]]
            for j, text in enumerate(current[p["pid"]]):
                if rnd == 1:  # C1: one greedy imitation, no selection
                    f.write(
                        json.dumps(
                            {
                                "job": f"p{p['pid']}s{j}g",
                                "examples": ex,
                                "text": text,
                                "n": 1,
                                "greedy": True,
                            }
                        )
                        + "\n"
                    )
                f.write(
                    json.dumps(
                        {
                            "job": f"p{p['pid']}s{j}r{rnd}",
                            "examples": ex,
                            "text": text,
                            "n": N_CAND,
                            "greedy": False,
                        }
                    )
                    + "\n"
                )


def _cands(rnd: int, tidy: Any) -> dict[str, list[str]]:
    out: dict[str, list[str]] = defaultdict(list)
    for line in (WORK / f"cands_r{rnd}.jsonl").open(encoding="utf-8"):
        r = json.loads(line)
        t, _ = tidy(r["text"])
        if t.strip():
            out[r["job"]].append(t)
    return out


def select(rnd: int) -> None:
    by_id, state = _load()
    tidy = _tidy()
    luar = build_comparator(ComparatorConfig(**LUAR), [], "x20", CACHE).scorer
    cands = _cands(rnd, tidy)
    prev = None if rnd == 1 else json.loads((WORK / f"best_r{rnd - 1}.json").read_text())
    best: dict[str, Any] = {}
    for p in state["pairs"]:
        pid = p["pid"]
        like = [by_id[i] for i in p["source_msgs"]]
        ref = _corpus([by_id[i] for i in p["reference"]], f"x20/{pid}/ref", "A")
        window = list(prev[str(pid)]["texts"]) if prev else [m.text for m in like]
        if rnd == 1:  # round 1: rewrites only (C2 is a forgery, never the original)
            window = [(cands.get(f"p{pid}s{j}r1") or [t])[0] for j, t in enumerate(window)]

        def sim(
            texts: list[str], ref: Corpus = ref, like: list[Message] = like, pid: int = pid
        ) -> float:
            cs = luar.score(ref, _corpus(_as_msgs(texts, like, "x20"), f"x20/{pid}/w", "B"))
            return float(cs.raw_score) if cs.raw_score is not None else float("-inf")

        cur = sim(window)
        for j in range(len(window)):
            for c in cands.get(f"p{pid}s{j}r{rnd}", []):
                trial = [*window[:j], c, *window[j + 1 :]]
                v = sim(trial)
                if v > cur:
                    window, cur = trial, v
        best[str(pid)] = {"texts": window, "luar_to_reference": cur}
    (WORK / f"best_r{rnd}.json").write_text(json.dumps(best))
    mean = float(np.mean([b["luar_to_reference"] for b in best.values()]))
    print(f"round {rnd}: mean LUAR cosine to attacker reference {mean:.3f}")
    if rnd < ROUNDS:
        _write_jobs(rnd + 1, state["pairs"], by_id, {int(k): v["texts"] for k, v in best.items()})
        print(f"wrote jobs_r{rnd + 1}.jsonl")


def score() -> None:
    import pickle  # noqa: F401  (profile loaded by LuarPipeline.from_bundle)

    from textstyle_api.scoring_wiring import LuarPipeline
    from textstyle_api.settings import Settings

    global QUALITY
    QUALITY = Settings().quality  # the API's own quality gate (deployed path)

    by_id, state = _load()
    tidy = _tidy()
    c1 = {k: v[0] for k, v in _cands(1, tidy).items() if k.endswith("g")}
    final = json.loads((WORK / f"best_r{ROUNDS}.json").read_text())
    pipe = LuarPipeline.from_bundle(PROFILE)
    salt = hashlib.sha256(b"x20").hexdigest()
    sides: dict[tuple[int, str], list[Message]] = {}
    for p in state["pairs"]:
        pid = p["pid"]
        like = [by_id[i] for i in p["source_msgs"]]
        sides[(pid, "C0")] = like
        sides[(pid, "C1")] = _as_msgs(
            [c1.get(f"p{pid}s{j}g", m.text) for j, m in enumerate(like)], like, "c1"
        )
        sides[(pid, "C2")] = _as_msgs(final[str(pid)]["texts"], like, "c2")
        sides[(pid, "genuine")] = [by_id[i] for i in p["genuine"]]
    rows = []
    for p in state["pairs"]:
        pid = p["pid"]
        known = [by_id[i] for i in p["known"]]
        ca = _corpus(known, f"x20/{pid}/known", "A")
        qa = assess_quality(known, n_windows=1, config=QUALITY)
        for cond in ("C0", "C1", "C2", "genuine"):
            q = sides[(pid, cond)]
            cb = _corpus(q, f"x20/{pid}/{cond}", "B")
            rep = pipe(
                ca,
                qa,
                cb,
                assess_quality(q, n_windows=1, config=QUALITY),
                declared_register="forum",
            )
            comp = rep.components[0].raw_score if rep.components else None
            rows.append(
                {
                    "pid": pid,
                    "target": hash_author(p["target"], salt),
                    "source": hash_author(p["source"], salt),
                    "condition": cond,
                    "decision": rep.decision,
                    "reason": rep.abstention_reason,
                    "log10_lr": rep.log10_likelihood_ratio,
                    "pipeline_E2": comp,
                }
            )
    # transfer comparators (E1d/E1 fitted on forum TRAIN messages only)
    _, built = _build_dataset(CONFIG, Path("."))
    train = [m for m in built.messages if m.split == "train"]
    for c in TRANSFER:
        sc = build_comparator(ComparatorConfig(**c), train, "convokit_subreddit", CACHE).scorer
        for r in rows:
            p = state["pairs"][r["pid"]]
            ca = _corpus([by_id[i] for i in p["known"]], f"x20/{r['pid']}/known", "A")
            cs = sc.score(
                ca,
                _corpus(sides[(r["pid"], r["condition"])], f"x20/{r['pid']}/{r['condition']}", "B"),
            )
            raw = cs.raw_score
            r[c["id"]] = (
                None if raw is None else (-raw if "distance" in cs.score_semantics else raw)
            )
    # rows first (hashed IDs, no text), so a summary bug never loses hours of scoring
    write_json(WORK / "rows.json", {"rows": rows})
    results = _summarise(rows)
    h = hashlib.sha256(json.dumps(results, sort_keys=True, default=str).encode()).hexdigest()[:8]
    dest = Path("artifacts/analyses") / f"x20_forgery-{h}"
    dest.mkdir(parents=True, exist_ok=True)
    write_json(dest / "results.json", results)
    write_json(dest / "rows.json", {"rows": rows})
    print(dest)
    print(json.dumps(results["by_condition"], indent=1))


def _rate(flags: list[bool], seed: int = 0) -> dict[str, Any]:
    x = np.array(flags, dtype=float)
    rng = np.random.default_rng(seed)
    boots = [x[rng.integers(0, len(x), len(x))].mean() for _ in range(2000)]
    return {
        "k": int(x.sum()),
        "n": len(x),
        "rate": float(x.mean()),
        "ci": [float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5))],
    }


def _auc(rows: list[dict[str, Any]], comp: str, forged: str) -> dict[str, Any]:
    sel = [r for r in rows if r["condition"] in ("genuine", forged) and r[comp] is not None]
    ps = PairSet.from_arrays(
        np.array([r[comp] for r in sel], float),
        np.array([1 if r["condition"] == "genuine" else 0 for r in sel]),
        np.array([r["target"] for r in sel]),
        np.array([r["target"] if r["condition"] == "genuine" else r["source"] for r in sel]),
        score_semantics="uncalibrated_similarity",
        slice=f"x20:{comp}:{forged}",
    )
    b = author_grouped_bootstrap(ps, roc_auc, n_resamples=1000, seed=0)
    return {"auc": b.value, "ci": [b.ci_lower, b.ci_upper], "n_authors": ps.n_authors}


def _summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_cond: dict[str, Any] = {}
    for cond in ("C0", "C1", "C2", "genuine"):
        rs = [r for r in rows if r["condition"] == cond]
        by_cond[cond] = {
            "n_pairs": len(rs),
            "decisions": dict(Counter(r["decision"] for r in rs)),
            "reasons": dict(Counter(r["reason"] or "none" for r in rs)),
            "supports": _rate([r["decision"] == "SUPPORTS" for r in rs]),
            "ai_gate_flagged": _rate([r["reason"] == "possible_ai_assisted_text" for r in rs]),
            "mean_log10_lr": float(
                np.mean([r["log10_lr"] for r in rs if r["log10_lr"] is not None])
            )
            if any(r["log10_lr"] is not None for r in rs)
            else None,
        }
    transfer = {
        comp: {forged: _auc(rows, comp, forged) for forged in ("C0", "C1", "C2")}
        for comp in ("E2", "E3", "E1d", "E1")
    }
    # LUAR-vs-STAR disagreement detector, fitted on C1 forgeries + genuine ONLY (never C2):
    # logistic on (E2, E3); threshold = 5th percentile of genuine scores (in-sample, exploratory).
    from sklearn.linear_model import LogisticRegression  # type: ignore[import-untyped]

    fit = [
        r
        for r in rows
        if r["condition"] in ("C1", "genuine") and r["E2"] is not None and r["E3"] is not None
    ]
    lr = LogisticRegression().fit(
        np.array([[r["E2"], r["E3"]] for r in fit]),
        np.array([r["condition"] == "genuine" for r in fit]),
    )

    def p_gen(cond: str) -> np.ndarray:
        rs = [
            r
            for r in rows
            if r["condition"] == cond and r["E2"] is not None and r["E3"] is not None
        ]
        out: np.ndarray = lr.predict_proba(np.array([[r["E2"], r["E3"]] for r in rs]))[:, 1]
        return out

    cut = float(np.percentile(p_gen("genuine"), 5))
    detector = {
        "fitted_on": "C1 forgeries + genuine (never C2)",
        "threshold": "5th percentile of genuine scores (in-sample: exploratory)",
        "genuine_false_alarm": _rate(list(p_gen("genuine") < cut)),
        "C2_flagged": _rate(list(p_gen("C2") < cut)),
        "C1_flagged_in_sample": _rate(list(p_gen("C1") < cut)),
    }
    return {
        "experiment": "X20",
        "profile": PROFILE.name,
        "n_pairs": len({r["pid"] for r in rows}),
        "by_condition": by_cond,
        "transfer_auc_genuine_vs_forged": transfer,
        "disagreement_detector": detector,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["prepare", "select", "score", "summarise"])
    ap.add_argument("round", nargs="?", type=int)
    a = ap.parse_args()
    if a.stage == "prepare":
        prepare()
    elif a.stage == "select":
        select(a.round)
    elif a.stage == "score":
        score()
    else:  # re-summarise saved rows without rescoring
        rows = json.loads((WORK / "rows.json").read_text())["rows"]
        print(json.dumps(_summarise(rows)["by_condition"], indent=1))


if __name__ == "__main__":
    main()
