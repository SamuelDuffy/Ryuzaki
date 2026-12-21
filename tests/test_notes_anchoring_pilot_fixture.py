"""The anchoring pilot's synthetic design fixture (docs/protocols/notes-anchoring-pilot.md):
complete crossing, valid selectors, no message text and no results. The study is not run."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "synthetic_only"
DESIGN: dict[str, Any] = json.loads(
    (FIX / "notes_anchoring_pilot" / "design.json").read_text(encoding="utf-8")
)
EXP: dict[str, Any] = json.loads((FIX / "harbour_demo" / "expected.json").read_text("utf-8"))


def _harbour_texts() -> list[str]:
    out = []
    for fid in ("E1", "E2", "E6"):
        doc = json.loads((FIX / "harbour_demo" / EXP["exhibits"][fid]["filename"]).read_text())
        key = "content" if fid in ("E1", "E6") else "text"
        out += [m[key] for m in doc["messages"] if isinstance(m.get(key), str) and len(m[key]) > 20]
    return out


def test_design_is_synthetic_and_has_no_results() -> None:
    assert DESIGN["synthetic_only"] is True
    assert DESIGN["status"] == "design_only_not_run"
    assert DESIGN["results"] is None
    assert (ROOT / DESIGN["protocol"]).is_file()
    blob = json.dumps(DESIGN)
    assert not re.search(r"\b(tpr|fpr|auc|precision|recall|accuracy)\b", blob, re.I)
    assert not [t for t in _harbour_texts() if t in blob]


def test_every_condition_is_crossed_with_both_arms() -> None:
    conditions = [c["condition"] for c in DESIGN["conditions"]]
    assert conditions == ["absent", "sparse", "complete", "incorrect"]
    assert [a["arm"] for a in DESIGN["arms"]] == ["evidence_first", "notes_first"]
    assert DESIGN["conditions"][0]["records"] == []
    assert len(DESIGN["variants"]["seeds"]) == len(set(DESIGN["variants"]["seeds"])) >= 1
    planted = {
        r.get("planted_error")
        for c in DESIGN["conditions"]
        if c["condition"] == "incorrect"
        for r in c["records"]
    }
    assert planted == {
        "copies_counted_independent",
        "contrary_record_as_support",
        "wrong_time_unsupported_by_evidence",
    }
    assert all(
        "planted_error" not in r
        for c in DESIGN["conditions"]
        if c["condition"] != "incorrect"
        for r in c["records"]
    )


def test_records_use_known_selectors_and_kinds() -> None:
    selectors = set(DESIGN["selectors"])
    passages = set(EXP["reuse"]["passages"])
    for c in DESIGN["conditions"]:
        for r in c["records"]:
            assert r["kind"] in {"finding", "hypothesis_observation", "artifact_note", "case_notes"}
            if r["kind"] == "case_notes":
                assert "{query}" in r["text_template"] and "refs" not in r
                continue
            assert r["refs"]
            for ref in r["refs"]:
                assert ref["selector"] in selectors
                if ref["selector"] == "copy_pair":
                    assert ref["passage"] in passages
                else:
                    assert re.fullmatch(r"L[1-9]", ref["lead"]) and ref["index"] >= 0
