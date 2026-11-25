"""Deployment acceptance test (W3-F): real evaluation-half pairs through the full HTTP API.

    TEXTSTYLE_PROFILE_BUNDLE=data/models/profile-luar-<h>.pkl \
        uv run python scripts/acceptance_api.py --register irc --n 60

For a sample of gated-in (>= 5 questioned messages) evaluation-half pairs of the register's
validated LUAR-only run, each side is written as a chat transcript, uploaded to the API
(FastAPI test client, in memory), and the API report is compared with the validated run:
  - answered (SUPPORTS/INCONSISTENT) vs abstained, by abstention reason;
  - agreement of the API decision with the validated decision (when the API answers);
  - |API log10 LR - validated log10 LR| when both exist.
Counts only (no text) -> artifacts/analyses/acceptance_api-<register>-<hash8>/report.json.
Evaluation-half authors were never used to fit fusion, calibration or thresholds.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from collections import Counter
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi.testclient import TestClient
from textstyle_api.app import create_app
from textstyle_eval.artifacts.io import write_json
from textstyle_eval.pairs import materialize_pair
from textstyle_eval.runner.run import _build_dataset

CFG = "packages/eval/textstyle_eval/datasets/configs/"
REGISTERS = {
    "irc": (CFG + "ubuntu_irc.yaml", "w3a_ubuntu_luar_q5_slicemax-8793f678"),
    "sms": (CFG + "nus_sms.yaml", "w3a_nus_luar_q5_slicemax-e912aa73"),
    "email": (CFG + "enron_email_adapt_q_v2.yaml", "w3a_enron_v2_luar_q5_slicemax-df6db8b9"),
    "forum": (CFG + "convokit_subreddit_q.yaml", "w3a_reddit_luar_q5_slicemax-c0228f57"),
}


def _txt(corpus: Any, name: str) -> bytes:
    lines = [
        f"[2010-01-01 {10 + i // 60:02d}:{i % 60:02d}:00] {name}: " + m.text.replace("\n", " ")
        for i, m in enumerate(corpus.messages)
    ]
    return "\n".join(lines).encode()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--register", choices=sorted(REGISTERS), required=True)
    ap.add_argument("--n", type=int, default=60)
    ap.add_argument("--out", type=Path, default=Path("artifacts/analyses"))
    a = ap.parse_args()
    bundle = os.environ.get("TEXTSTYLE_PROFILE_BUNDLE")
    if not bundle:
        raise SystemExit("set TEXTSTYLE_PROFILE_BUNDLE")
    cfg, run = REGISTERS[a.register]
    adapter, built = _build_dataset(Path(cfg), Path("."))
    by = {m.message_id: m for m in built.messages}
    recs = {r.pair_id: r for r in built.pair_manifest.pairs}
    run_dir = Path("artifacts/runs") / run
    pred = pd.read_parquet(run_dir / "predictions.parquet")
    thr = json.loads((run_dir / "fusion.json").read_text())["thresholds"]
    gated = pred[pred.questioned_size.fillna(pred.messages_per_side) >= 5]
    sample = pd.concat(
        [gated[gated.label == lab].sample(a.n // 2, random_state=0) for lab in (1, 0)]
    )
    client = TestClient(create_app())
    client.get("/v1/health")
    rows: list[dict[str, Any]] = []
    for _, r in sample.iterrows():
        p = materialize_pair(recs[r.pair_id], by, adapter.dataset_id)
        res = client.post(
            "/v1/comparisons",
            files={
                "file_a": ("a.txt", _txt(p.corpus_a, "Known"), "text/plain"),
                "file_b": ("b.txt", _txt(p.corpus_b, "Questioned"), "text/plain"),
            },
            data={"speaker_a": "Known", "speaker_b": "Questioned", "model_profile": "luar"},
        )
        if res.status_code != 201:
            rows.append({"label": int(r.label), "status": res.status_code})
            continue
        rep = client.get(f"/v1/comparisons/{res.json()['job_id']}/report").json()["report"]
        v = float(r.score)
        validated = (
            "SUPPORTS"
            if v >= thr["support_log10_lr"]
            else "INCONSISTENT"
            if v <= thr["inconsistent_log10_lr"]
            else "INCONCLUSIVE"
        )
        llr = rep["log10_likelihood_ratio"]
        rows.append(
            {
                "label": int(r.label),
                "status": 201,
                "api": rep["decision"],
                "reason": rep["abstention_reason"],
                "validated": validated,
                "abs_llr_diff": None if llr is None else abs(llr - v),
            }
        )
    df = pd.DataFrame(rows)
    ok = df[df.status == 201]
    answered = ok[ok.api != "INCONCLUSIVE"]
    both = ok[ok.abs_llr_diff.notna()]
    report = {
        "register": a.register,
        "validated_run": run,
        "bundle": Path(bundle).name,
        "n_pairs": len(df),
        "n_same_author": int((df.label == 1).sum()),
        "http_errors": int((df.status != 201).sum()),
        "api_decisions": dict(Counter(ok.api)),
        "abstention_reasons": dict(Counter(ok.reason.dropna())),
        "answered_agrees_with_validated": int((answered.api == answered.validated).sum()),
        "n_answered": len(answered),
        "api_false_supports": int(((ok.api == "SUPPORTS") & (ok.label == 0)).sum()),
        "api_false_inconsistent": int(((ok.api == "INCONSISTENT") & (ok.label == 1)).sum()),
        "max_abs_llr_diff_when_scored": float(both.abs_llr_diff.max()) if len(both) else None,
        "n_scored": len(both),
    }
    h = hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()[:8]
    out = a.out / f"acceptance_api-{a.register}-{h}"
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "report.json", report)
    print(out)
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
