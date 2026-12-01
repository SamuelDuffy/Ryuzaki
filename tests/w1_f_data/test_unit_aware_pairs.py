"""Audit 2026-12-01: negatives never pair two authors of one split unit (one person's several
addresses), and datasets without units sample exactly as before. Synthetic IDs only."""

from __future__ import annotations

import pytest
from textstyle_core.schemas import Message
from textstyle_eval.pairs import PairSamplerConfig, sample_pairs
from textstyle_eval.pairs.sampler import check_pairs_within_splits
from textstyle_eval.splits import LeakageError, SplitManifest, apply_split, assign_authors
from textstyle_eval.splits.splitter import _manifest_hash

CFG = PairSamplerConfig(messages_per_side=(3,), negatives_per_author=3)


def test_no_negative_inside_a_split_unit(messages: list[Message]) -> None:
    authors = sorted({m.author_id for m in messages})
    # pair up authors into two-address "people"
    units = {a: f"u{i // 2}" for i, a in enumerate(authors)}
    sm = assign_authors(authors, dataset_id="d", seed=0, units=units)
    msgs = apply_split(messages, sm)
    pm = sample_pairs(msgs, sm, CFG, 0)
    negs = [p for p in pm.pairs if p.label == 0]
    assert negs
    assert all(units[p.author_a] != units[p.author_b] for p in negs)
    assert pm.unit_aware_negatives is True
    assert "unit_aware_negatives" in pm.hash_body()
    # without the exclusion, the same data would produce within-unit negatives
    plain = assign_authors(authors, dataset_id="d", seed=0)
    base = sample_pairs(apply_split(messages, plain), plain, CFG, 0)
    assert any(units[p.author_a] == units[p.author_b] for p in base.pairs if p.label == 0)


def test_no_units_keeps_manifest_bytes(messages: list[Message]) -> None:
    sm = assign_authors(sorted({m.author_id for m in messages}), dataset_id="d", seed=0)
    pm = sample_pairs(apply_split(messages, sm), sm, CFG, 0)
    assert pm.unit_aware_negatives is False
    assert "unit_aware_negatives" not in pm.hash_body()  # old manifests keep their hash


def test_guard_rejects_within_unit_negative(messages: list[Message]) -> None:
    authors = sorted({m.author_id for m in messages})
    plain = assign_authors(authors, dataset_id="d", seed=0)
    pm = sample_pairs(apply_split(messages, plain), plain, CFG, 0)
    neg = next(p for p in pm.pairs if p.label == 0)
    body = plain.model_dump()
    body["split_units"] = {neg.author_a: "same", neg.author_b: "same"}
    body["manifest_hash"] = _manifest_hash({k: v for k, v in body.items() if k != "manifest_hash"})
    with pytest.raises(LeakageError):
        check_pairs_within_splits(pm, SplitManifest.model_validate(body))
