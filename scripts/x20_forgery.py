"""X20 / X20b: style forgery against LUAR (red team, internal only).

Plans: experiments/notes/X20.md (in-sample detector) and X20b.md (fresh authors, detector
fitted on `fit` authors and applied once to held-out `apply` authors).

Stages (generation runs in the mlx env, everything else in the project env):
    uv run python scripts/x20_forgery.py --plan x20b prepare --dry-run   # state + manifest only
    uv run python scripts/x20_forgery.py --plan x20b prepare             # + jobs_r1.jsonl
    ~/.local/mlx-venv/bin/python -I scripts/x20_generate.py data/derived/x20b 1
    uv run python scripts/x20_forgery.py --plan x20b select 1            # writes jobs_r2
    ... generate 2, select 2, generate 3, select 3 ...
    uv run python scripts/x20_forgery.py --plan x20b score
`--plan x20` (the default) reproduces X20's author draw exactly. `--data-root DIR` reads raw
data, the val run, the profile and earlier experiments' state from DIR (another checkout);
everything is written under the current directory.

- Authors: forum validation authors in the EVALUATION half of the deployed forum calibration
  (w3a_reddit_val), so the frozen profile never saw them. Never test authors (checked against
  the split manifest, whose hash must match the val run's). X20b also excludes every author X20
  used (targets and sources).
- Target T: examiner's known set (25), attacker's reference set (25, disjoint), genuine
  questioned set (10, disjoint from both). Source S: 10 messages to disguise as T.
  X20b genuine-only authors: known set (25) + genuine questioned set (10), no forgery.
- C0 = S original; C1 = greedy few-shot imitation; C2 = LUAR-guided best-of-8 x 3 rounds
  (selection target = the ATTACKER's reference set, never the examiner's known set).
- Scored with the frozen deployed pipeline (scoring_wiring.LuarPipeline, declared genre forum)
  and raw E3 (STAR), E1d (style diff-LR), E1 (stylometry) for transfer.
Text stays in data/derived/<plan> (gitignored); outputs are counts and metrics with hashed IDs.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import asdict, dataclass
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
CACHE = Path("data/cache/embeddings")
N_CAND, ROUNDS, N_EXAMPLES = 8, 3, 8
K_KNOWN, K_REF, K_GEN, K_Q = 25, 25, 10, 10
GENS_PER_PAIR = K_GEN * (1 + N_CAND * ROUNDS)  # C1 greedy + C2 best-of-8 x 3 rounds = 250
FLAG_MIN, FA_MAX = 0.80, 0.05  # predeclared defence criterion (X20, X20b)


@dataclass(frozen=True)
class Plan:
    """One predeclared forgery experiment: author draw, sizes and detector split."""

    name: str
    seed: int
    n_pairs: int
    # halves of the deployed forum calibration (w3a_reddit_val) authors may come from
    halves: tuple[str, ...] = ("eval",)
    exclude_states: tuple[str, ...] = ()  # earlier experiments' state.json (authors excluded)
    n_genuine_only: int = 0  # extra authors scored on genuine pairs only (false alarms)
    # scored rows of an earlier, author-disjoint experiment: their authors FIT the detector and
    # every author of this plan is held out (`apply`). None = in sample (X20).
    fit_rows: str | None = None
    fa_quantile: float = 5.0  # threshold = this percentile of FIT genuine detector scores

    @property
    def work(self) -> Path:
        return Path("data/derived") / self.name

    @property
    def in_sample(self) -> bool:
        return self.fit_rows is None


PLANS = {
    "x20": Plan("x20", seed=20, n_pairs=40),
    # X20b (experiments/notes/X20b.md): every value fixed there before any result.
    "x20b": Plan(
        "x20b",
        seed=2021,
        n_pairs=59,
        halves=("eval", "fit"),
        exclude_states=("data/derived/x20/state.json",),
        n_genuine_only=2,
        fit_rows="artifacts/analyses/x20_forgery-9e13c44b/rows.json",
        fa_quantile=5.0,
    ),
}
PLAN = PLANS["x20"]
WORK = PLAN.work
ROOT = Path(".")  # read root: raw data, val run, profile, earlier states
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


def _use(plan: Plan, root: Path) -> None:
    global PLAN, WORK, ROOT
    PLAN, WORK, ROOT = plan, plan.work, root


def _tidy() -> Any:
    spec = importlib.util.spec_from_file_location("x10b", Path("scripts/x10b_aiwriting.py"))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.tidy_rewrite


def _calibration_half(val: list[Message]) -> dict[str, str]:
    """Val author -> half of the deployed forum calibration (fusion_run): "eval" (held out
    from the calibration fit) or "fit" (the calibrator saw this author's val pairs)."""
    run = ROOT / VAL_RUN
    manifest = json.loads((run / "manifest.json").read_text())
    pair_salt, half_salt = (
        manifest["pair_manifest_hash"],
        sha256_file(run / "predictions.parquet"),
    )
    out = {}
    for a in sorted({m.author_id for m in val}):
        h = hash_author(a, pair_salt)
        odd = int(hashlib.sha256(f"{half_salt}\x1f{h}".encode()).hexdigest(), 16) % 2 == 1
        out[a] = "eval" if odd else "fit"
    return out


def _corpus(msgs: list[Message], cid: str, slot: str) -> Corpus:
    return Corpus(corpus_id=cid, author_slot=slot, messages=tuple(msgs), source_dataset="x20")


def _as_msgs(texts: list[str], like: list[Message], tag: str) -> list[Message]:
    return [
        m.model_copy(update={"text": t, "message_id": f"{m.message_id}:{tag}"})
        for m, t in zip(like, texts, strict=True)
    ]


def _built() -> Any:
    _, built = _build_dataset(ROOT / CONFIG, ROOT)
    return built


def _load() -> tuple[dict[str, Message], dict[str, Any]]:
    by_id = {m.message_id: m for m in _built().messages if m.split == "val"}
    state = json.loads((WORK / "state.json").read_text())
    return by_id, state


def _forgeries(state: dict[str, Any]) -> list[dict[str, Any]]:
    return [p for p in state["pairs"] if p.get("kind", "forgery") == "forgery"]


# --- author selection (pure: tested on synthetic messages) -------------------------------


def _main_topic(msgs: list[Message]) -> str | None:
    return Counter(m.topic for m in msgs).most_common(1)[0][0]


def draw_pairs(
    by: dict[str, list[Message]], n_pairs: int, rng: np.random.Generator, exclude: set[str]
) -> list[dict[str, Any]]:
    """(target, source) pairs; with an empty `exclude` this is X20's draw, call for call."""
    need_t = K_KNOWN + K_REF + K_Q
    targets_pool = sorted(a for a, ms in by.items() if len(ms) >= need_t and a not in exclude)
    if len(targets_pool) < n_pairs:
        raise ValueError(f"{len(targets_pool)} eligible targets, plan needs {n_pairs}")
    targets = sorted(rng.choice(targets_pool, size=n_pairs, replace=False).tolist())
    used = set(targets) | exclude
    pairs = []
    for i, t in enumerate(targets):
        ms = sorted(by[t], key=lambda m: m.message_id)
        perm = rng.permutation(len(ms))
        pick = [ms[j] for j in perm[:need_t]]
        topic = _main_topic(by[t])
        cands = sorted(a for a, xs in by.items() if a not in used and len(xs) >= K_GEN)
        if not cands:
            raise ValueError(f"no source author left for pair {i}")
        same = [a for a in cands if _main_topic(by[a]) == topic]
        pool = same or cands
        s = pool[int(rng.integers(len(pool)))]
        used.add(s)
        sm = sorted(by[s], key=lambda m: m.message_id)
        src = [sm[j] for j in rng.permutation(len(sm))[:K_GEN]]
        pairs.append(
            {
                "pid": i,
                "kind": "forgery",
                "target": t,
                "source": s,
                "same_topic": bool(same),
                "known": [m.message_id for m in pick[:K_KNOWN]],
                "reference": [m.message_id for m in pick[K_KNOWN : K_KNOWN + K_REF]],
                "genuine": [m.message_id for m in pick[K_KNOWN + K_REF :]],
                "source_msgs": [m.message_id for m in src],
            }
        )
    return pairs


def draw_genuine_only(
    by: dict[str, list[Message]],
    n: int,
    rng: np.random.Generator,
    exclude: set[str],
    start_pid: int,
) -> list[dict[str, Any]]:
    """Authors scored on their own genuine pair only (known 25 + questioned 10, no forgery)."""
    if n == 0:
        return []
    need = K_KNOWN + K_Q
    pool = sorted(a for a, ms in by.items() if len(ms) >= need and a not in exclude)
    if len(pool) < n:
        raise ValueError(f"{len(pool)} eligible genuine-only authors, plan needs {n}")
    out = []
    for i, a in enumerate(sorted(rng.choice(pool, size=n, replace=False).tolist())):
        ms = sorted(by[a], key=lambda m: m.message_id)
        pick = [ms[j] for j in rng.permutation(len(ms))[:need]]
        out.append(
            {
                "pid": start_pid + i,
                "kind": "genuine_only",
                "target": a,
                "source": None,
                "same_topic": None,
                "known": [m.message_id for m in pick[:K_KNOWN]],
                "reference": [],
                "genuine": [m.message_id for m in pick[K_KNOWN:]],
                "source_msgs": [],
            }
        )
    return out


def check_disjoint(
    entries: list[dict[str, Any]], *, allowed: set[str], test: set[str], prior: set[str]
) -> dict[str, int]:
    """Every author used must be an allowed (eval-half val) author, never test, never in an
    earlier experiment, and used once. Raises on any violation; returns the (zero) counts."""
    used = [e["target"] for e in entries] + [e["source"] for e in entries if e["source"]]
    checks = {
        "outside_allowed_pool": sum(a not in allowed for a in used),
        "test_overlap": sum(a in test for a in used),
        "prior_experiment_overlap": sum(a in prior for a in used),
        "author_used_twice": len(used) - len(set(used)),
    }
    bad = {k: v for k, v in checks.items() if v}
    if bad:
        raise ValueError(f"author selection violates the plan: {bad}")
    return checks


def _prior_authors(states: Iterable[str]) -> set[str]:
    out: set[str] = set()
    for s in states:
        for p in json.loads((ROOT / s).read_text())["pairs"]:
            out.add(p["target"])
            if p.get("source"):
                out.add(p["source"])
    return out


def build_manifest(
    entries: list[dict[str, Any]], plan: Plan, extra: dict[str, Any]
) -> dict[str, Any]:
    """Committable-safe manifest: hashed author IDs, roles and counts, no text, no raw IDs."""
    salt = hashlib.sha256(plan.name.encode()).hexdigest()
    counts = Counter(f"{e['kind']}:{e['role']}:{e['half']}-half" for e in entries)
    n_forg = sum(e["kind"] == "forgery" for e in entries)
    return {
        "experiment": plan.name,
        "plan": asdict(plan),
        **extra,
        "counts": dict(sorted(counts.items())),
        "distinct_authors": len(
            {e["target"] for e in entries} | {e["source"] for e in entries if e["source"]}
        ),
        "generations_planned": n_forg * GENS_PER_PAIR,
        "entries": [
            {
                "pid": e["pid"],
                "kind": e["kind"],
                "role": e["role"],
                "half": e["half"],
                "target": hash_author(e["target"], salt),
                "source": hash_author(e["source"], salt) if e["source"] else None,
                "same_topic": e["same_topic"],
            }
            for e in entries
        ],
    }


# --- stages -------------------------------------------------------------------------------


def prepare(dry_run: bool) -> None:
    built = _built()
    run_manifest = json.loads((ROOT / VAL_RUN / "manifest.json").read_text())
    sm = built.split_manifest
    if sm.manifest_hash != run_manifest["split_manifest_hash"]:
        raise ValueError("split manifest differs from the val run's: wrong data or config")
    val = [m for m in built.messages if m.split == "val" and m.text.strip()]
    half = _calibration_half(val)
    allowed = {a for a, h in half.items() if h in PLAN.halves}
    prior = _prior_authors(PLAN.exclude_states)
    by: dict[str, list[Message]] = defaultdict(list)
    for m in val:
        if m.author_id in allowed:
            by[m.author_id].append(m)
    rng = np.random.default_rng(PLAN.seed)
    pairs = draw_pairs(by, PLAN.n_pairs, rng, prior)
    used = prior | {p["target"] for p in pairs} | {p["source"] for p in pairs}
    gen_only = draw_genuine_only(by, PLAN.n_genuine_only, rng, used, start_pid=len(pairs))
    entries = pairs + gen_only
    for e in entries:  # every author of a plan with external fit rows is held out
        e["role"] = "in_sample" if PLAN.in_sample else "apply"
        e["half"] = half[e["target"]]
    checks = check_disjoint(entries, allowed=allowed, test=set(sm.authors["test"]), prior=prior)
    WORK.mkdir(parents=True, exist_ok=True)
    state_path = WORK / "state.json"
    state_path.write_text(json.dumps({"plan": PLAN.name, "pairs": entries}, indent=1))
    free = set(by) - prior
    manifest = build_manifest(
        entries,
        PLAN,
        {
            "dataset_config": str(CONFIG),
            "split_manifest_hash": sm.manifest_hash,
            "pair_manifest_hash": built.pair_manifest.manifest_hash,
            "val_run": VAL_RUN.name,
            "pool": {
                "val_authors": len(half),
                "allowed_authors": len(by),
                "allowed_by_half": dict(Counter(half[a] for a in by)),
                "excluded_prior_authors": len(prior & set(by)),
                "eligible_targets": sum(len(by[a]) >= K_KNOWN + K_REF + K_Q for a in free),
                "eligible_genuine_only": sum(len(by[a]) >= K_KNOWN + K_Q for a in free),
            },
            "checks": checks,
            "state_sha256": sha256_file(state_path),
        },
    )
    write_json(WORK / "manifest.json", manifest)
    print(json.dumps({k: v for k, v in manifest.items() if k != "entries"}, indent=1))
    if dry_run:
        print(f"dry run: state + manifest only -> {WORK}")
        return
    by_id = {m.message_id: m for m in val}
    fs = _forgeries({"pairs": entries})
    _write_jobs(1, fs, by_id, {p["pid"]: [by_id[i].text for i in p["source_msgs"]] for p in fs})
    print(f"wrote jobs_r1.jsonl: {len(fs) * GENS_PER_PAIR // ROUNDS} generations in round 1")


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
    pairs = _forgeries(state)
    for p in pairs:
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
        _write_jobs(rnd + 1, pairs, by_id, {int(k): v["texts"] for k, v in best.items()})
        print(f"wrote jobs_r{rnd + 1}.jsonl")


def score() -> None:
    from textstyle_api.scoring_wiring import LuarPipeline
    from textstyle_api.settings import Settings

    global QUALITY
    QUALITY = Settings().quality  # the API's own quality gate (deployed path)

    by_id, state = _load()
    tidy = _tidy()
    c1 = {k: v[0] for k, v in _cands(1, tidy).items() if k.endswith("g")}
    final = json.loads((WORK / f"best_r{ROUNDS}.json").read_text())
    pipe = LuarPipeline.from_bundle(ROOT / PROFILE)
    salt = hashlib.sha256(PLAN.name.encode()).hexdigest()
    sides: dict[tuple[int, str], list[Message]] = {}
    conds: dict[int, tuple[str, ...]] = {}
    for p in state["pairs"]:
        pid = p["pid"]
        sides[(pid, "genuine")] = [by_id[i] for i in p["genuine"]]
        if p.get("kind", "forgery") != "forgery":
            conds[pid] = ("genuine",)
            continue
        conds[pid] = ("C0", "C1", "C2", "genuine")
        like = [by_id[i] for i in p["source_msgs"]]
        sides[(pid, "C0")] = like
        sides[(pid, "C1")] = _as_msgs(
            [c1.get(f"p{pid}s{j}g", m.text) for j, m in enumerate(like)], like, "c1"
        )
        sides[(pid, "C2")] = _as_msgs(final[str(pid)]["texts"], like, "c2")
    rows = []
    for p in state["pairs"]:
        pid = p["pid"]
        known = [by_id[i] for i in p["known"]]
        ca = _corpus(known, f"x20/{pid}/known", "A")
        qa = assess_quality(known, n_windows=1, config=QUALITY)
        for cond in conds[pid]:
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
                    "kind": p.get("kind", "forgery"),
                    "role": p.get("role", "in_sample"),
                    "half": p.get("half", "eval"),
                    "target": hash_author(p["target"], salt),
                    "source": hash_author(p["source"], salt) if p.get("source") else None,
                    "condition": cond,
                    "decision": rep.decision,
                    "reason": rep.abstention_reason,
                    "log10_lr": rep.log10_likelihood_ratio,
                    "pipeline_E2": comp,
                }
            )
    # transfer comparators (E1d/E1 fitted on forum TRAIN messages only)
    train = [m for m in _built().messages if m.split == "train"]
    pair_by_pid = {p["pid"]: p for p in state["pairs"]}
    for c in TRANSFER:
        sc = build_comparator(ComparatorConfig(**c), train, "convokit_subreddit", CACHE).scorer
        for r in rows:
            p = pair_by_pid[r["pid"]]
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
    dest = Path("artifacts/analyses") / f"{PLAN.name}_forgery-{h}"
    dest.mkdir(parents=True, exist_ok=True)
    write_json(dest / "results.json", results)
    write_json(dest / "rows.json", {"rows": rows})
    print(dest)
    print(json.dumps(results["by_condition"], indent=1))
    print(json.dumps(results["disagreement_detector"], indent=1))


# --- summary (pure: tested on synthetic rows) ----------------------------------------------


def _rate(flags: list[bool], seed: int = 0) -> dict[str, Any]:
    """Rate with a bootstrap CI over rows; every caller passes one row per author."""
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


def disagreement_detector(
    rows: list[dict[str, Any]], *, fit_on: str, fa_quantile: float, in_sample: bool
) -> dict[str, Any]:
    """LUAR-vs-STAR disagreement: logistic P(genuine | E2, E3), fitted on `fit_on` forgeries +
    genuine pairs of the FIT authors only; flag when P(genuine) < the `fa_quantile` percentile
    of the fit authors' genuine scores. Out of sample (X20b) it is applied once to the `apply`
    authors; in sample (X20) fit and evaluation rows are the same. Rows with a missing E2 or E3
    count against the detector: a forgery is not flagged, a genuine pair is a false alarm."""
    from sklearn.linear_model import LogisticRegression  # type: ignore[import-untyped]

    def has(r: dict[str, Any]) -> bool:
        return r["E2"] is not None and r["E3"] is not None

    fit_role = "in_sample" if in_sample else "fit"
    fit = [
        r
        for r in rows
        if r.get("role", "in_sample") == fit_role and r["condition"] in (fit_on, "genuine")
    ]
    fit = [r for r in fit if has(r)]
    lr = LogisticRegression().fit(
        np.array([[r["E2"], r["E3"]] for r in fit]),
        np.array([r["condition"] == "genuine" for r in fit]),
    )

    def p_gen(rs: list[dict[str, Any]]) -> np.ndarray:
        out: np.ndarray = lr.predict_proba(np.array([[r["E2"], r["E3"]] for r in rs]))[:, 1]
        return out

    cut = float(np.percentile(p_gen([r for r in fit if r["condition"] == "genuine"]), fa_quantile))
    ev_role = fit_role if in_sample else "apply"
    ev = [r for r in rows if r.get("role", "in_sample") == ev_role]

    def flags(cond: str) -> list[bool]:
        rs = [r for r in ev if r["condition"] == cond]
        missing = cond == "genuine"  # missing scores count against the detector
        return [bool(p_gen([r])[0] < cut) if has(r) else missing for r in rs]

    fa, c2 = _rate(flags("genuine")), _rate(flags("C2"))
    out: dict[str, Any] = {
        "fitted_on": f"{fit_on} forgeries + genuine, {fit_role} authors"
        + (" (never C2)" if fit_on != "C2" else ""),
        "threshold": f"{fa_quantile:g}th percentile of {fit_role} genuine scores"
        + (" (in-sample: exploratory)" if in_sample else " (applied once to held-out authors)"),
        "n_fit_rows": len(fit),
        "n_fit_authors": len({r["target"] for r in fit}),
        "evaluated_on": ev_role,
        "n_evaluated_authors": len({r["target"] for r in ev}),
        "genuine_false_alarm": fa,
        "C2_flagged": c2,
        "C1_flagged": _rate(flags("C1")),
        "C0_flagged": _rate(flags("C0")),
    }
    if in_sample:
        out["criterion"] = {"status": "not assessable in sample"}
    else:
        met = (
            None
            if fa["rate"] is None or c2["rate"] is None
            else bool(c2["rate"] >= FLAG_MIN and fa["rate"] <= FA_MAX)
        )
        out["criterion"] = {"flag_min": FLAG_MIN, "false_alarm_max": FA_MAX, "met": met}
    return out


def load_fit_rows(plan: Plan) -> list[dict[str, Any]]:
    """The earlier experiment's scored rows, marked as the detector's FIT authors."""
    if plan.fit_rows is None:
        return []
    rows = json.loads(Path(plan.fit_rows).read_text())["rows"]
    return [{**r, "role": "fit"} for r in rows]


def _summarise(
    rows: list[dict[str, Any]],
    plan: Plan | None = None,
    fit_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Summary of THIS plan's rows; `fit_rows` (another experiment's authors) only fit the
    detector and never enter any other number."""
    plan = plan or PLAN
    fit_rows = load_fit_rows(plan) if fit_rows is None else fit_rows
    by_cond: dict[str, Any] = {}
    for cond in ("C0", "C1", "C2", "genuine"):
        rs = [r for r in rows if r["condition"] == cond]
        lrs = [r["log10_lr"] for r in rs if r["log10_lr"] is not None]
        by_cond[cond] = {
            "n_pairs": len(rs),
            "decisions": dict(Counter(r["decision"] for r in rs)),
            "reasons": dict(Counter(r["reason"] or "none" for r in rs)),
            "supports": _rate([r["decision"] == "SUPPORTS" for r in rs]),
            "ai_gate_flagged": _rate([r["reason"] == "possible_ai_assisted_text" for r in rs]),
            "mean_log10_lr": float(np.mean(lrs)) if lrs else None,
            # the calibrator saw "fit"-half authors' val pairs: their decisions are in sample
            "supports_by_calibration_half": {
                h: _rate([r["decision"] == "SUPPORTS" for r in rs if r.get("half", "eval") == h])
                for h in ("eval", "fit")
            },
        }
    transfer = {
        comp: {forged: _auc(rows, comp, forged) for forged in ("C0", "C1", "C2")}
        for comp in ("E2", "E3", "E1d", "E1")
    }
    detector = disagreement_detector(
        rows + fit_rows, fit_on="C1", fa_quantile=plan.fa_quantile, in_sample=plan.in_sample
    )
    out = {
        "experiment": plan.name.upper(),
        "profile": PROFILE.name,
        "n_pairs": len({r["pid"] for r in rows if r.get("kind", "forgery") == "forgery"}),
        "n_genuine_only": len({r["pid"] for r in rows if r.get("kind") == "genuine_only"}),
        "by_condition": by_cond,
        "transfer_auc_genuine_vs_forged": transfer,
        "disagreement_detector": detector,
    }
    if not plan.in_sample:  # X20b exploratory: same rule fitted on the FIT authors' C2 forgeries
        out["exploratory_detector_fit_on_C2"] = disagreement_detector(
            rows + fit_rows, fit_on="C2", fa_quantile=plan.fa_quantile, in_sample=False
        )
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", choices=sorted(PLANS), default="x20")
    ap.add_argument("--data-root", type=Path, default=Path("."))
    ap.add_argument("stage", choices=["prepare", "select", "score", "summarise"])
    ap.add_argument("round", nargs="?", type=int)
    ap.add_argument("--dry-run", action="store_true", help="prepare: state + manifest only")
    a = ap.parse_args()
    _use(PLANS[a.plan], a.data_root)
    if a.stage == "prepare":
        prepare(a.dry_run)
    elif a.stage == "select":
        select(a.round)
    elif a.stage == "score":
        score()
    else:  # re-summarise saved rows without rescoring
        rows = json.loads((WORK / "rows.json").read_text())["rows"]
        res = _summarise(rows)
        print(json.dumps({k: res[k] for k in ("by_condition", "disagreement_detector")}, indent=1))


if __name__ == "__main__":
    main()
