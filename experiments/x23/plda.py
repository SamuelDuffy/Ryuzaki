"""Hierarchical random-effects style verifier; author and message noise are separate.

Gaussian author latent + independent message noise, fitted on development authors.
Counts determine uncertainty. Covariance shrinkage and rank fixed before results.
This is a model LLR, not empirically calibrated forensic evidence.
"""

from __future__ import annotations

import hashlib
import json
import pickle
from pathlib import Path

import numpy as np

if __package__:
    from .hierarchy import load
else:
    from hierarchy import load
from scipy.linalg import eigh

ROOT = Path("data/derived/x23")


def fit(authors):
    means = {}
    d = next(iter(next(iter(authors.values())).values())).shape[1]
    residuals, between = np.zeros((d, d)), np.zeros((d, d))
    corrections, n_authors = 0.0, 0
    for genre, aa in authors.items():
        means[genre] = np.mean([x.mean(0) for x in aa.values()], axis=0)
        for x in aa.values():
            mean = x.mean(0)
            centered = x - mean
            residuals += centered.T @ centered / (len(x) - 1)
            m = mean - means[genre]
            between += np.outer(m, m)
            corrections += 1 / len(x)
            n_authors += 1
    w = residuals / n_authors
    b = between / n_authors - w * corrections / n_authors
    d = w.shape[0]
    w = 0.8 * w + 0.2 * np.trace(w) / d * np.eye(d)
    b = 0.8 * b + 0.2 * max(np.trace(b) / d, 1e-8) * np.eye(d)
    vals, vecs = eigh(b, w, subset_by_index=[d - 64, d - 1])
    return means, vecs, np.maximum(vals, 1e-5)


def score(a, b, params, genre):
    means, projection, lam = params
    x = (a.mean(0) - means[genre]) @ projection
    y = (b.mean(0) - means[genre]) @ projection
    va, vb = lam + 1 / len(a), lam + 1 / len(b)
    determinant = va * vb - lam**2
    independent = x * x / va + y * y / vb
    same = (vb * x * x + va * y * y - 2 * lam * x * y) / determinant
    return float(0.5 * np.sum(np.log(va * vb / determinant) + independent - same))


def main():
    genres = ["sms", "irc", "email"]
    if (ROOT / "forum.json.gz").exists() and (ROOT / "forum-style-b7df5f0b-128.json").exists():
        genres.append("forum")
    authors, data, caches = load(genres)
    params = fit(authors)
    with (ROOT / "plda-v1.pkl").open("wb") as f:
        pickle.dump(params, f)
    for genre, d in data.items():
        scores = {}
        for p in d["pairs"]:
            arrays = [
                np.stack(
                    [
                        caches[genre][hashlib.sha256(d["messages"][i].encode()).hexdigest()]
                        for i in p[f"ids_{s}"]
                    ]
                )
                for s in ("a", "b")
            ]
            scores[p["pair_id"]] = score(*arrays, params, genre)
        (ROOT / f"{genre}-plda-v1.json").write_text(json.dumps(scores) + "\n")
    (ROOT / "plda-v1-provenance.json").write_text(
        json.dumps(
            {
                "genres": genres,
                "authors": {g: len(a) for g, a in authors.items()},
                "code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                "training": "development authors only",
            },
            indent=2,
        )
        + "\n"
    )
    print("PLDA fitted and scored", genres, flush=True)


if __name__ == "__main__":
    main()
