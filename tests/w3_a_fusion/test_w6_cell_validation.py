"""W6 per-cell validation: false SUPPORTS is counted per cell, separately for all negatives and
same-topic negatives, and the predeclared 5% point-estimate rule is applied per row.

Synthetic scores only (no text)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]


def _load() -> ModuleType:
    path = ROOT / "scripts" / "w6_cell_validation.py"
    spec = importlib.util.spec_from_file_location("w6_cell_validation", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["w6_cell_validation"] = mod
    spec.loader.exec_module(mod)
    return mod


W6 = _load()


def _frame() -> pd.DataFrame:
    rng = np.random.default_rng(0)
    authors = [f"a{i:02d}" for i in range(30)]
    rows = []
    for k in (10, 25):
        for i, a in enumerate(authors):
            b = authors[(i + 1) % len(authors)]
            rows.append((k, a, a, 1, "positive_same_topic", 2.0 + rng.normal(0, 0.1)))
            # random negatives are always well below the support threshold
            rows.append((k, a, b, 0, "negative_random", -2.0))
            # same-topic negatives: in the 10-known cell, 3 of 30 reach SUPPORTS (10%)
            hit = k == 10 and i < 3
            rows.append((k, a, b, 0, "negative_same_topic", 1.5 if hit else -2.0))
    df = pd.DataFrame(
        rows, columns=["messages_per_side", "author_a", "author_b", "label", "stratum", "score"]
    )
    return df.assign(questioned_size=np.nan)


def test_cells_split_negative_sets_and_apply_rule() -> None:
    rows = W6.cell_rows(_frame(), support=1.0, inconsistent=-1.0, min_questioned=5, label="t")
    by = {(r["known"], r["negatives"]): r for r in rows}
    assert set(by) == {
        (10, "all"),
        (10, "negative_same_topic"),
        (25, "all"),
        (25, "negative_same_topic"),
    }
    st10 = by[(10, "negative_same_topic")]["different_author"]
    assert st10["false_supports"]["numerator"] == 3
    assert st10["false_supports"]["denominator"] == 30
    assert by[(10, "negative_same_topic")]["passes_false_supports_rule"] is False
    all10 = by[(10, "all")]["different_author"]["false_supports"]
    assert (all10["numerator"], all10["denominator"]) == (3, 60)
    assert by[(10, "all")]["passes_false_supports_rule"] is True  # exactly 5% passes (<=)
    assert by[(25, "negative_same_topic")]["passes_false_supports_rule"] is True
    assert by[(25, "all")]["same_author"]["true_supports"]["value"] == 1.0
    assert by[(25, "all")]["n_authors"] == 30
