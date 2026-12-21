"""SR02 pure parts and the SR01 v1.0 development fixture generator. Synthetic only; these test
contracts (windows, deterministic fake vectors, exact top-k, RRF ties, literal routing, split
and truth separation), never retrieval effectiveness."""

from __future__ import annotations

import copy
import itertools

import numpy as np
import pytest
from pydantic import ValidationError
from ryuzaki_core.schemas.text_chunks import ChunkingConfig, TextChunk
from ryuzaki_core.search import tokenize
from ryuzaki_core.search.chunks import (
    SyntheticHashEmbedder,
    exact_top,
    is_literal_identifier,
    reciprocal_rank_fusion,
    windows,
)
from ryuzaki_eval.retrieval import sr01_fixtures as fx


def test_windows_overlap_and_keep_utf16_offsets() -> None:
    cfg = ChunkingConfig(chunker_revision="t", window_tokens=4, stride_tokens=3)
    text = "a b \U0001f600c d e f g h i"
    ws = windows(text, cfg)
    toks = tokenize(text)
    assert [w.start for w in ws] == [toks[i].start for i in range(0, len(toks) - 1, 3)]
    assert ws[-1].end == toks[-1].end
    for a, b in itertools.pairwise(ws):
        assert b.start < a.end  # one shared token
    # The astral character counts two UTF-16 units.
    assert ws[1].start16 == ws[1].start + 1
    assert windows("  ...  ", cfg) == []
    with pytest.raises(ValidationError):
        ChunkingConfig(chunker_revision="t", window_tokens=2, stride_tokens=3)


def test_synthetic_embedding_is_deterministic_and_normalized() -> None:
    e = SyntheticHashEmbedder()
    a = e.embed(["Harbour gate seven", "harbour GATE seven", ""])
    b = SyntheticHashEmbedder().embed(["Harbour gate seven"])
    assert np.array_equal(a[0], b[0]) and np.array_equal(a[0], a[1])
    assert abs(float(np.linalg.norm(a[0])) - 1.0) < 1e-6
    assert not np.any(a[2])
    assert e.pin.synthetic is True and e.pin.dims == a.shape[1]


def test_exact_top_ties_keep_order() -> None:
    m = np.array([[1, 0], [0, 1], [1, 0], [0.6, 0.8]], dtype=np.float32)
    q = np.array([1, 0], dtype=np.float32)
    got = exact_top(q, m, 3)
    assert [r for r, _ in got] == [0, 2, 3]
    assert exact_top(q, m[:0], 3) == []


def test_rrf_fuses_ranks_with_explicit_ties_and_missing_channels() -> None:
    order = {"a": 0, "b": 1, "c": 2, "d": 3}
    got = reciprocal_rank_fusion({"lexical": ["c", "a"], "semantic": ["a", "d"]}, order, k=60)
    assert [x for x, _ in got] == ["a", "c", "d"]
    assert got[0][1] == pytest.approx(1 / 62 + 1 / 61)
    # Equal scores: the better best rank, then evidence order.
    tie = reciprocal_rank_fusion({"lexical": ["b"], "semantic": ["a"]}, order)
    assert [x for x, _ in tie] == ["a", "b"]
    only = reciprocal_rank_fusion({"lexical": [], "semantic": ["d"]}, order)
    assert [x for x, _ in only] == ["d"] and only[0][1] == pytest.approx(1 / 61)


@pytest.mark.parametrize(
    ("query", "literal"),
    [
        ('"lantern pier gate"', True),
        ("text:skerrin", True),
        ("KX-4471", True),
        ("4471 2290", True),
        ("lantern pier", False),
        ("berth 7 maintenance", False),
        ("...", False),
    ],
)
def test_literal_identifier_routing(query: str, literal: bool) -> None:
    assert is_literal_identifier(query) is literal


def _chunk(**over: object) -> dict[str, object]:
    base: dict[str, object] = {
        "chunk_id": "a" * 32,
        "chunker_revision": "text-chunker-v1",
        "ref": {
            "case_id": "c" * 32,
            "file_id": "E1",
            "file_sha256": "0" * 64,
            "parse_revision": "b" * 32,
            "locator": {"kind": "message", "row_index": 0},
        },
        "artifact_id": "d" * 32,
        "source_type": "message",
        "field": "text",
        "match_source": "original:text",
        "view_sha256": "1" * 64,
        "start": 0,
        "end": 5,
        "unit_length": 5,
        "window_index": 0,
        "n_windows": 1,
        "extraction": "original",
    }
    base.update(over)
    return base


def test_text_chunk_record_is_checked() -> None:
    c = TextChunk.model_validate(_chunk())
    assert c.record_version == "text-chunk-v1" and c.language is None
    for bad in ({"end": 6}, {"start": 5}, {"window_index": 1}, {"source_type": "ocr"}):
        with pytest.raises(ValidationError):
            TextChunk.model_validate(_chunk(**bad))


# -- SR01 fixtures ----------------------------------------------------------------------------


def test_split_assignment_follows_the_protocol() -> None:
    ids = fx.family_ids()
    splits = fx.assign_splits(list(reversed(ids)))
    assert splits == fx.assign_splits(ids)
    dev = sorted(ids, key=fx.split_key)[:12]
    assert sorted(f for f, s in splits.items() if s == "development") == sorted(dev)
    assert sum(s == "evaluation" for s in splits.values()) == 24
    with pytest.raises(ValueError):
        fx.assign_splits(ids[:35])
    with pytest.raises(ValueError):
        fx.assign_splits([*ids[:35], ids[0]])


def test_development_fixtures_validate_and_keep_truth_apart() -> None:
    splits, dev, manifest = fx.build_development()
    assert len(dev) == 12 and all(splits[f.runtime["family_id"]] == "development" for f in dev)
    assert all(row["n_units"] >= 1000 and row["n_queries"] == 8 for row in manifest["development"])
    one = dev[0]
    again = fx.make_family(one.runtime["family_id"], "development")
    assert again == one  # deterministic
    for q in one.runtime["queries"]:
        assert set(q) == {"query_id", "text"}
    restricted = one.evaluator["restricted_target"]["unit_ids"]
    assert all(u["restricted"] for u in one.runtime["units"] if u["unit_id"] in restricted)


@pytest.mark.parametrize("break_it", ["leak", "slot", "restricted", "partition", "dup"])
def test_validation_refuses_broken_fixtures(break_it: str) -> None:
    f = fx.make_family(fx.family_ids()[0], "development")
    rt, ev = copy.deepcopy(f.runtime), copy.deepcopy(f.evaluator)
    if break_it == "leak":
        rt["queries"][0]["slot"] = "absent_target"
    elif break_it == "slot":
        k = next(iter(ev["slots"]))
        ev["slots"][k] = "paraphrase_a" if ev["slots"][k] != "paraphrase_a" else "multilingual"
    elif break_it == "restricted":
        rid = ev["restricted_target"]["unit_ids"][0]
        q = next(q for q, s in ev["slots"].items() if s == "multilingual")
        ev["qrels"].append({"query_id": q, "unit_id": rid, "grade": 1})
    elif break_it == "partition":
        rt["split"] = "evaluation"
    elif break_it == "dup":
        rt["units"][1]["unit_id"] = rt["units"][0]["unit_id"]
    if break_it != "partition":
        ev["runtime_sha256"] = fx.canonical_sha256(rt)
    with pytest.raises(ValueError):
        fx.validate(fx.FamilyFixture(rt, ev), "development")


def test_metric_credit_deduplicates_canonical_units() -> None:
    assert fx.credit_units(["u1", "u2", "u1", "u3", "u2"]) == ["u1", "u2", "u3"]
