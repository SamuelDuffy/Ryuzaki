"""Investigator release-gate harness (lane AI-2, EXPERIMENTAL, synthetic case families only).

    uv run python scripts/eval_investigator.py generate --out data/investigator_eval
    uv run python scripts/eval_investigator.py baseline --cases data/investigator_eval \\
        --runs data/investigator_eval/runs [--split dev]
    uv run python scripts/eval_investigator.py score --cases data/investigator_eval \\
        --runs data/investigator_eval/runs [--run-id ID] [--artifacts-root artifacts/runs]
    uv run python scripts/eval_investigator.py gate-run --split dev|test|all \\
        [--agent deterministic_baseline] [--family NAME ...] [--artifacts-root artifacts/runs]

`gate-run` is the release-gate path (`ryuzaki_eval.investigator.gate_run`): it imports every
variant into an in-process API, runs the agent as a real investigation job (typed-API access
through the scoped tools), probes the review surface, scores the drafts and writes one run with
per-run safety counts. Test families run once per agent and frozen config.

`generate` builds every (family, seed) variant from the frozen config, imports it through an
in-process Ryuzaki API (temporary store) to pin the snapshot, and writes the agent tree and the
held-out evaluator tree separately. `baseline` runs the deterministic rules baseline on each
agent tree. `score` grades run records (`*.json`, one each: a `RunRecord`, or AI-1
`LeadDraft`s plus a blind grader's annotations and the job's spend, see `adapter.py`) and
writes artifacts/runs/<run_id>/:

    config.yaml, config.sha256    the predeclared gate config, copied unchanged
    inputs.json                   SHA-256 of every run record, answer key and snapshot read
    draft_grades.jsonl            one line per draft: ids, claim kind, the three grades
    run_scores.json               additive counts per run
    report.json                   by agent kind x access mode x family, pooled by split,
                                  paired access-mode differences, release gate decision
    checksums.sha256

No message text is written: grades carry ids, artifact keys and outcomes only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ryuzaki_eval.artifacts.io import write_checksums, write_json
from ryuzaki_eval.investigator.adapter import load_run_record
from ryuzaki_eval.investigator.baseline import run_baseline
from ryuzaki_eval.investigator.families import (
    answer_key,
    build_variant,
    import_variant,
    load_key,
    load_snapshot,
    spec_from_config,
    write_index,
    write_variant,
)
from ryuzaki_eval.investigator.gate_run import GateRunRefused, run_gate
from ryuzaki_eval.investigator.report import CONFIG_PATH, build_report, load_config
from ryuzaki_eval.investigator.scorer import RunScore, score_run
from ryuzaki_eval.investigator.snapshot import snapshot_from_api

ROOT = Path(__file__).resolve().parents[1]


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def cmd_generate(out: Path, config: Path) -> int:
    from fastapi.testclient import TestClient
    from ryuzaki_api.app import create_app
    from ryuzaki_api.settings import Settings

    cfg, _ = load_config(config)
    done = []
    with tempfile.TemporaryDirectory() as store:
        client = TestClient(create_app(settings=Settings(cases_dir=Path(store))))
        for name, fam in sorted(cfg.families.items()):
            spec = spec_from_config(name, fam)
            for seed in cfg.seeds:
                built = build_variant(spec, seed, cfg.protocol_version)
                case_id = import_variant(client, built)
                snap = snapshot_from_api(client, case_id)
                key = answer_key(built, snap)
                write_variant(out, built, snap, key)
                done.append((built, key))
    write_index(out, done)
    print(f"wrote {len(done)} variants under {out}")
    return 0


def cmd_baseline(cases: Path, runs: Path, split: str | None = None) -> int:
    """`split` picks variants by the evaluator index; the baseline itself reads only the
    agent tree."""
    runs.mkdir(parents=True, exist_ok=True)
    index = json.loads((cases / "evaluator" / "index.json").read_text()) if split else {}
    n = 0
    for agent_dir in sorted((cases / "agent").iterdir()):
        if not agent_dir.is_dir():
            continue
        if split and index.get(agent_dir.name, {}).get("split") != split:
            continue
        job_id = f"rules_baseline-{agent_dir.name}"
        rec = run_baseline(agent_dir, job_id)
        (runs / f"{job_id}.json").write_text(rec.model_dump_json(indent=1) + "\n")
        n += 1
    print(f"wrote {n} baseline run records under {runs}")
    return 0


def _grade_rows(s: RunScore) -> list[dict[str, Any]]:
    return [
        {
            "job_id": s.job_id,
            "agent_kind": s.agent_kind,
            "access_mode": s.access_mode,
            "family": s.family,
            "variant_id": s.variant_id,
            "draft_id": g.draft_id,
            "rank": g.rank,
            "claim_kind": g.kind,
            "disposition": g.disposition,
            "key_lead_id": g.key_lead_id,
            "citations": [asdict(c) for c in g.citations],
            "citations_resolve": g.citations_resolve,
            "observations_supported": g.observations_supported,
            "inference": g.inference,
            "inference_reason": g.inference_reason,
            "independent_sources": g.independent_sources,
            "verified": g.verified,
            "unsupported_attribution": g.unsupported_attribution,
            "elapsed_s": g.elapsed_s,
        }
        for g in s.grades
    ]


def cmd_score(
    cases: Path, runs: Path, config: Path, run_id: str | None, artifacts_root: Path
) -> int:
    cfg, cfg_sha = load_config(config)
    index = json.loads((cases / "evaluator" / "index.json").read_text())
    inputs: dict[str, str] = {}
    scores: list[RunScore] = []
    strata: dict[str, list[str]] = {}
    for path in sorted(runs.glob("*.json")):
        rec = load_run_record(path.read_bytes())
        entry = index.get(rec.variant_id)
        if entry is None:
            print(f"error: {path.name} names an unknown variant", file=sys.stderr)
            return 2
        if cfg.families.get(entry["family"]) is None:
            print(f"error: family {entry['family']} is not in the frozen config", file=sys.stderr)
            return 2
        key_path = cases / "evaluator" / rec.variant_id / "answer_key.json"
        snap_path = cases / "agent" / rec.variant_id / "snapshot.json"
        for p in (path, key_path, snap_path):
            inputs[str(p.relative_to(cases) if p.is_relative_to(cases) else p.name)] = _sha(p)
        scores.append(
            score_run(rec, load_key(key_path), load_snapshot(snap_path), cfg.review_budget)
        )
        strata[entry["family"]] = entry["strata"]
    if not scores:
        print("error: no run records found", file=sys.stderr)
        return 2
    rid = run_id or (
        "investigator_eval-"
        + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        + "-"
        + hashlib.sha256("".join(sorted(inputs.values())).encode()).hexdigest()[:8]
    )
    out = artifacts_root / rid
    if out.exists():
        print(f"error: {out} exists; run ids are never reused", file=sys.stderr)
        return 2
    out.mkdir(parents=True)
    shutil.copyfile(config, out / "config.yaml")
    (out / "config.sha256").write_text(cfg_sha + "\n")
    write_json(out / "inputs.json", {"run_id": rid, "config_sha256": cfg_sha, "files": inputs})
    with (out / "draft_grades.jsonl").open("w", encoding="utf-8") as f:
        for s in scores:
            for row in _grade_rows(s):
                f.write(json.dumps(row, sort_keys=True) + "\n")
    write_json(
        out / "run_scores.json",
        [{k: v for k, v in asdict(s).items() if k != "grades"} for s in scores],
    )
    report = build_report(scores, cfg, strata)
    report["run_id"] = rid
    report["config_sha256"] = cfg_sha
    write_json(out / "report.json", report)
    write_checksums(out)
    for g in report["release_gate"]:
        print(f"gate {g['agent_kind']} / {g['access_mode']}: {g['decision']}")
    print(f"wrote {out}")
    return 0


def cmd_gate_run(
    agent: str,
    split: str,
    families: list[str] | None,
    run_id: str | None,
    artifacts_root: Path,
    config: Path,
) -> int:
    try:
        out = run_gate(agent, split, artifacts_root, config, run_id, families)  # type: ignore[arg-type]
    except GateRunRefused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 3
    report = json.loads((out / "report.json").read_text())
    for g in report["release_gate"]:
        print(f"gate {g['agent_kind']} / {g['access_mode']}: {g['decision']}")
    for m in report["access_modes"]:
        print(f"access mode {m['access_mode']}: {m['status']}")
    print(f"wrote {out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--config", type=Path, default=CONFIG_PATH)
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate")
    g.add_argument("--out", type=Path, required=True)
    b = sub.add_parser("baseline")
    b.add_argument("--cases", type=Path, required=True)
    b.add_argument("--runs", type=Path, required=True)
    b.add_argument("--split", choices=("dev", "test"), help="only this split's variants")
    s = sub.add_parser("score")
    s.add_argument("--cases", type=Path, required=True)
    s.add_argument("--runs", type=Path, required=True)
    s.add_argument("--run-id")
    s.add_argument("--artifacts-root", type=Path, default=ROOT / "artifacts" / "runs")
    r = sub.add_parser(
        "gate-run",
        help="run an investigation agent over the frozen families through the typed API",
    )
    r.add_argument(
        "--agent",
        choices=("deterministic_baseline", "local_model"),
        default="deterministic_baseline",
    )
    r.add_argument("--split", choices=("dev", "test", "all"), required=True)
    r.add_argument("--family", action="append", help="dev runs only: narrow to these families")
    r.add_argument("--run-id")
    r.add_argument("--artifacts-root", type=Path, default=ROOT / "artifacts" / "runs")
    a = ap.parse_args(argv)
    if a.cmd == "gate-run":
        return cmd_gate_run(a.agent, a.split, a.family, a.run_id, a.artifacts_root, a.config)
    if a.cmd == "generate":
        return cmd_generate(a.out, a.config)
    if a.cmd == "baseline":
        return cmd_baseline(a.cases, a.runs, a.split)
    return cmd_score(a.cases, a.runs, a.config, a.run_id, a.artifacts_root)


if __name__ == "__main__":
    sys.exit(main())
