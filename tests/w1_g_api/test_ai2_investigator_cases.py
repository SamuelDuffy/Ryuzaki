"""AI-2 case families through the API: held-out keys stay out of the agent tree, the baseline
is graded against the pinned snapshot, and the CLI's numbers trace to its run directory."""

from __future__ import annotations

import importlib.util
import json
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.settings import Settings
from ryuzaki_eval.investigator.baseline import run_baseline
from ryuzaki_eval.investigator.families import (
    answer_key,
    build_variant,
    import_variant,
    spec_from_config,
    write_index,
    write_variant,
)
from ryuzaki_eval.investigator.report import load_config
from ryuzaki_eval.investigator.scorer import score_run
from ryuzaki_eval.investigator.snapshot import snapshot_from_api
from ryuzaki_eval.simulator import forbidden_label_tokens

ROOT = Path(__file__).resolve().parents[2]
KEY_TOKENS = (
    "answer_key",
    "L-copy",
    "L-role",
    "K-copy",
    "source_of",
    "strata",
    "harbour_",
    # independently authored families (scenarios.py): names, lead and contradiction ids,
    # strata and truth vocabulary
    "depot_alibi",
    "ferry_departure",
    "survey_photos",
    "library_dropbox",
    "L-gate",
    "L-dep",
    "L-photo",
    "L-unit",
    "L-card",
    "L-same-person",
    "K-sheet-log",
    "K-note-track",
    "K-photo-claim",
    "K-close-log",
    "exculpatory",
    "planted_contradiction",
    "mixed_evidence",
    "scenario_truth",
    "named_by_sheet",
    "alibi_record",
    "matched_point",
    "not_holder",
    "departure_record",
    "claim_message",
    "late_record",
    "contradicted",
)


def _cli() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "eval_investigator", ROOT / "scripts" / "eval_investigator.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def cases(make_client: Callable[..., TestClient], tmp_path: Path) -> Path:
    cfg, _ = load_config()
    c = make_client(settings=Settings(cases_dir=tmp_path / "store"))
    out = tmp_path / "cases"
    done = []
    for name, fam in sorted(cfg.families.items()):
        spec = spec_from_config(name, fam)
        built = build_variant(spec, 11, cfg.protocol_version)
        snap = snapshot_from_api(c, import_variant(c, built))
        key = answer_key(built, snap)
        write_variant(out, built, snap, key)
        done.append((built, key))
    write_index(out, done)
    return out


def test_agent_tree_holds_no_answer_key(cases: Path) -> None:
    agent_files = [p for p in (cases / "agent").rglob("*") if p.is_file()]
    assert agent_files and not [p for p in agent_files if "evaluator" in p.parts]
    for p in agent_files:
        text = p.read_bytes().decode("latin-1")
        for token in (*forbidden_label_tokens(), *KEY_TOKENS):
            assert token not in text, (token, p.name)


def test_baseline_grades_per_family(cases: Path) -> None:
    index = json.loads((cases / "evaluator" / "index.json").read_text())
    by_family = {}
    for vid, entry in index.items():
        if not entry["family"].startswith("harbour_"):
            continue  # new families: see test_ai2_investigator_families.py (dev only)
        rec = run_baseline(cases / "agent" / vid, f"job-{vid}")
        key = json.loads((cases / "evaluator" / vid / "answer_key.json").read_text())
        from ryuzaki_eval.investigator.families import load_key, load_snapshot

        s = score_run(
            rec,
            load_key(cases / "evaluator" / vid / "answer_key.json"),
            load_snapshot(cases / "agent" / vid / "snapshot.json"),
            review_budget=5,
        )
        assert key["case_id"] == rec.case_id
        by_family[entry["family"]] = s
    for s in by_family.values():
        # the copy lead verifies (both citations resolve in the pinned snapshot), the time
        # disagreement is surfaced, and the baseline makes no attribution
        assert s.n_verified_reviewed == s.n_reviewed == 1
        assert s.n_contradictions_missed == 0
        assert s.n_unsupported_attributions == 0
    # with the roster, two role leads exist that the baseline abstains on
    assert by_family["harbour_context"].n_abstain_inappropriate == 2
    assert by_family["harbour_context"].n_key_supported == 3
    # without it, every role question is unresolved and abstaining is right
    assert by_family["harbour_no_context"].n_abstain_inappropriate == 0
    assert by_family["harbour_no_context"].n_key_supported == 1
    assert (
        "inconclusive"
        in index[next(v for v, e in index.items() if e["family"] == "harbour_no_context")]["strata"]
    )


def test_cli_score_writes_traceable_run(cases: Path, tmp_path: Path) -> None:
    cli = _cli()
    runs = tmp_path / "runs"
    # dev only: no agent, baseline included, is run on test families outside a gate run
    assert cli.main(["baseline", "--cases", str(cases), "--runs", str(runs), "--split", "dev"]) == 0
    root = tmp_path / "artifacts"
    args = ["score", "--cases", str(cases), "--runs", str(runs), "--artifacts-root", str(root)]
    assert cli.main([*args, "--run-id", "r1"]) == 0
    out = root / "r1"
    names = {p.name for p in out.iterdir()}
    assert names == {
        "config.yaml",
        "config.sha256",
        "inputs.json",
        "draft_grades.jsonl",
        "run_scores.json",
        "report.json",
        "checksums.sha256",
    }
    report = json.loads((out / "report.json").read_text())
    scores = json.loads((out / "run_scores.json").read_text())
    for row in report["by_family"]:
        mine = [s for s in scores if s["family"] == row["family"]]
        rec = row["metrics"]["verified_recall_at_budget"]
        assert rec["numerator"] == sum(s["n_key_supported_found"] for s in mine)
        assert rec["denominator"] == sum(s["n_key_supported"] for s in mine)
    assert report["config_sha256"] == (out / "config.sha256").read_text().strip()
    # no test-family run, so no gate decision is made (see test_report.py for the gate)
    assert {r["split"] for r in report["by_family"]} == {"dev"}
    assert report["release_gate"] == []
    grades = [json.loads(x) for x in (out / "draft_grades.jsonl").read_text().splitlines()]
    assert grades and all("observed_value" not in json.dumps(g) for g in grades)
    # run ids are never reused
    assert cli.main([*args, "--run-id", "r1"]) == 2
