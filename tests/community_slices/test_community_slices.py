"""Community slices (backlog community-homogeneity step 1): run guard, cell assignment and the
per-cell / contrast metrics. Synthetic IDs and scores only (no text)."""

from __future__ import annotations

import gzip
import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load() -> ModuleType:
    path = ROOT / "scripts" / "community_slices.py"
    spec = importlib.util.spec_from_file_location("community_slices", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["community_slices"] = mod
    spec.loader.exec_module(mod)
    return mod


CS = _load()
F = frozenset


def _run_dir(tmp_path: Path, split: str) -> Path:
    d = tmp_path / f"run_{split}"
    d.mkdir()
    (d / "config.json").write_text(json.dumps({"eval_split": split}))
    return d


def test_refuses_test_and_unknown_runs(tmp_path: Path) -> None:
    with pytest.raises(CS.RefusedRunError):
        CS.check_validation_run(_run_dir(tmp_path, "test"))
    empty = tmp_path / "no_config"
    empty.mkdir()
    with pytest.raises(CS.RefusedRunError):
        CS.check_validation_run(empty)
    val = _run_dir(tmp_path, "val")
    assert CS.check_validation_run(val)["eval_split"] == "val"
    with pytest.raises(CS.RefusedRunError):
        CS.check_validation_run(val, pd.DataFrame({"split": ["val", "test"]}))


def test_classify_cells() -> None:
    assert CS.classify(F({"dev@p"}), F({"dev@p"}), F({"p"}), F({"p"})) == CS.SAME
    assert CS.classify(F({"dev@p"}), F({"user@p"}), F({"p"}), F({"p"})) == CS.OTHER_SAME_TOPIC
    assert CS.classify(F({"dev@p"}), F({"dev@q"}), F({"p"}), F({"q"})) == CS.OTHER_OTHER_TOPIC
    # a side mixing two communities is never "same community"
    assert CS.classify(F({"dev@p", "user@p"}), F({"dev@p"}), F({"p"}), F({"p"})) == CS.MIXED
    assert CS.classify(F(), F({"dev@p"}), F(), F({"p"})) == CS.MIXED


def test_cells_from_manifest_uses_each_message() -> None:
    comm = {"m1": "dev@p", "m2": "dev@p", "m3": "user@p", "m4": "dev@p", "m5": "dev@q"}
    thread = {"m1": "t1", "m2": "t2", "m3": "t3", "m4": "t1", "m5": "t9"}
    pairs = [
        {
            "pair_id": "a",
            "split": "val",
            "label": 0,
            "message_ids_a": ["m1"],
            "message_ids_b": ["m4"],
        },
        {
            "pair_id": "b",
            "split": "val",
            "label": 0,
            "message_ids_a": ["m2"],
            "message_ids_b": ["m3"],
        },
        {
            "pair_id": "c",
            "split": "val",
            "label": 0,
            "message_ids_a": ["m1"],
            "message_ids_b": ["m5"],
        },
        {
            "pair_id": "d",
            "split": "val",
            "label": 0,
            "message_ids_a": ["m1"],
            "message_ids_b": ["mX"],
        },
        {
            "pair_id": "e",
            "split": "test",
            "label": 0,
            "message_ids_a": ["m1"],
            "message_ids_b": ["m4"],
        },
        {
            "pair_id": "f",
            "split": "val",
            "label": 1,
            "message_ids_a": ["m1"],
            "message_ids_b": ["m2"],
        },
    ]
    out = CS.cells_from_manifest(
        pairs,
        comm.get,
        lambda m: CS.asf_project(comm[m]) if m in comm else None,
        thread.get,
    ).set_index("pair_id")
    assert list(out.index) == ["a", "b", "c", "d"]  # val negatives only
    assert out.loc["a", "cell"] == CS.SAME and bool(out.loc["a", "shared_thread"])
    assert out.loc["b", "cell"] == CS.OTHER_SAME_TOPIC
    assert out.loc["c", "cell"] == CS.OTHER_OTHER_TOPIC
    assert out.loc["d", "cell"] == CS.MIXED  # unknown message -> not classified


def test_asf_message_lists_matches_adapter_hash(tmp_path: Path) -> None:
    f = tmp_path / "dev@p.apache.org-0123abcd.jsonl.gz"
    with gzip.open(f, "wt", encoding="utf-8") as fh:
        fh.write(json.dumps({"skipped": 0}) + "\n")
        fh.write(json.dumps({"index": 0, "mid": "<x@y>", "conv": "c1", "text": "synthetic"}) + "\n")
        fh.write(json.dumps({"index": 7, "mid": None, "conv": None, "text": "synthetic"}) + "\n")
    out = CS.asf_message_lists(tmp_path)
    h = "asf:" + hashlib.sha256(b"dev@p.apache.org:<x@y>").hexdigest()[:16]
    h2 = "asf:" + hashlib.sha256(b"dev@p.apache.org:7").hexdigest()[:16]
    assert out[h] == ("dev@p.apache.org", "asf:" + hashlib.sha256(b"c1").hexdigest()[:16])
    assert out[h2] == ("dev@p.apache.org", None)
    assert CS.asf_project("users@kafka.apache.org") == "kafka"


def _synthetic(n_authors: int = 60, n_small: int = 5) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Positives high; same-community negatives overlap positives; other negatives low.
    The other-topic cell has only n_small authors (insufficient)."""
    rng = np.random.default_rng(1)
    authors = [f"a{i:03d}" for i in range(n_authors)]
    rows, cells = [], []
    n = 0

    def add(a: str, b: str, label: int, score: float, cell: str | None) -> None:
        nonlocal n
        pid = f"p{n:05d}"
        n += 1
        rows.append(
            {
                "comparator": "E2",
                "pair_id": pid,
                "split": "val",
                "messages_per_side": 10,
                "label": label,
                "author_a": a,
                "author_b": b,
                "raw_score": score,
                "score_semantics": "uncalibrated_similarity",
            }
        )
        if cell is not None:
            cells.append({"pair_id": pid, "cell": cell, "shared_thread": False})

    for i, a in enumerate(authors):
        add(a, a, 1, 0.9 + rng.normal(0, 0.03), None)
        add(a, authors[(i + 1) % n_authors], 0, 0.85 + rng.normal(0, 0.05), CS.SAME)
        add(a, authors[(i + 2) % n_authors], 0, 0.5 + rng.normal(0, 0.05), CS.OTHER_SAME_TOPIC)
    for i in range(n_small):
        add(authors[i], authors[i + 1], 0, 0.5, CS.OTHER_OTHER_TOPIC)
    return pd.DataFrame(rows), pd.DataFrame(cells)


def test_same_community_harder_detected_with_ci() -> None:
    preds, cells = _synthetic()
    res = CS.analyse_predictions(preds, cells, n_resamples=200, seed=0)
    s = res["E2"]["settings"]["k10"]
    assert s["n_distinct_authors"] == 60 and s["n_positive_authors"] == 60
    same, other = s["cells"][CS.SAME], s["cells"][CS.OTHER_SAME_TOPIC]
    assert same["status"] == other["status"] == "ok"
    assert same["n_negative_authors"] == 60
    assert same["auc"]["value"] < other["auc"]["value"]
    assert same["fpr_at_val_threshold"]["value"] > other["fpr_at_val_threshold"]["value"]
    c = s["contrasts"][f"{CS.SAME}_minus_{CS.OTHER_SAME_TOPIC}"]
    assert c["status"] == "ok"
    d_auc = c["delta_auc"]
    assert d_auc["value"] < 0 and d_auc["ci95"] is not None and d_auc["ci95"][1] < 0
    d_fpr = c["delta_fpr_at_val_threshold"]
    assert d_fpr["value"] > 0 and d_fpr["ci95"][0] > 0
    # too few negative authors -> insufficient, no number
    small = s["cells"][CS.OTHER_OTHER_TOPIC]
    assert small["status"] == "insufficient" and "auc" not in small
    assert s["contrasts"][f"{CS.SAME}_minus_{CS.OTHER_OTHER_TOPIC}"]["status"] == "insufficient"


def test_distance_scores_are_negated() -> None:
    df = pd.DataFrame(
        {
            "raw_score": [1.0, 2.0],
            "score_semantics": ["uncalibrated_distance", "uncalibrated_similarity"],
        }
    )
    assert list(CS.oriented_scores(df)) == [-1.0, 2.0]
