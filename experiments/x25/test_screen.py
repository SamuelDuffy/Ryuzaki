import pandas as pd
from textstyle_core.schemas import Message
from textstyle_eval.datasets.audit import AuditConfig

from experiments.x25 import expand
from experiments.x25.prepare_calibration import remove_reference_duplicates
from experiments.x25.screen import author_fold, primary_cell, routes_for


def test_route_requires_coverage_gain_and_no_large_fold_loss():
    config = {
        "minimum_valid_folds_per_genre": 2,
        "minimum_mean_tpr_gain": 0.01,
        "maximum_fold_tpr_loss": 0.05,
    }

    def route(values):
        folds = [{"forum": {"luar": {"tpr": 0.75}, "head": {"tpr": value}}} for value in values]
        return routes_for("head", folds, ["forum"], config)["forum"]["use_candidate"]

    assert route([None, 0.78, 0.80])
    assert route([0.70, 0.81, 0.80])
    assert not route([None, None, 0.90])
    assert not route([0.67, 0.90, 0.90])
    assert not route([0.75, 0.75, 0.76])


def test_primary_cell_preserves_only_its_hard_negative_stratum():
    rows = pd.DataFrame(
        [
            ("forum", 25, 5, 1, "positive_cross_topic"),
            ("forum", 25, 5, 0, "negative_same_topic"),
            ("forum", 25, 5, 0, "negative_random"),
            ("forum", 25, 25, 0, "negative_same_topic"),
        ],
        columns=["genre", "known", "questioned", "label", "stratum"],
    )
    protocol = {
        "primary_cells": {"forum": [25, 5]},
        "negative_strata": {"forum": "negative_same_topic"},
    }
    assert list(primary_cell(rows, "forum", protocol).index) == [0, 1]


def test_recombination_keeps_fold_and_source_topic(monkeypatch):
    monkeypatch.setattr(expand, "half", lambda genre, name: 0)
    topics = {
        "aa": "coffee",
        "ab": "coffee",
        "ba": "coffee",
        "bb": "coffee",
        "ca": "chess",
        "cb": "chess",
        "da": "coffee",
        "db": "coffee",
    }
    monkeypatch.setattr(expand, "forum_topics", lambda ids: topics)
    texts = {key: f"unique token {key}" for key in topics}
    pairs = [
        {
            "pair_id": author,
            "author_a": author,
            "author_b": author,
            "label": 1,
            "ids_a": [f"{author}a"],
            "ids_b": [f"{author}b"],
        }
        for author in "abcd"
    ]

    def fold(name):
        return int(name.endswith("/d"))

    generated = expand.recombine("forum", {"pairs": pairs, "messages": texts}, fold)
    assert {(p["author_a"], p["author_b"]) for p in generated} == {("a", "b"), ("b", "a")}
    assert all(p["stratum"] == "negative_same_topic" for p in generated)
    assert author_fold("item", 3) in range(3)


def test_reference_duplicate_filter_keeps_reference_precedence():
    reference = [
        Message(
            message_id="z",
            author_id="a",
            platform="reddit",
            text="A full sentence with unique terms",
        )
    ]
    candidates = [
        Message(
            message_id="x",
            author_id="b",
            platform="reddit",
            text="a full sentence with unique terms",
        ),
        Message(
            message_id="y", author_id="c", platform="reddit", text="some unrelated other examples"
        ),
    ]
    kept, removed = remove_reference_duplicates(reference, candidates, AuditConfig())
    assert removed == 1
    assert [message.message_id for message in kept] == ["y"]
