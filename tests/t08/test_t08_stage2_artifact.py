"""T08 stage 2: the committed run artifact verifies (checksums, research flags, no text
columns, decisions re-derived from the frozen thresholds, report recomputed from the scores).

Reads only the committed artifact (hashed IDs and scores; no data/ needed). Slow: the report
recompute runs every bootstrap again (about 20 s).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import textstyle_eval.t08_screening as t8

REPO = Path(__file__).resolve().parents[2]
RUN = REPO / "artifacts/analyses/t08_screening_forum-dfd9b4bb"


@pytest.mark.slow
@pytest.mark.skipif(not RUN.exists(), reason="T08 stage-2 artifact not present")
def test_stage2_artifact_verifies() -> None:
    assert t8.verify_run(RUN, profile_root=REPO) == []


@pytest.mark.skipif(not RUN.exists(), reason="T08 stage-2 artifact not present")
def test_stage2_artifact_is_research_only() -> None:
    report = json.loads((RUN / "report.json").read_text(encoding="utf-8"))
    prov = json.loads((RUN / "provenance.json").read_text(encoding="utf-8"))
    for body in (report, prov):
        assert body["research_only"] is True
        assert body["activates_product_screening"] is False
        assert body["writes_threshold"] is False
    assert prov["n_pairs_without_score"] == 0
