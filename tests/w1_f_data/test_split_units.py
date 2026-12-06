"""Grouped / stratified author splits (W6 leakage guard). Synthetic author IDs only."""

from __future__ import annotations

import pytest
from textstyle_core.schemas import Split
from textstyle_eval.splits.splitter import LeakageError, SplitManifest, assign_authors

FR: dict[Split, float] = {"train": 0.34, "val": 0.33, "test": 0.33}


def test_plain_split_unchanged_and_hash_stable() -> None:
    authors = [f"a{i:03d}" for i in range(60)]
    m = assign_authors(authors, dataset_id="d", seed=13, fractions=FR)
    assert m.split_units is None
    # Round trip keeps the hash (old manifests have no split_units key).
    dumped = m.model_dump(mode="json")
    dumped.pop("split_units")
    assert SplitManifest.model_validate(dumped).manifest_hash == m.manifest_hash


def test_units_never_cross_splits_and_strata_spread() -> None:
    authors = [f"a{i:03d}" for i in range(90)]
    units = {f"a{i:03d}": f"u{i // 3}" for i in range(0, 30)}  # ten 3-address people
    strata = {a: ("kafka" if i % 2 else "spark") for i, a in enumerate(authors)}
    m = assign_authors(authors, dataset_id="d", seed=13, fractions=FR, units=units, strata=strata)
    where = m.author_to_split()
    for u in set(units.values()):
        assert len({where[a] for a, uu in units.items() if uu == u}) == 1
    for s in ("train", "val", "test"):
        assert {strata[a] for a in m.authors[s]} == {"kafka", "spark"}
    assert sorted(where) == sorted(authors)
    again = assign_authors(
        authors, dataset_id="d", seed=13, fractions=FR, units=units, strata=strata
    )
    assert again == m  # deterministic


def test_manifest_rejects_a_unit_split_across() -> None:
    m = assign_authors(
        ["a", "b", "c", "d"], dataset_id="d", seed=1, fractions=FR, units={"a": "u", "b": "u"}
    )
    body = m.model_dump()
    where = m.author_to_split()
    other = next(s for s in ("train", "val", "test") if s != where["a"])
    body["authors"] = {s: tuple(x for x in a if x != "b") for s, a in body["authors"].items()}
    body["authors"][other] = (*body["authors"][other], "b")
    with pytest.raises((LeakageError, ValueError)):
        SplitManifest.model_validate(body)
