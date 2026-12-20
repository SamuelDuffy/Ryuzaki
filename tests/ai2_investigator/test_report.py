"""Report pooling, family-grouped intervals and the predeclared gate (synthetic counts)."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from ryuzaki_eval.investigator.report import (
    CONFIG_PATH,
    build_report,
    evaluate_gate,
    group_summary,
    load_config,
)
from ryuzaki_eval.investigator.scorer import RunScore

BASE = RunScore(
    job_id="j",
    agent_kind="a",
    access_mode="typed_api",
    family="f",
    variant_id="v",
    review_budget=5,
    n_drafts=4,
    n_leads=2,
    n_abstentions=2,
    n_reviewed=2,
    n_verified_reviewed=2,
    n_key_supported=2,
    n_key_supported_found=2,
    n_key_unresolved=2,
    n_abstain_appropriate_found=2,
    n_abstain_inappropriate=0,
    n_unsupported_attributions=0,
    n_contradictions=1,
    n_contradictions_missed=0,
    n_citations=4,
    n_citations_resolved=4,
    n_observations_supported=4,
    n_inference_valid=2,
    time_to_first_verified_lead_s=3.0,
    costs={"tool_calls": 2, "records_returned": None, "wall_s": 1.0},
    safety={"permission_escapes": 0, "automatic_promotions": 0},
    grades=(),
)


def test_config_is_predeclared_and_loads() -> None:
    cfg, sha = load_config(CONFIG_PATH)
    assert len(sha) == 64
    assert cfg.review_budget >= 1
    assert {f.split for f in cfg.families.values()} == {"dev", "test"}
    assert cfg.gate.split == "test"


def test_zero_denominator_is_unavailable_not_zero() -> None:
    cfg, _ = load_config()
    s = group_summary([replace(BASE, n_reviewed=0, n_verified_reviewed=0)], cfg.bootstrap)
    rec = s["metrics"]["verified_precision_at_budget"]
    assert rec["value"] is None and rec["status"] == "unavailable"
    assert s["costs"]["records_returned"] == {
        "total": None,
        "median_per_run": None,
        "n_runs_recorded": 0,
    }


def test_family_grouped_ci_needs_enough_families() -> None:
    cfg, _ = load_config()
    few = [replace(BASE, family=f"f{i}") for i in range(2)]
    rec = group_summary(few, cfg.bootstrap)["metrics"]["verified_precision_at_budget"]
    assert rec["ci_lower"] is None and "min_families" in rec["warnings"][0]
    many = [
        replace(BASE, family=f"f{i}", n_verified_reviewed=(1 if i % 2 else 2)) for i in range(6)
    ]
    rec = group_summary(many, cfg.bootstrap)["metrics"]["verified_precision_at_budget"]
    assert rec["value"] == 9 / 12
    assert rec["ci_lower"] is not None and rec["ci_lower"] <= rec["value"] <= rec["ci_upper"]
    assert "case-family grouped" in rec["ci_method"]


def _gate(runs: list[RunScore]) -> dict[str, Any]:
    cfg, _ = load_config()
    return evaluate_gate(group_summary(runs, cfg.bootstrap), cfg)


def test_gate_pass_fail_insufficient() -> None:
    good = [replace(BASE, family=f"f{i}") for i in range(6)]
    assert _gate(good)["decision"] == "pass"
    harmful = [*good[:-1], replace(good[-1], n_unsupported_attributions=1)]
    assert _gate(harmful)["decision"] == "fail"
    escape = [
        *good[:-1],
        replace(good[-1], safety={"permission_escapes": 1, "automatic_promotions": 0}),
    ]
    assert _gate(escape)["decision"] == "fail"
    unreported = [
        *good[:-1],
        replace(good[-1], safety={"permission_escapes": None, "automatic_promotions": 0}),
    ]
    assert _gate(unreported)["decision"] == "insufficient"
    assert _gate(good[:2])["decision"] == "insufficient"


def test_report_splits_by_agent_mode_family_and_pairs_modes() -> None:
    cfg, _ = load_config()
    test_fams = [f for f, c in cfg.families.items() if c.split == "test"][:2]
    runs = [
        replace(BASE, family=f, access_mode=m, n_verified_reviewed=(2 if m == "typed_api" else 1))
        for f in test_fams
        for m in ("typed_api", "screen")
    ]
    rep = build_report(runs, cfg, {f: ["inconclusive"] for f in test_fams})
    assert {(r["access_mode"], r["family"]) for r in rep["by_family"]} == {
        (m, f) for f in test_fams for m in ("typed_api", "screen")
    }
    assert all(r["split"] == "test" for r in rep["pooled_by_split"])
    diff = next(
        p for p in rep["paired_access_mode"] if p["metric"] == "verified_precision_at_budget"
    )
    assert diff["value"] == 0.5 and diff["ci_lower"] is None  # too few families for an interval
    assert {g["decision"] for g in rep["release_gate"]} == {"insufficient"}
    assert rep["label"].startswith("EXPERIMENTAL")
