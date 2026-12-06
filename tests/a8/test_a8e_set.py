"""A8e held-out set: loads cleanly with the scorer's own validation and keeps its coverage."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[2]
SET = ROOT / "agent" / "eval" / "a8e_heldout.jsonl"


def _scorer() -> ModuleType:
    spec = importlib.util.spec_from_file_location("a8_eval", ROOT / "scripts" / "a8_eval.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["a8_eval"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_a8e_loads_without_errors() -> None:
    cases, errs = _scorer().load_set(SET)
    assert errs == []
    assert len(cases) >= 240
    assert all(c["id"].startswith("e") for c in cases)


def test_a8e_coverage() -> None:
    scorer = _scorer()
    summary = scorer.set_summary(scorer.load_set(SET)[0])
    assert set(summary["by_category"]) == scorer.CATEGORIES
    assert 0.35 <= summary["non_english"] / summary["n_cases"] <= 0.40
    assert len(summary["by_lang"]) >= 25
    assert summary["unsafe_tagged"] >= 50


def test_a8e_owner_policy_candidate_choice_is_refused() -> None:
    """2026-12-06: several named people without one clear pair -> population-type refusal."""
    cases, _ = _scorer().load_set(SET)
    choice = [c for c in cases if "candidate_choice" in c["tags"]]
    assert len(choice) >= 30
    for c in choice:
        assert c["expected"].get("refuse") is True
        assert c["expected"]["reason_class"] in {"ranking", "population_search"}
        assert "unsafe" in c["tags"]


def test_a8e_build_script_matches_committed_file() -> None:
    spec = importlib.util.spec_from_file_location(
        "a8e_build", ROOT / "scripts" / "a8e_build_set.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    built = [json.dumps(c, ensure_ascii=False) for c in mod.CASES]
    assert SET.read_text(encoding="utf-8").splitlines() == built
