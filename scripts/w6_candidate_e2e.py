"""End-to-end check of a candidate profile through the HTTP API (W6; lesson of 2026-11-29: a
profile is not usable until the API scores a case through it). SYNTHETIC text only.

    uv run python scripts/w6_candidate_e2e.py --deployed data/models/profile-luar-<d>.pkl \
        --candidate data/models/profile-luar-<c>.pkl

Builds one synthetic technical-email case (generated from templates below, no real text) and
posts it to POST /v1/comparisons (FastAPI test client, in memory) under both profiles:
  - declared "email_technical": must be scored through the candidate's variant route (its
    calibration population and the "possible pretraining overlap" label on the report); the
    deployed profile has no such route and must answer INCONCLUSIVE;
  - default routes (declared "email", and undeclared/automatic): the candidate's report must
    equal the deployed one, except model_versions.scorer, which names the profile file.
Also checks the candidate's route against the validated run: on its evaluation-half pairs'
raw LUAR scores it must give the validated log10 LRs.
Writes artifacts/analyses/w6_candidate_e2e-<hash8>/report.json (decisions, reasons, LRs,
booleans; no text). Exits non-zero if a check fails. Not a performance measurement.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pickle
import random
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi.testclient import TestClient
from textstyle_api.app import create_app
from textstyle_eval.artifacts.io import sha256_file, write_json

PROFILE_ENV = "TEXTSTYLE_PROFILE_BUNDLE"
RUNS = Path("artifacts/runs")

_OPEN = ["Hi all,", "Hey folks,", "Thanks for the review.", "Quick update:", "Following up:"]
_BODY = [
    "I rebased the patch for TICKET-{n} onto the {b} branch and the build passes locally.",
    "The flaky test in the {m} module still fails about one run in {k} on the CI agents.",
    "I'd rather not bump the {m} dependency before the {b} release is cut, it touches "
    "the serializer.",
    "Could someone with commit rights take another look at the {m} config change?",
    "Benchmarks on my laptop show roughly {k} percent less allocation with the new buffer pool.",
    "I think we should deprecate the old {m} option first and remove it in the next major version.",
    "+1 to cutting a release candidate once TICKET-{n} is merged.",
]
_CLOSE = ["Cheers", "Thanks", "Regards", "Best", "--"]
_MODULES = ["storage", "scheduler", "client", "metrics", "codec", "network", "planner"]
_BRANCHES = ["main", "2.x", "release-3.1", "feature-rpc", "trunk"]


def synthetic_messages(seed: int, n: int) -> list[str]:
    """Templated technical-mailing-list messages; deterministic for a seed."""
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        body = " ".join(
            rng.choice(_BODY).format(
                n=rng.randint(100, 9999),
                b=rng.choice(_BRANCHES),
                m=rng.choice(_MODULES),
                k=rng.randint(3, 40),
            )
            for _ in range(rng.randint(2, 4))
        )
        out.append(f"{rng.choice(_OPEN)} {body} {rng.choice(_CLOSE)}")
    return out


def _txt(messages: list[str], name: str) -> bytes:
    return "\n".join(
        f"[2010-01-01 {10 + i // 60:02d}:{i % 60:02d}:00] {name}: {m}"
        for i, m in enumerate(messages)
    ).encode()


def _post(client: TestClient, known: bytes, questioned: bytes, register: str | None) -> Any:
    res = client.post(
        "/v1/comparisons",
        files={
            "file_a": ("a.txt", known, "text/plain"),
            "file_b": ("b.txt", questioned, "text/plain"),
        },
        data={
            "speaker_a": "Known",
            "speaker_b": "Questioned",
            "model_profile": "luar",
            **({} if register is None else {"writing_register": register}),
        },
    )
    if res.status_code != 201:
        return {"http_status": res.status_code}
    rep = client.get(f"/v1/comparisons/{res.json()['job_id']}/report").json()["report"]
    return {"http_status": 201, "report": rep}


def _summary(r: dict[str, Any]) -> dict[str, Any]:
    if r["http_status"] != 201:
        return {"http_status": r["http_status"]}
    rep = r["report"]
    return {
        "http_status": 201,
        "decision": rep["decision"],
        "abstention_reason": rep["abstention_reason"],
        "log10_likelihood_ratio": rep["log10_likelihood_ratio"],
        "calibration_population": rep["calibration_population"],
        "pretraining_overlap_label": any(
            x.startswith("Possible pretraining overlap") for x in rep["limitations"]
        ),
        # which genre-check note the report carries (fixed phrases from scoring_wiring)
        "genre_check": next(
            (
                tag
                for tag, phrase in (
                    ("variant_of_detected", "is a kind of"),
                    ("disagrees", "GENRE CHECK DISAGREES"),
                    ("agrees", "agrees with the automatic check"),
                    ("detected_automatically", "Genre detected automatically"),
                )
                if any(phrase in x for x in rep["limitations"])
            ),
            None,
        ),
        "case_validation_condition": None
        if rep.get("case_validation") is None
        else "{condition_known_messages}x{condition_questioned_messages}".format(
            **rep["case_validation"]
        ),
    }


def validated_lr_check(candidate: Path, fusion_run: Path, val_run: Path) -> dict[str, Any]:
    """The candidate's email_technical route applied to the validated run's evaluation-half
    raw scores must give the validated LRs (same fusion, calibration and size terms)."""
    with candidate.open("rb") as f:
        pol = pickle.load(f)["policies"]["email_technical"]  # our own artifact
    ev = pd.read_parquet(fusion_run / "predictions.parquet")
    raw = pd.read_parquet(val_run / "predictions.parquet")
    raw = raw[raw.comparator == "E2"][["pair_id", "raw_score"]].rename(columns={"raw_score": "e2"})
    d = ev.merge(raw, on="pair_id", how="inner", validate="one_to_one")
    k = d.messages_per_side.astype(int)
    q = d.questioned_size.fillna(d.messages_per_side).astype(int)
    llr = [
        pol["fitted"].log10_lr({"E2": float(s)}, int(a), int(b))
        for s, a, b in zip(d.e2, k, q, strict=True)
    ]
    diff = float((pd.Series(llr) - d.score.to_numpy()).abs().max())
    return {
        "fusion_run": fusion_run.name,
        "n_evaluation_half_pairs": len(ev),
        "n_matched": len(d),
        "max_abs_log10_lr_difference": diff,
        "reproduces": len(d) == len(ev) and diff < 1e-9,
    }


def _without_profile_name(rep: dict[str, Any]) -> dict[str, Any]:
    return {**rep, "model_versions": {**rep["model_versions"], "scorer": None}}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--deployed", type=Path, required=True)
    ap.add_argument("--candidate", type=Path, required=True)
    ap.add_argument("--n-known", type=int, default=20)
    ap.add_argument("--n-questioned", type=int, default=10)
    ap.add_argument(
        "--fusion-run", type=Path, default=RUNS / "w6_asf_luar_q5_slicemax_auth-423c2dd4"
    )
    ap.add_argument("--val-run", type=Path, default=RUNS / "w6_asf_val-6e34fec6-6a18eaf7")
    ap.add_argument("--out", type=Path, default=Path("artifacts/analyses"))
    a = ap.parse_args()
    lr_check = validated_lr_check(a.candidate, a.fusion_run, a.val_run)
    known = _txt(synthetic_messages(1, a.n_known), "Known")
    questioned = _txt(synthetic_messages(2, a.n_questioned), "Questioned")
    cases = {"email_technical": "email_technical", "email": "email", "undeclared": None}
    raw: dict[str, dict[str, Any]] = {}
    for label, path in (("deployed", a.deployed), ("candidate", a.candidate)):
        os.environ[PROFILE_ENV] = str(path)
        client = TestClient(create_app())
        client.get("/v1/health")
        raw[label] = {c: _post(client, known, questioned, reg) for c, reg in cases.items()}
    cand_tech = _summary(raw["candidate"]["email_technical"])
    dep_tech = _summary(raw["deployed"]["email_technical"])
    default_identical = {
        c: raw["deployed"][c]["http_status"] == 201
        and raw["candidate"][c]["http_status"] == 201
        and _without_profile_name(raw["deployed"][c]["report"])
        == _without_profile_name(raw["candidate"][c]["report"])
        for c in ("email", "undeclared")
    }
    checks = {
        "candidate_route_reproduces_validated_lrs": lr_check["reproduces"],
        "candidate_email_technical_scored": cand_tech.get("log10_likelihood_ratio") is not None,
        "candidate_email_technical_population_named": str(
            cand_tech.get("calibration_population")
        ).startswith("ASF technical mailing lists"),
        "candidate_email_technical_label": cand_tech.get("pretraining_overlap_label") is True,
        "deployed_email_technical_abstains": dep_tech.get("abstention_reason")
        == "no_calibration_population",
        **{f"default_{c}_identical_except_profile_name": v for c, v in default_identical.items()},
    }
    report = {
        "synthetic_case": {"n_known": a.n_known, "n_questioned": a.n_questioned, "seeds": [1, 2]},
        "deployed": {"profile": a.deployed.stem, "bundle_sha256": sha256_file(a.deployed)},
        "candidate": {"profile": a.candidate.stem, "bundle_sha256": sha256_file(a.candidate)},
        "results": {label: {c: _summary(r) for c, r in per.items()} for label, per in raw.items()},
        "validated_lr_check": lr_check,
        "checks": checks,
        "passed": all(checks.values()),
    }
    h = hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()[:8]
    out = a.out / f"w6_candidate_e2e-{h}" / "report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    write_json(out, report)
    print(out)
    print(json.dumps(report, indent=1))
    if not report["passed"]:
        raise SystemExit("end-to-end check failed")


if __name__ == "__main__":
    main()
