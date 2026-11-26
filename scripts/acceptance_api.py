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
    "irc": (CFG + "ubuntu_irc.yaml", "w3a_ubuntu_luar_q5_slicemax_auth-2c2ccc16"),
    "sms": (CFG + "nus_sms.yaml", "w3a_nus_luar_q5_slicemax_auth-c4c80bad"),
    "email": (CFG + "enron_email_adapt_q_v2.yaml", "w3a_enron_v2_luar_q5_slicemax_auth-c9166aee"),
    "forum": (CFG + "convokit_subreddit_q.yaml", "w3a_reddit_luar_q5_slicemax_auth-621179ac"),
}


def _txt(corpus: Any, name: str) -> bytes:
    lines = [
        # Line breaks are kept: the txt_chat parser reads header-less lines as continuation
        # lines of the previous message. (Flattening them changed LUAR's input for email.)
        f"[2010-01-01 {10 + i // 60:02d}:{i % 60:02d}:00] {name}: " + m.text
        for i, m in enumerate(corpus.messages)
    ]
    return "\n".join(lines).encode()


def _max_or_none(x: pd.Series) -> float | None:
    return float(x.max()) if len(x) else None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--register", choices=sorted(REGISTERS), required=True)
    ap.add_argument("--n", type=int, default=60)
    ap.add_argument(
        "--auto-register",
        action="store_true",
        help="do not declare the genre (pre-2026-11-25 behaviour: automatic detection)",
    )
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
            data={
                "speaker_a": "Known",
                "speaker_b": "Questioned",
                "model_profile": "luar",
                **({} if a.auto_register else {"writing_register": a.register}),
            },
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
                "n_known_sent": len(p.corpus_a.messages),
                "n_questioned_sent": len(p.corpus_b.messages),
                "n_known_used": rep["quality_a"]["eligible_messages"],
                "n_questioned_used": rep["quality_b"]["eligible_messages"],
                "case_validation": None
                if rep.get("case_validation") is None
                else "{condition_known_messages}x{condition_questioned_messages}".format(
                    **rep["case_validation"]
                ),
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
        "genre_declared": not a.auto_register,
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
        "abs_llr_diff_quantiles": {
            str(q): float(both.abs_llr_diff.quantile(q)) for q in (0.5, 0.9, 1.0)
        }
        if len(both)
        else None,
        # message-count changes between the materialized pair and what the API parsed
        "n_pairs_count_changed": int(
            (
                (ok.n_known_sent != ok.n_known_used)
                | (ok.n_questioned_sent != ok.n_questioned_used)
            ).sum()
        ),
        "abs_llr_diff_count_changed": _max_or_none(
            both[
                (both.n_known_sent != both.n_known_used)
                | (both.n_questioned_sent != both.n_questioned_used)
            ].abs_llr_diff
        ),
        "abs_llr_diff_count_same": _max_or_none(
            both[
                (both.n_known_sent == both.n_known_used)
                & (both.n_questioned_sent == both.n_questioned_used)
            ].abs_llr_diff
        ),
        # schema 1.2: every scored report should name its validated condition
        "abs_llr_diff_max_by_condition": {
            str(k): float(v) for k, v in both.groupby("case_validation").abs_llr_diff.max().items()
        }
        if len(both)
        else {},
        "scored_with_case_validation": int(both.case_validation.notna().sum())
        if "case_validation" in both
        else 0,
        "case_validation_conditions": dict(Counter(ok.case_validation.dropna()))
        if "case_validation" in ok
        else {},
    }
    h = hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()[:8]
    out = a.out / f"acceptance_api-{a.register}-{h}"
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "report.json", report)
    print(out)
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
