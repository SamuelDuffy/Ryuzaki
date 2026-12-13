"""R4: Gram2vec vs the 41-feature registry vs LUAR on the same validation pairs.

Stage `extract` (needs gram2vec + spaCy, see packages/eval/textstyle_eval/r4_gram2vec.py):
    rebuilds the dataset, picks the val pairs of the reference run in the chosen conditions,
    the val messages of a sample of authors (explanation stability) and the TRAIN messages of a
    sample of authors (background), and caches raw per-message features keyed by hashed message
    ids. No text is written.
Stage `analyze` (numpy only): train-only z-stats per window size, cosine scores, metrics with
    author-grouped CIs, explanation stability / reliability, cost.

    uv run --with ... python scripts/r4_gram2vec_eval.py --stage extract --dataset email
    uv run python scripts/r4_gram2vec_eval.py --stage analyze --dataset email irc

The test split is never used: messages are filtered to split in {train, val} and the script
asserts it.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from textstyle_eval.metrics import PairSet, author_grouped_bootstrap, roc_auc
from textstyle_eval.metrics.bootstrap import paired_bootstrap
from textstyle_eval.metrics.ranking import tpr_at_fpr
from textstyle_eval.r4_gram2vec import (
    REG_GROUP,
    REG_NAMES,
    Background,
    FeatureCache,
    cosine,
    fit_background,
    hash_id,
    pool_g2v,
    pool_registry,
    top_shared,
)

CFG = "packages/eval/textstyle_eval/datasets/configs/"
DATASETS: dict[str, dict[str, Any]] = {
    "email": {
        "config": CFG + "enron_email_adapt_q_v2.yaml",
        "run": "w3a_enron_v2_val-c8a1a926-375f9185",
        # (known, questioned); questioned None = symmetric
        "conditions": [(25, 5), (25, None), (10, 5)],
        "headline": [(25, 5), (10, 5)],
        "primary_neg": "negative_same_conversation",
    },
    "irc": {
        "config": CFG + "ubuntu_irc.yaml",
        "run": "x11_ubuntu_val-d2804431-cb31e9ca",
        "conditions": [(25, 10), (10, 5)],
        "headline": [(25, 10), (10, 5)],
        "primary_neg": None,  # no same-topic stratum in IRC
    },
}
ROOT = Path("artifacts/analyses/r4_gram2vec_cache")
B = 1000


def _h(s: str) -> str:
    return hashlib.sha256(f"r4a\x1f{s}".encode()).hexdigest()[:16]


def _cond_key(k: int, q: int | None) -> str:
    return f"{k}x{q if q is not None else k}"


# ---------------------------------------------------------------- extract
def extract(name: str, bg_authors: int, max_msgs: int, stab_authors: int) -> None:
    from textstyle_eval.r4_gram2vec import extract_messages, g2v_columns
    from textstyle_eval.runner.run import _build_dataset

    spec = DATASETS[name]
    t0 = time.perf_counter()
    adapter, built = _build_dataset(Path(spec["config"]), Path("."))
    build_s = time.perf_counter() - t0
    ds = adapter.dataset_id
    msgs = {m.message_id: m for m in built.messages if m.split in ("train", "val")}
    pred = pd.read_parquet(Path("artifacts/runs") / spec["run"] / "predictions.parquet")
    piv = pred.pivot_table(index="pair_id", columns="comparator", values="score", aggfunc="first")
    meta = pred[pred.comparator == "E1"].set_index("pair_id")
    conds = {(k, q) for k, q in spec["conditions"]}
    pairs = []
    need: set[str] = set()
    for r in built.pair_manifest.pairs:
        if r.split != "val" or r.pair_id not in meta.index:
            continue
        if (r.messages_per_side, r.questioned_size) not in conds:
            continue
        assert all(i in msgs and msgs[i].split == "val" for i in r.message_ids_a + r.message_ids_b)
        need.update(r.message_ids_a + r.message_ids_b)
        row = meta.loc[r.pair_id]
        pairs.append(
            {
                "pair_id": r.pair_id,
                "cond": _cond_key(r.messages_per_side, r.questioned_size),
                "label": int(r.label),
                "stratum": r.stratum,
                "author_a": str(row.author_a),  # salted hashes from the run
                "author_b": str(row.author_b),
                "ids_a": [hash_id(ds, i) for i in r.message_ids_a],
                "ids_b": [hash_id(ds, i) for i in r.message_ids_b],
                "E1_registry_neg_distance": float(piv.loc[r.pair_id, "E1"]),
                "E2_luar_cosine": float(piv.loc[r.pair_id, "E2"]),
            }
        )
    by_author: dict[str, dict[str, list[str]]] = {
        "train": defaultdict(list),
        "val": defaultdict(list),
    }
    for m in msgs.values():
        by_author[m.split][m.author_id].append(m.message_id)
    # Stability pool: val authors that appear in positive pairs, deterministic hash order.
    pos_auth = sorted(
        {
            msgs[r.message_ids_a[0]].author_id
            for r in built.pair_manifest.pairs
            if r.split == "val" and r.label == 1 and r.pair_id in meta.index
        },
        key=_h,
    )[:stab_authors]
    val_pools = {}
    for a in pos_auth:
        ids = sorted(by_author["val"][a], key=_h)[:max_msgs]
        val_pools[_h(a)] = [hash_id(ds, i) for i in ids]
        need.update(ids)
    train_auth = sorted(by_author["train"], key=_h)[:bg_authors]
    train_pools = {}
    for a in train_auth:
        ids = sorted(by_author["train"][a], key=_h)[:max_msgs]
        train_pools[_h(a)] = [hash_id(ds, i) for i in ids]
        need.update(ids)
    order = sorted(need)
    assert all(msgs[i].split in ("train", "val") for i in order)
    t1 = time.perf_counter()
    feats = extract_messages([msgs[i].text for i in order])
    ext_s = time.perf_counter() - t1
    names, fams = g2v_columns()
    cache = FeatureCache(
        np.array([hash_id(ds, i) for i in order]),
        feats["g2v"],
        feats["reg_num"],
        feats["reg_den"],
        names,
        fams,
    )
    out = ROOT / name
    out.mkdir(parents=True, exist_ok=True)
    cache.save(out / "features.npz")
    (out / "index.json").write_text(
        json.dumps(
            {
                "dataset": ds,
                "reference_run": spec["run"],
                "config": spec["config"],
                "pairs": pairs,
                "val_pools": val_pools,
                "train_pools": train_pools,
                "timing": {
                    "dataset_build_s": build_s,
                    "n_messages_extracted": len(order),
                    "extract_s": ext_s,
                    "extract_ms_per_message": 1000 * ext_s / max(len(order), 1),
                    "host": "Darwin arm64, OMP_NUM_THREADS=2, single process",
                },
            }
        )
    )
    print(name, len(pairs), "pairs", len(order), "messages", f"{ext_s:.0f}s extract")


# ---------------------------------------------------------------- analyze
class Side:
    def __init__(self, cache: FeatureCache) -> None:
        self.c = cache
        self.ix = cache.index()

    def rows(self, ids: list[str]) -> np.ndarray:
        return np.array([self.ix[i] for i in ids])

    def g2v(self, ids: list[str]) -> np.ndarray:
        return pool_g2v(self.c.g2v[self.rows(ids)], self.c.g2v_fams)

    def reg(self, ids: list[str]) -> np.ndarray:
        r = self.rows(ids)
        return pool_registry(self.c.reg_num[r], self.c.reg_den[r])


def backgrounds(
    side: Side, pools: dict[str, list[str]], ks: set[int], n_win: int, seed: int
) -> dict[int, tuple[Background, Background]]:
    rng = np.random.default_rng(seed)
    out: dict[int, tuple[Background, Background]] = {}
    for k in sorted(ks):
        gv, rv, na = [], [], 0
        for _, ids in sorted(pools.items()):
            if len(ids) < k:
                continue
            na += 1
            for _ in range(n_win):
                w = list(rng.choice(ids, size=k, replace=False))
                gv.append(side.g2v(w))
                rv.append(side.reg(w))
        out[k] = (fit_background(np.array(gv), na), fit_background(np.array(rv), na))
    return out


def _ps(df: pd.DataFrame, col: str, sl: str) -> PairSet:
    return PairSet.from_arrays(
        df[col].to_numpy(),
        df.label.to_numpy(),
        df.author_a.to_numpy(),
        df.author_b.to_numpy(),
        score_semantics="uncalibrated_similarity",
        slice=sl,
        pair_ids=df.pair_id.to_numpy(),
    )


def _rec(r: Any) -> dict[str, Any]:
    return {
        "value": r.value,
        "ci": [r.ci_lower, r.ci_upper],
        "status": r.result_status,
        "n_pairs": r.n_pairs,
        "n_authors": r.n_authors,
        "warnings": list(r.warnings),
    }


SYSTEMS = {
    "g2v_zcos": "Gram2vec, cosine of train-z-scored vectors",
    "reg_zcos": "41-feature registry, cosine of train-z-scored vectors (same recipe)",
    "E1_registry_neg_distance": "41-feature registry StylometricDistance (existing run, negated)",
    "E2_luar_cosine": "LUAR cosine (existing run)",
}


def _tpr5(p: PairSet) -> Any:
    return tpr_at_fpr(p, 0.05)


def metrics(df: pd.DataFrame, primary_neg: str | None, cond: str) -> dict[str, Any]:
    pop = df if primary_neg is None else df[(df.label == 1) | (df.stratum == primary_neg)]
    res: dict[str, Any] = {
        "primary_population": "all negatives (no same-topic stratum; NOT the predeclared primary "
        "population)"
        if primary_neg is None
        else f"positives + {primary_neg} negatives (same-topic proxy)",
        "n_pairs_all": len(df),
        "n_pos": int(df.label.sum()),
        "n_neg_all": int((df.label == 0).sum()),
        "n_neg_primary": int((pop.label == 0).sum()),
        "systems": {},
        "differences": {},
    }
    for s in SYSTEMS:
        res["systems"][s] = {
            "roc_auc_all_neg": _rec(
                author_grouped_bootstrap(_ps(df, s, cond), roc_auc, n_resamples=B, seed=0)
            ),
            "roc_auc_primary": _rec(
                author_grouped_bootstrap(_ps(pop, s, cond), roc_auc, n_resamples=B, seed=0)
            ),
            "tpr_at_fpr_0.05_primary": _rec(
                author_grouped_bootstrap(_ps(pop, s, cond), _tpr5, n_resamples=B, seed=0)
            ),
        }
    for a, b in [
        ("g2v_zcos", "E1_registry_neg_distance"),
        ("g2v_zcos", "reg_zcos"),
        ("g2v_zcos", "E2_luar_cosine"),
        ("reg_zcos", "E1_registry_neg_distance"),
    ]:
        key = f"{a}__minus__{b}"
        res["differences"][key] = {
            "tpr_at_fpr_0.05_primary": _rec(
                paired_bootstrap(_ps(pop, a, cond), _ps(pop, b, cond), _tpr5, n_resamples=B, seed=0)
            ),
            "roc_auc_primary": _rec(
                paired_bootstrap(
                    _ps(pop, a, cond), _ps(pop, b, cond), roc_auc, n_resamples=B, seed=0
                )
            ),
        }
    return res


def _auc_cols(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """ROC-AUC of every column of x (higher = positive) vs labels y, ties averaged."""
    from scipy.stats import rankdata  # type: ignore[import-untyped]

    r = rankdata(x, axis=0)
    n1 = y.sum()
    n0 = len(y) - n1
    auc: np.ndarray = (r[y == 1].sum(axis=0) - n1 * (n1 + 1) / 2) / (n1 * n0)
    return auc


def reliability(za: np.ndarray, zb: np.ndarray, df: pd.DataFrame, nb: int = 200) -> dict[str, Any]:
    agree = -np.abs(za - zb)
    y = df.label.to_numpy().astype(int)
    point = _auc_cols(agree, y)
    authors, inv = np.unique(np.concatenate([df.author_a, df.author_b]), return_inverse=True)
    n = len(df)
    ia, ib = inv[:n], inv[n:]
    same = ia == ib
    rng = np.random.default_rng(0)
    boots = []
    for _ in range(nb):
        m = np.bincount(rng.integers(0, authors.size, authors.size), minlength=authors.size)
        w = np.where(same, m[ia], m[ia] * m[ib])
        idx = np.repeat(np.arange(n), w)
        yy = y[idx]
        if yy.min() == yy.max():
            continue
        boots.append(_auc_cols(agree[idx], yy))
    lo = np.percentile(np.array(boots), 2.5, axis=0)
    return {"auc": point, "ci_lower": lo, "n_boot": len(boots), "n_authors": int(authors.size)}


def _jac(a: list[int], b: list[int]) -> float | None:
    sa, sb = set(a), set(b)
    if not sa and not sb:
        return None
    return len(sa & sb) / len(sa | sb)


def _boot_mean(v: np.ndarray, seed: int = 0) -> list[float]:
    rng = np.random.default_rng(seed)
    bs = [v[rng.integers(0, len(v), len(v))].mean() for _ in range(B)]
    return [float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5))]


def stability(
    side: Side,
    pools: dict[str, list[str]],
    k: int,
    q: int,
    bgs: dict[int, tuple[Background, Background]],
    n_res: int,
    seed: int,
) -> dict[str, Any]:
    """Top-5 shared-deviation sets for R resampled (known k, questioned q) windows per author.
    within = mean pairwise Jaccard across one author's resamples; across = Jaccard between
    resamples of different authors (what an unrelated pair shares)."""
    rng = np.random.default_rng(seed)
    tops: dict[str, dict[str, list[list[int]]]] = {"g2v": {}, "reg": {}}
    for a, ids in sorted(pools.items()):
        if len(ids) < k + q:
            continue
        for sysn in tops:
            tops[sysn][a] = []
        for _ in range(n_res):
            perm = list(rng.permutation(ids))
            wa, wb = perm[:k], perm[k : k + q]
            for sysn, fn, bi in (("g2v", side.g2v, 0), ("reg", side.reg, 1)):
                za, zb = bgs[k][bi].z(fn(wa)), bgs[q][bi].z(fn(wb))
                tops[sysn][a].append(top_shared(za, zb, 5))
    out: dict[str, Any] = {"n_authors": len(tops["g2v"]), "resamples_per_author": n_res}
    per: dict[str, np.ndarray] = {}
    for sysn, d in tops.items():
        auths = sorted(d)
        within = []
        for a in auths:
            js = [j for x, y in itertools.combinations(d[a], 2) if (j := _jac(x, y)) is not None]
            within.append(np.mean(js) if js else 0.0)
        across = []
        for a in auths:
            js = []
            for b in auths:
                if b == a:
                    continue
                for x, y in zip(d[a], d[b], strict=True):
                    j = _jac(x, y)
                    if j is not None:
                        js.append(j)
            across.append(np.mean(js) if js else 0.0)
        w, c = np.array(within), np.array(across)
        per[sysn] = w - c
        usable = int((bgs[k][0 if sysn == "g2v" else 1].usable).sum())
        out[sysn] = {
            "within_author_jaccard": float(w.mean()),
            "within_author_jaccard_ci": _boot_mean(w),
            "across_author_jaccard": float(c.mean()),
            "specificity_within_minus_across": float((w - c).mean()),
            "specificity_ci": _boot_mean(w - c),
            "n_usable_features": usable,
            "mean_top_set_size": float(np.mean([len(t) for v in d.values() for t in v])),
        }
    diff = per["g2v"] - per["reg"]
    out["g2v_minus_reg_specificity"] = {"value": float(diff.mean()), "ci": _boot_mean(diff)}
    return out


def analyze(name: str, n_win: int, n_res: int) -> dict[str, Any]:
    spec = DATASETS[name]
    d = ROOT / name
    idx = json.loads((d / "index.json").read_text())
    cache = FeatureCache.load(d / "features.npz")
    side = Side(cache)
    pairs = pd.DataFrame(idx["pairs"])
    ks: set[int] = set()
    for c in pairs.cond.unique():
        a, b = c.split("x")
        ks.update({int(a), int(b)})
    t = time.perf_counter()
    bgs = backgrounds(side, idx["train_pools"], ks, n_win, seed=0)
    bg_s = time.perf_counter() - t
    t = time.perf_counter()
    lg_a: list[np.ndarray] = []
    lg_b: list[np.ndarray] = []
    lr_a: list[np.ndarray] = []
    lr_b: list[np.ndarray] = []
    for ids_a, ids_b in zip(pairs.ids_a, pairs.ids_b, strict=True):
        ka, kb = len(ids_a), len(ids_b)
        lg_a.append(bgs[ka][0].z(side.g2v(ids_a)))
        lg_b.append(bgs[kb][0].z(side.g2v(ids_b)))
        lr_a.append(bgs[ka][1].z(side.reg(ids_a)))
        lr_b.append(bgs[kb][1].z(side.reg(ids_b)))
    zg_a, zg_b, zr_a, zr_b = map(np.array, (lg_a, lg_b, lr_a, lr_b))
    pairs["g2v_zcos"] = [cosine(a, b) for a, b in zip(zg_a, zg_b, strict=True)]
    pairs["reg_zcos"] = [cosine(a, b) for a, b in zip(zr_a, zr_b, strict=True)]
    score_ms = 1000 * (time.perf_counter() - t) / len(pairs)
    gnames, rnames = cache.g2v_names, list(REG_NAMES)
    out: dict[str, Any] = {
        "reference_run": idx["reference_run"],
        "config": idx["config"],
        "background": {
            str(k): {
                "n_train_authors": v[0].n_authors,
                "n_windows": v[0].n_windows,
                "g2v_usable_features": int(v[0].usable.sum()),
                "reg_usable_features": int(v[1].usable.sum()),
            }
            for k, v in bgs.items()
        },
        "g2v_n_features": len(gnames),
        "conditions": {},
        "timing": {
            **idx["timing"],
            "background_fit_s": bg_s,
            "pool_z_cosine_ms_per_pair_both_systems": score_ms,
        },
    }
    for cond in [_cond_key(k, q) for k, q in spec["conditions"]]:
        m = (pairs.cond == cond).to_numpy()
        df = pairs[m].reset_index(drop=True)
        res = metrics(df, spec["primary_neg"], cond)
        res["n_distinct_authors"] = len(set(df.author_a) | set(df.author_b))
        # explanations on this condition's pairs
        expl: dict[str, Any] = {}
        for sysn, za, zb, names in (
            ("g2v", zg_a[m], zg_b[m], gnames),
            ("reg", zr_a[m], zr_b[m], rnames),
        ):
            rel = reliability(za, zb, df)
            auc = rel["auc"]
            usable = ~np.isnan(auc)
            freq: dict[int, int] = defaultdict(int)
            for i in np.where(df.label.to_numpy() == 1)[0]:
                for f in top_shared(za[i], zb[i], 5):
                    freq[f] += 1
            tot = sum(freq.values())
            top_rel = (
                sum(auc[f] * c for f, c in freq.items() if not np.isnan(auc[f])) / tot
                if tot
                else None
            )
            order = np.argsort(-np.nan_to_num(auc, nan=-1))
            expl[sysn] = {
                "n_features_scored": int(usable.sum()),
                "share_auc_gt_0.5": float((auc[usable] > 0.5).mean()),
                "share_ci_lower_gt_0.5": float((rel["ci_lower"][usable] > 0.5).mean()),
                "n_ci_lower_gt_0.5": int((rel["ci_lower"][usable] > 0.5).sum()),
                "reliability_bootstrap": f"author-grouped vertex, B={rel['n_boot']}",
                "mean_reliability_of_shown_top5_same_author": top_rel,
                "top10_reliable_features": [
                    {
                        "feature": names[i],
                        "auc": float(auc[i]),
                        "ci_lower": float(rel["ci_lower"][i]),
                    }
                    for i in order[:10]
                ],
                "most_shown_top5_same_author": [
                    {
                        "feature": names[f],
                        "count": c,
                        "auc": None if np.isnan(auc[f]) else float(auc[f]),
                    }
                    for f, c in sorted(freq.items(), key=lambda x: -x[1])[:10]
                ],
            }
        k, q = (int(x) for x in cond.split("x"))
        expl["stability"] = stability(side, idx["val_pools"], k, q, bgs, n_res, seed=1)
        res["explanations"] = expl
        out["conditions"][cond] = res
        s = res["systems"]
        print(
            name,
            cond,
            {kk: round(v["tpr_at_fpr_0.05_primary"]["value"] or -1, 3) for kk, v in s.items()},
            {kk: round(v["roc_auc_all_neg"]["value"] or -1, 3) for kk, v in s.items()},
        )
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", choices=["extract", "analyze"], required=True)
    ap.add_argument("--dataset", nargs="+", default=["email", "irc"])
    ap.add_argument("--bg-authors", type=int, default=150)
    ap.add_argument("--max-msgs", type=int, default=200)
    ap.add_argument("--stab-authors", type=int, default=40)
    ap.add_argument("--bg-windows", type=int, default=6)
    ap.add_argument("--resamples", type=int, default=8)
    a = ap.parse_args()
    if a.stage == "extract":
        for n in a.dataset:
            extract(n, a.bg_authors, a.max_msgs, a.stab_authors)
        return
    rep: dict[str, Any] = {
        "task": "R4 Gram2vec evaluation (validation split only)",
        "systems": SYSTEMS,
        "score_semantics": "all scores are uncalibrated similarity; TPR@FPR uses oracle "
        "thresholds on the evaluated pairs (ranking only, not deployable thresholds)",
        "params": vars(a),
        "registry_groups": REG_GROUP,
        "datasets": {n: analyze(n, a.bg_windows, a.resamples) for n in a.dataset},
    }
    blob = json.dumps(rep, sort_keys=True, default=float)
    h = hashlib.sha256(blob.encode()).hexdigest()[:8]
    dest = Path("artifacts/analyses") / f"r4_gram2vec-{h}"
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "report.json").write_text(json.dumps(rep, indent=1, sort_keys=True, default=float))
    print(dest)


if __name__ == "__main__":
    main()
