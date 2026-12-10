"""Score additional untouched-by-X23 authors with the frozen first-stage verifier."""

import gzip
import hashlib
import json
import pickle
from pathlib import Path

import numpy as np
import pandas as pd
from analyze import as_pairs, distribution_features, key
from plda import score
from textstyle_eval.artifacts.io import sha256_file, write_checksums, write_json
from textstyle_eval.metrics import paired_bootstrap, roc_auc, tpr_at_fpr

ROOT = Path("data/derived/x23")
ABLATION = "x23_architecture_ablation-ea69d847"


def main():
    spec = json.loads(Path("experiments/x23/additional-confirmation.json").read_text())
    path = ROOT / f"{ABLATION}.pkl"
    assert sha256_file(path) == spec["model_sha256"]
    with path.open("rb") as f:
        model = pickle.load(f)["hdv_logistic"]
    ablation = json.loads((Path("artifacts/runs") / ABLATION / "report.json").read_text())
    plda_path = ROOT / "plda-v1.pkl"
    plda_sha256 = sha256_file(plda_path)
    assert plda_sha256 == ablation["checkpoint_hashes"]["plda-v1.pkl"]
    with plda_path.open("rb") as f:
        plda = pickle.load(f)
    baseline_checks = json.loads((ROOT / "baseline_confirmation_check.json").read_text())
    inputs = {}
    rows = []
    for genre in ["forum", "irc"]:
        assert (ROOT / f"{genre}_fresh-style-b7df5f0b-128.json").exists()
        input_path = ROOT / f"{genre}_fresh.json.gz"
        with gzip.open(input_path, "rt") as f:
            d = json.load(f)
        baseline = baseline_checks[f"{genre}_fresh"]
        assert baseline["pairs_checked"] == len(d["pairs"])
        assert baseline["cache_misses"] == 0 and baseline["max_abs_error"] < 1e-5
        inputs[genre] = {
            "sha256": sha256_file(input_path),
            "baseline_run": d["baseline"],
            "pair_manifest_hash": d["pair_manifest_hash"],
            "baseline_reproduction": baseline,
        }
        with np.load(ROOT / f"{genre}_fresh-style-b7df5f0b-128.npz") as z:
            c = {k: z[k] for k in z.files}
        with gzip.open(ROOT / f"{genre}.json.gz", "rt") as f:
            old = json.load(f)
        old_authors = {p[f"author_{s}"] for p in old["pairs"] for s in ("a", "b")}
        new_authors = {p[f"author_{s}"] for p in d["pairs"] for s in ("a", "b")}
        assert not old_authors & new_authors
        features = []
        for p in d["pairs"]:
            a, b = [np.stack([c[key(d["messages"][i])] for i in p[f"ids_{s}"]]) for s in ("a", "b")]
            f = distribution_features(a, b)
            base = float(p["raw_score"])
            features.append([*f, base, base * f[0], score(a, b, plda, genre)])
            rows.append(
                {
                    "genre": genre,
                    "pair_id": p["pair_id"],
                    "author_a": genre + "/" + p["author_a"],
                    "author_b": genre + "/" + p["author_b"],
                    "label": p["label"],
                    "luar": base,
                }
            )
        scores = model.predict_proba(np.array(features))[:, 1]
        for row, s in zip(rows[-len(scores) :], scores, strict=True):
            row["hdv_logistic"] = float(s)
    df = pd.DataFrame(rows)
    report = {
        "spec": spec,
        "ablation_run": ABLATION,
        "results": {},
        "inputs": inputs,
        "plda_sha256": plda_sha256,
        "code_sha256": sha256_file(Path(__file__)),
    }
    for genre, cell in df.groupby("genre"):
        a, b = as_pairs(cell, "hdv_logistic"), as_pairs(cell, "luar")
        report["results"][genre] = {
            "n_authors": a.n_authors,
            "n_pairs": len(cell),
            "luar_tpr": tpr_at_fpr(b, 0.05).model_dump(mode="json"),
            "hdv_tpr": tpr_at_fpr(a, 0.05).model_dump(mode="json"),
            "luar_auc": roc_auc(b).value,
            "hdv_auc": roc_auc(a).value,
            "paired_difference": paired_bootstrap(
                a, b, lambda z: tpr_at_fpr(z, 0.05), n_resamples=2000, seed=2305
            ).model_dump(mode="json"),
        }
        print(genre, report["results"][genre], flush=True)
    digest = hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()[:8]
    dest = Path("artifacts/runs") / f"x23_additional_confirmation-{digest}"
    dest.mkdir(exist_ok=False)
    df.to_parquet(dest / "predictions.parquet", index=False)
    write_json(dest / "report.json", report)
    write_checksums(dest)
    print(dest, flush=True)


if __name__ == "__main__":
    main()
