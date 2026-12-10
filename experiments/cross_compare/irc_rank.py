"""Cross-compare check on real chat: does the true writer come out on top, and how long?

Population: Ubuntu IRC (CC-BY-4.0, approved card) VALIDATION nicks in the EVALUATION half of the
split that calibrated the deployed IRC size band (w5_ubuntu_big_val; calibration half = 0, so
these nicks never fitted the calibrator or thresholds). Test nicks are never read.

Each nick's messages are split in time: the earliest KNOWN_N go to a "known" chat file, the
latest QUESTIONED_N to a "questioned" chat file (accounts renamed K01.., Q01..). Both files go
into a fresh case through the real API (in-process, LUAR profile from TEXTSTYLE_PROFILE_BUNDLE),
then:
  1. one questioned account against every known account (cold cache: times the first read),
  2. every questioned account against every known account (all against all).
Metrics per questioned nick: rank of its own known account (top-1, top-5, mean reciprocal rank)
by the API's order (calibrated LR, then similarity), and decision tallies for true vs false
pairs. Uncertainty: bootstrap over questioned nicks (one row per nick, so author-grouped).

    TEXTSTYLE_PROFILE_BUNDLE=data/models/profile-luar-1668bbdc.pkl \
        uv run python experiments/cross_compare/irc_rank.py [--n 40]

Writes artifacts/runs/cross_compare_irc-<hash8>/results.json: counts and rates only, no text,
no nicks. The chat files are written to a temporary directory and deleted.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import subprocess
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml
from fastapi.testclient import TestClient
from textstyle_api.app import create_app
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings, utc_now
from textstyle_eval.artifacts.io import sha256_file
from textstyle_eval.datasets.build import make_adapter
from textstyle_eval.runner.run import hash_author

CONFIG = Path("packages/eval/textstyle_eval/datasets/configs/ubuntu_irc_big.yaml")
VAL_RUN = Path("artifacts/runs/w5_ubuntu_big_val-ce3e9099-f54d1e29")
KNOWN_N, QUESTIONED_N = 150, 50
SEED, N_BOOT = 13, 2000


def _half(hashed: str, salt: str) -> int:
    # textstyle_eval.fusion_run._author_half: 0 = calibration half, 1 = evaluation half.
    return int(hashlib.sha256(f"{salt}\x1f{hashed}".encode()).hexdigest(), 16) % 2


def _chat(accounts: list[tuple[str, list[str]]]) -> bytes:
    lines, k = [], 0
    for name, texts in accounts:
        for t in texts:
            t = " ".join(t.split())
            if t:
                lines.append(
                    f"[2026-01-01 {k // 3600:02d}:{k // 60 % 60:02d}:{k % 60:02d}] {name}: {t}"
                )
                k += 1
    return ("\n".join(lines) + "\n").encode()


def _boot(values: np.ndarray, rng: np.random.Generator) -> list[float]:
    idx = rng.integers(0, len(values), size=(N_BOOT, len(values)))
    m = values[idx].mean(axis=1)
    return [float(np.quantile(m, 0.025)), float(np.quantile(m, 0.975))]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=40)
    args = ap.parse_args()

    cfg = yaml.safe_load(CONFIG.read_text())
    adapter = make_adapter(cfg, Path("."))
    adapter.build_corpora(cfg, int(cfg["seed"]))
    val = list(adapter.iter_messages("val"))

    manifest = json.loads((VAL_RUN / "manifest.json").read_text())
    pair_salt = manifest["pair_manifest_hash"]
    half_salt = sha256_file(VAL_RUN / "predictions.parquet")
    run_authors = set(
        pd.read_parquet(VAL_RUN / "predictions.parquet", columns=["author_a", "author_b"])
        .stack()
        .unique()
    )
    by_author: dict[str, list[Any]] = defaultdict(list)
    for m in val:
        by_author[m.author_id].append(m)
    hashed = {a: hash_author(a, pair_salt) for a in by_author}
    seen = sum(1 for h in hashed.values() if h in run_authors)
    eval_half = sorted(
        a
        for a in by_author
        if hashed[a] in run_authors
        and _half(hashed[a], half_salt) == 1
        and len(by_author[a]) >= KNOWN_N + QUESTIONED_N
    )
    picked = random.Random(SEED).sample(eval_half, min(args.n, len(eval_half)))

    known, questioned = [], []
    for i, a in enumerate(picked):
        ms = sorted(
            by_author[a], key=lambda m: (m.timestamp_utc is None, m.timestamp_utc, m.message_id)
        )
        known.append((f"K{i + 1:02d}", [m.text for m in ms[:KNOWN_N]]))
        questioned.append((f"Q{i + 1:02d}", [m.text for m in ms[-QUESTIONED_N:]]))
    truth = {f"Q{i + 1:02d}": f"K{i + 1:02d}" for i in range(len(picked))}
    random.Random(SEED + 1).shuffle(known)  # file order carries no hint

    with tempfile.TemporaryDirectory() as tmp:
        app = create_app(settings=Settings(cases_dir=Path(tmp) / "cases"), audit=AuditLog(utc_now))
        c = TestClient(app)
        cid = c.post("/v1/cases", json={"name": "x"}).json()["case_id"]
        for fid, accts in (("E1", questioned), ("E2", known)):
            r = c.post(
                f"/v1/cases/{cid}/files",
                files={"file": (f"{fid}.txt", _chat(accts), "text/plain")},
                data={"file_id": fid},
            )
            r.raise_for_status()
        body = {
            "questioned_file_id": "E1",
            "candidates_file_id": "E2",
            "model_profile": "luar",
            "writing_register": "irc",
        }
        plan = c.post(f"/v1/cases/{cid}/cross-compare", json={**body, "plan_only": True}).json()
        t0 = time.perf_counter()
        one = c.post(f"/v1/cases/{cid}/cross-compare", json={**body, "account": "Q01"})
        one.raise_for_status()
        one_wall = time.perf_counter() - t0
        t0 = time.perf_counter()
        allr = c.post(f"/v1/cases/{cid}/cross-compare", json=body)
        allr.raise_for_status()
        all_wall = time.perf_counter() - t0
        t0 = time.perf_counter()
        again = c.post(f"/v1/cases/{cid}/cross-compare", json={**body, "account": "Q02"}).json()
        warm_wall = time.perf_counter() - t0
    one_j, all_j = one.json(), allr.json()

    ranks, top_dec = [], Counter()
    true_dec, false_dec = Counter(), Counter()
    by_q: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in all_j["pairs"]:
        by_q[p["questioned"]].append(p)
        (true_dec if truth[p["questioned"]] == p["candidate"] else false_dec)[p["decision"]] += 1
    sim_ranks = []
    for q, ps in by_q.items():
        order = [p["candidate"] for p in ps]  # API order: LR, then similarity
        ranks.append(order.index(truth[q]) + 1 if truth[q] in order else len(order) + 1)
        top_dec[ps[0]["decision"]] += 1
        by_sim = sorted(ps, key=lambda p: -(p["similarity"] or -2))
        sim_ranks.append([p["candidate"] for p in by_sim].index(truth[q]) + 1)
    r = np.array(ranks)
    rng = np.random.default_rng(SEED)
    top1, top5, rr = (r == 1).astype(float), (r <= 5).astype(float), 1.0 / r
    n_q = len(r)

    out = {
        "artifact_schema_version": "1",
        "kind": "cross_compare_rank_check",
        "population": "ubuntu_irc (big) val nicks, evaluation half of the w5 IRC band split",
        "val_run": VAL_RUN.name,
        "n_val_nicks_matched_to_run": seen,
        "n_eval_half_eligible": len(eval_half),
        "n_nicks": n_q,
        "n_candidates_per_query": len(known),
        "known_messages": KNOWN_N,
        "questioned_messages": QUESTIONED_N,
        "split_in_time": "earliest known, latest questioned",
        "model_version": all_j["model_version"],
        "declared_register": "irc",
        "plan": {k: plan[k] for k in ("n_pairs", "n_messages_to_read")},
        "unusable_accounts": sum(1 for a in all_j["accounts"] if not a["usable"]),
        "rank": {
            "order": "API order: calibrated log10 LR, then uncalibrated similarity",
            "top1": {
                "value": float(top1.mean()),
                "ci95": _boot(top1, rng),
                "chance": 1 / len(known),
            },
            "top5": {
                "value": float(top5.mean()),
                "ci95": _boot(top5, rng),
                "chance": 5 / len(known),
            },
            "mrr": {"value": float(rr.mean()), "ci95": _boot(rr, rng)},
            "median_rank": float(np.median(r)),
            "top1_by_similarity_only": float((np.array(sim_ranks) == 1).mean()),
        },
        "decisions": {
            "true_pairs": dict(true_dec),
            "false_pairs": dict(false_dec),
            "false_supports_per_query_mean": false_dec["SUPPORTS"] / n_q,
            "top_ranked": dict(top_dec),
        },
        "timing": {
            "procedure": "wall-clock of the API call in-process on this host (CPU LUAR)",
            "one_vs_all_cold_seconds": one_wall,
            "one_vs_all_cold_cache": one_j["encoder_cache"],
            "all_vs_all_seconds": all_wall,
            "all_vs_all_pairs": all_j["n_pairs"],
            "all_vs_all_cache": all_j["encoder_cache"],
            "one_vs_all_warm_seconds": warm_wall,
            "one_vs_all_warm_cache": again["encoder_cache"],
            "host": subprocess.run(
                ["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True
            ).stdout.strip(),
        },
    }
    h = hashlib.sha256(json.dumps(out, sort_keys=True).encode()).hexdigest()[:8]
    run = Path("artifacts/runs") / f"cross_compare_irc-{h}"
    run.mkdir(parents=True, exist_ok=True)
    (run / "results.json").write_text(json.dumps(out, indent=1) + "\n")
    print(run)
    print(json.dumps({k: out[k] for k in ("n_nicks", "rank", "decisions", "timing")}, indent=1))


if __name__ == "__main__":
    main()
