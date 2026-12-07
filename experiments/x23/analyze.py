"""X23: hierarchical distribution verification; development authors only for fitting."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import pickle
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from textstyle_eval.artifacts.io import sha256_file, write_checksums, write_json
from textstyle_eval.metrics import PairSet, paired_bootstrap, roc_auc, tpr_at_fpr

ROOT = Path("data/derived/x23")
PROTOCOL = Path(__file__).with_name("protocol.json")


def key(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def half(genre: str, author: str) -> int:
    return int(hashlib.sha256(f"X23-v1/{genre}/{author}".encode()).hexdigest(), 16) % 2


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    return float(a @ b / max(float(np.linalg.norm(a) * np.linalg.norm(b)), 1e-12))


def distribution_features(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Symmetric, permutation-invariant first/second-order and coverage comparisons.

    Messages are L2-normalized encoder outputs. Gram identities avoid D x D
    covariance matrices. Off-diagonal within-set terms remove self-similarity bias.
    No fitted transform, author IDs, or labels enter these features.
    """
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    ma, mb = a.mean(0), b.mean(0)
    ab, aa, bb = a @ b.T, a @ a.T, b @ b.T
    off_a = aa[~np.eye(len(a), dtype=bool)]
    off_b = bb[~np.eye(len(b), dtype=bool)]
    ua, ub = float(off_a.mean()), float(off_b.mean())
    # Unbiased polynomial-kernel MMD measures distribution, not just centroid.
    mmd2 = float(np.square(off_a).mean() + np.square(off_b).mean() - 2 * np.square(ab).mean())
    va, vb = a.var(0), b.var(0)
    noise = va / len(a) + vb / len(b)
    uncertainty_distance = float(np.mean((ma - mb) ** 2 / (noise + 1e-3)))
    coverage = np.r_[ab.max(0), ab.max(1)]
    return np.array(
        [
            cosine(ma, mb),
            ab.mean(),
            ua + ub,
            abs(ua - ub),
            -float(np.square(ma - mb).sum()),
            -mmd2,
            -uncertainty_distance,
            -float(np.square(np.sqrt(va) - np.sqrt(vb)).sum()),
            *np.quantile(ab, [0.1, 0.5, 0.9]),
            *np.quantile(coverage, [0.1, 0.5, 0.9]),
            np.log(min(len(a), len(b))),
            np.log(max(len(a), len(b))),
        ],
        dtype=float,
    )


def make_features(
    genres: list[str],
    modern: bool,
    hierarchy: bool = False,
    multilingual: bool = False,
    plda: bool = False,
) -> tuple[pd.DataFrame, np.ndarray]:
    rows, features = [], []
    for genre in genres:
        required = ["style-b7df5f0b-128"]
        if modern:
            required.append("modern-171ec8a0-512")
        if multilingual:
            required.append("multi-b0147bbf-128")
        for cache in required:
            if not (ROOT / f"{genre}-{cache}.json").is_file():
                raise ValueError(f"Embedding cache incomplete: {genre}-{cache}")
        with gzip.open(ROOT / f"{genre}.json.gz", "rt") as f:
            data = json.load(f)
        with np.load(ROOT / f"{genre}-style-b7df5f0b-128.npz") as z:
            style = {k: z[k] for k in z.files}
        mod = {}
        sets = {}
        plda_scores = json.loads((ROOT / f"{genre}-plda-v1.json").read_text()) if plda else {}
        multi = {}
        if multilingual:
            with np.load(ROOT / f"{genre}-multi-b0147bbf-128.npz") as z:
                multi = {k: z[k] for k in z.files}
        if hierarchy:
            with np.load(ROOT / f"{genre}-setencoder-v1.npz") as z:
                sets = {k: z[k] for k in z.files}
        if modern:
            with np.load(ROOT / f"{genre}-modern-171ec8a0-512.npz") as z:
                mod = {k: z[k] for k in z.files}
        messages = data["messages"]
        for p in data["pairs"]:
            ha, hb = (half(genre, p[f"author_{s}"]) for s in ("a", "b"))
            if ha != hb:
                continue
            texts = [[messages[i] for i in p[f"ids_{s}"]] for s in ("a", "b")]
            a, b = [np.stack([style[key(t)] for t in ts]) for ts in texts]
            f = distribution_features(a, b)
            base = float(p["raw_score"])
            ms = cosine(*[mod[key("\n\n\n".join(ts))] for ts in texts]) if modern else None
            hs = (
                cosine(*[sets[key("\x1f".join(p[f"ids_{s}"]))] for s in ("a", "b")])
                if hierarchy
                else None
            )
            xs = [*f, base, base * f[0]]
            if modern:
                xs.extend([ms, ms * base])
            mf = None
            if multilingual:
                mf = distribution_features(*[np.stack([multi[key(t)] for t in ts]) for ts in texts])
                xs.extend(mf)
            if plda:
                xs.append(plda_scores[p["pair_id"]])
            features.append(xs)
            rows.append(
                {
                    "genre": genre,
                    "pair_id": p["pair_id"],
                    "author_a": genre + "/" + p["author_a"],
                    "author_b": genre + "/" + p["author_b"],
                    "label": p["label"],
                    "half": "development" if ha == 0 else "confirmation",
                    "known": len(a),
                    "questioned": len(b),
                    "stratum": p["stratum"],
                    "luar": base,
                    "style_mean": f[0],
                    **({"modern": ms} if modern else {}),
                    **({"multilingual_mean": float(mf[0])} if mf is not None else {}),
                    **({"plda": plda_scores[p["pair_id"]]} if plda else {}),
                    **(
                        {"set_encoder": hs, "set_luar_half": 0.5 * (hs + base)} if hierarchy else {}
                    ),
                }
            )
    return pd.DataFrame(rows), np.array(features)


def as_pairs(df: pd.DataFrame, col: str) -> PairSet:
    return PairSet.from_arrays(
        df[col],
        df.label,
        df.author_a,
        df.author_b,
        pair_ids=df.pair_id,
        score_semantics="uncalibrated_similarity",
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--genres", nargs="+", default=["sms", "irc", "email"])
    ap.add_argument("--modern", action="store_true")
    ap.add_argument("--hierarchy", action="store_true")
    ap.add_argument("--multilingual", action="store_true")
    ap.add_argument("--plda", action="store_true")
    ap.add_argument("--name", default="x23_distribution")
    ap.add_argument("--bootstrap", type=int, default=1000)
    args = ap.parse_args()
    protocol = json.loads(PROTOCOL.read_text())
    df, x = make_features(args.genres, args.modern, args.hierarchy, args.multilingual, args.plda)
    dev = (df.half == "development").to_numpy()
    ev = ~dev
    dev_authors = set(df.loc[dev, "author_a"]) | set(df.loc[dev, "author_b"])
    ev_authors = set(df.loc[ev, "author_a"]) | set(df.loc[ev, "author_b"])
    assert not dev_authors & ev_authors
    models = {
        "hdv_logistic": make_pipeline(StandardScaler(), LogisticRegression(**protocol["logistic"])),
        "hdv_boosted": HistGradientBoostingClassifier(**protocol["boosting"], random_state=2305),
    }
    for name, model in models.items():
        model.fit(x[dev], df.loc[dev, "label"])
        df[name] = model.predict_proba(x)[:, 1]  # ranking score only, not a calibrated probability
    cols = ["luar", "style_mean", *(["modern"] if args.modern else []), *models]
    if args.hierarchy:
        cols.extend(["set_encoder", "set_luar_half"])
    if args.multilingual:
        cols.append("multilingual_mean")
    if args.plda:
        cols.append("plda")
    report = {
        "protocol": protocol,
        "genres": args.genres,
        "modern_included": args.modern,
        "hierarchy_included": args.hierarchy,
        "multilingual_included": args.multilingual,
        "plda_included": args.plda,
        "n_development_authors": len(dev_authors),
        "n_confirmation_authors": len(ev_authors),
        "n_development_pairs": int(dev.sum()),
        "n_confirmation_pairs": int(ev.sum()),
        "results": [],
        "code": {p.name: sha256_file(p) for p in Path(__file__).parent.glob("*.py")},
        "input_hashes": {g: sha256_file(ROOT / f"{g}.json.gz") for g in args.genres},
        "bootstrap_resamples": args.bootstrap,
        "baseline_reproduction": json.loads((ROOT / "baseline_check.json").read_text()),
        "checkpoint_hashes": {
            p.name: sha256_file(p)
            for p in (ROOT / "setencoder-v1.pt", ROOT / "plda-v1.pkl")
            if p.exists()
        },
    }
    for genre in args.genres:
        sub = df[ev & (df.genre == genre)]
        hard = protocol["negative_strata"][genre]
        sub = sub[(sub.label == 1) | (sub.stratum == hard)]
        for (k, q), cell in sub.groupby(["known", "questioned"]):
            primary = [int(k), int(q)] == protocol["primary_cells"][genre]
            row = {
                "genre": genre,
                "known": int(k),
                "questioned": int(q),
                "primary": primary,
                "negative_stratum": hard,
                "n_pairs": len(cell),
                "arms": {},
            }
            baseline = as_pairs(cell, "luar")
            for col in cols:
                p = as_pairs(cell, col)
                rec = tpr_at_fpr(p, 0.05)
                stats = {
                    "tpr_at_fpr_0_05": rec.model_dump(mode="json"),
                    "roc_auc": roc_auc(p).model_dump(mode="json"),
                }
                if primary and col != "luar":
                    stats["paired_difference_vs_luar"] = paired_bootstrap(
                        p,
                        baseline,
                        lambda z: tpr_at_fpr(z, 0.05),
                        n_resamples=args.bootstrap,
                        seed=2305,
                    ).model_dump(mode="json")
                row["arms"][col] = stats
            report["results"].append(row)
            if primary:
                print(
                    genre,
                    k,
                    q,
                    {c: s["tpr_at_fpr_0_05"]["value"] for c, s in row["arms"].items()},
                    flush=True,
                )
    digest = hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()[:8]
    dest = Path("artifacts/runs") / f"{args.name}-{digest}"
    if dest.exists():
        raise FileExistsError(dest)
    dest.mkdir(parents=True)
    df.to_parquet(dest / "predictions.parquet", index=False)
    write_json(dest / "report.json", report)
    write_json(dest / "protocol.json", protocol)
    write_checksums(dest)
    # Local research models only; never wired to deployment.
    with (ROOT / f"{args.name}-{digest}.pkl").open("wb") as f:
        pickle.dump(models, f)
    print(dest, flush=True)


if __name__ == "__main__":
    main()
