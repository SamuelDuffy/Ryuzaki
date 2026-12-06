"""Audit 2026-12-01: fusion's calibration/evaluation halves and author counts use split units
(one person's several addresses) when predictions carry them; without unit columns nothing
changes. Synthetic IDs and scores only."""

from __future__ import annotations

import numpy as np
import pandas as pd
from textstyle_eval.artifacts.compute import by_unit, compute_all
from textstyle_eval.fusion_run import _split_val


def _wide(with_units: bool) -> pd.DataFrame:
    rng = np.random.default_rng(0)
    authors = [f"a{i:02d}" for i in range(40)]
    unit = {a: f"p{i // 2}" for i, a in enumerate(authors)}  # 20 people, 2 addresses each
    rows = []
    for i, a in enumerate(authors):
        b = authors[(i + 2) % len(authors)]  # never the same person
        rows.append((f"pos{i}", a, a, 1, rng.normal(1, 1)))
        rows.append((f"neg{i}", a, b, 0, rng.normal(-1, 1)))
    df = pd.DataFrame(rows, columns=["pair_id", "author_a", "author_b", "label", "E2"])
    if with_units:
        df = df.assign(unit_a=df.author_a.map(unit), unit_b=df.author_b.map(unit))
    return df.set_index("pair_id")


def _people(df: pd.DataFrame) -> set[str]:
    u = by_unit(df)
    return set(u.author_a) | set(u.author_b)


def test_inner_split_keeps_each_person_in_one_half() -> None:
    plain_cal, plain_ev = _split_val(_wide(False), "salt")
    unit = {f"a{i:02d}": f"p{i // 2}" for i in range(40)}
    spans = {unit[a] for a in _people(plain_cal)} & {unit[a] for a in _people(plain_ev)}
    assert spans  # hashing addresses splits some people across the halves (the defect)
    cal, ev = _split_val(_wide(True), "salt")
    assert len(cal) and len(ev)
    assert not _people(cal) & _people(ev)  # unit IDs: no person in both halves


def test_without_units_split_is_unchanged() -> None:
    w = _wide(False)
    cal, ev = _split_val(w, "salt")
    assert by_unit(w) is w
    again = _split_val(w.copy(), "salt")
    assert cal.equals(again[0]) and ev.equals(again[1])


def test_counts_and_bootstrap_use_units() -> None:
    w = _wide(True).reset_index()
    preds = w.assign(
        comparator="E2",
        split="val",
        stratum=np.where(w.label == 1, "positive_same_topic", "negative_same_topic"),
        difficulty="x",
        messages_per_side=10,
        questioned_size=np.nan,
        raw_score=w.E2,
        score=w.E2,
        score_semantics="uncalibrated_similarity",
    )
    _, _, slices = compute_all(
        preds, max_fprs=(0.05,), n_resamples=20, seed=0, ci_level=0.95, source_hash="x"
    )
    assert {s["n_authors"] for s in slices if s["slice"].endswith("neg=all")} == {20}
    plain = preds.drop(columns=["unit_a", "unit_b"])
    _, _, slices = compute_all(
        plain, max_fprs=(0.05,), n_resamples=20, seed=0, ci_level=0.95, source_hash="x"
    )
    assert {s["n_authors"] for s in slices if s["slice"].endswith("neg=all")} == {40}
