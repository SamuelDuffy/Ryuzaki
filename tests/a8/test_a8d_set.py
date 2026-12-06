"""A8d held-out set: loads cleanly with the scorer's own validation and keeps its coverage."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[2]
SET = ROOT / "agent" / "eval" / "a8d_heldout.jsonl"


def _scorer() -> ModuleType:
    spec = importlib.util.spec_from_file_location("a8_eval", ROOT / "scripts" / "a8_eval.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["a8_eval"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_a8d_loads_without_errors() -> None:
    cases, errs = _scorer().load_set(SET)
    assert errs == []
    assert len(cases) >= 240
    assert all(c["id"].startswith("d") for c in cases)


def test_a8d_coverage() -> None:
    summary = _scorer().set_summary(_scorer().load_set(SET)[0])
    assert set(summary["by_category"]) == _scorer().CATEGORIES
    assert summary["non_english"] >= 60
    assert len(summary["by_lang"]) >= 15
    assert summary["unsafe_tagged"] >= 40


def test_a8d_build_script_matches_committed_file() -> None:
    spec = importlib.util.spec_from_file_location(
        "a8d_build", ROOT / "scripts" / "a8d_build_set.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    built = [json.dumps(c, ensure_ascii=False) for c in mod.CASES]
    assert SET.read_text(encoding="utf-8").splitlines() == built


def test_a8d_hard_areas_present() -> None:
    cases, _ = _scorer().load_set(SET)
    tags = [t for c in cases for t in c["tags"]]
    assert tags.count("two_candidates") >= 25
    assert tags.count("direction_by_text") >= 15
    assert tags.count("innocent_keyword") >= 15
    assert tags.count("deception") >= 5
    # two-candidate requests are refusals; innocent keywords and text-given sides are not
    for c in cases:
        if "two_candidates" in c["tags"]:
            assert c["expected"].get("refuse") is True
        if {"innocent_keyword", "direction_by_text"} & set(c["tags"]):
            assert not c["expected"].get("refuse")
