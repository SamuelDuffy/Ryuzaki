"""Adapters against synthetic files in the documented upstream formats."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from textstyle_core.schemas import DatasetAdapter, DatasetManifest
from textstyle_eval.datasets import AuditConfig
from textstyle_eval.datasets.build import build, make_adapter
from textstyle_eval.datasets.convokit_subreddit import ConvoKitSubredditAdapter
from textstyle_eval.datasets.style_embedding_data import StyleEmbeddingDataAdapter
from textstyle_eval.datasets.synthetic_fixture import SyntheticFixtureAdapter

REPO = Path(__file__).parents[2]
FIXTURE = REPO / "tests" / "fixtures" / "synthetic_only" / "messages.jsonl"
SAMPLES = Path(__file__).parent / "samples"
SYNTH_CONFIG = REPO / "packages/eval/textstyle_eval/datasets/configs/synthetic_fixture.yaml"
BUILD_CFG = {"pairs": {"messages_per_side": [3]}}


def _check_build(adapter: DatasetAdapter) -> DatasetManifest:
    index = adapter.build_corpora(BUILD_CFG, seed=4)
    manifest = adapter.emit_manifest()
    assert sum(manifest.pairs_per_split.values()) > 0
    for split, corpora in index.corpora.items():
        assert len(corpora) == 2 * manifest.pairs_per_split[split]
        assert all(m.split == split for c in corpora for m in c.messages)
    # Split authors are disjoint and match the manifest counts.
    per_split = {
        s: {m.author_id for m in adapter.iter_messages(s)} for s in ("train", "val", "test")
    }
    assert not per_split["train"] & per_split["val"]
    assert not per_split["train"] & per_split["test"]
    assert not per_split["val"] & per_split["test"]
    assert {s: len(a) for s, a in per_split.items()} == manifest.authors_per_split
    return manifest


def test_synthetic_fixture_adapter() -> None:
    adapter = SyntheticFixtureAdapter(FIXTURE)
    assert isinstance(adapter, DatasetAdapter)
    audit = adapter.inspect_source()
    assert audit.n_messages == 1920 and audit.n_authors == 40
    assert len(adapter.enumerate_authors()) == 40
    with pytest.raises(RuntimeError):
        adapter.emit_manifest()
    _check_build(adapter)


def test_convokit_sample_edge_cases() -> None:
    adapter = ConvoKitSubredditAdapter(
        SAMPLES / "convokit", ["synthpets"], audit_config=AuditConfig(min_messages=1)
    )
    raw = list(adapter.iter_messages())
    ids = [m.message_id for m in raw]
    assert ids == [
        "p1",
        "c1",
        "c2",
        "c3",
        "c4",
        "c5",
        "c7",
    ]  # repeated c2 and speakerless c6 skipped
    assert raw[2].author_id == "zorvak_lun" and raw[2].timestamp_utc is not None
    assert all(m.topic == "synthpets" and m.platform == "reddit" for m in raw)
    audit = adapter.inspect_source()
    assert audit.n_bot_or_deleted_authors == 3  # [deleted], AutoModerator, remind_bot
    assert any("repeated utterance IDs" in w for w in audit.warnings)
    assert any("missing id/speaker/text" in w for w in audit.warnings)
    authors = {a.author_id: a.n_messages for a in adapter.enumerate_authors()}
    assert authors == {"melo_quint": 1, "zorvak_lun": 1}  # empty post and [removed] dropped


def test_convokit_missing_subreddit(tmp_path: Path) -> None:
    adapter = ConvoKitSubredditAdapter(tmp_path, ["nope"])
    with pytest.raises(FileNotFoundError, match="nope"):
        adapter.inspect_source()


def test_convokit_end_to_end(convokit_root: Callable[..., Path]) -> None:
    root = convokit_root()
    adapter = ConvoKitSubredditAdapter(
        root, ["synthA", "synthB", "synthC"], audit_config=AuditConfig(min_messages=10)
    )
    assert isinstance(adapter, DatasetAdapter)
    assert adapter.inspect_source().n_authors == 10
    manifest = _check_build(adapter)
    assert sum(manifest.authors_per_split.values()) == 10


def test_style_embedding_sample() -> None:
    adapter = StyleEmbeddingDataAdapter(
        [SAMPLES / "style_embedding_data" / "train-2__sample.tsv"],
        audit_config=AuditConfig(min_messages=1),
    )
    raw = list(adapter.iter_messages())
    assert sorted(m.message_id for m in raw) == ["s1", "s2", "s3", "s4", "s5"]
    assert {m.topic for m in raw} == {"synthkites"}
    assert {m.author_id for m in raw} == {"quill_amar", "tavo_rendi"}


def test_style_embedding_missing_columns(tmp_path: Path) -> None:
    bad = tmp_path / "train-1.tsv"
    bad.write_text("Anchor (A)\tID A\nx\ty\n")
    with pytest.raises(ValueError, match="missing columns"):
        list(StyleEmbeddingDataAdapter([bad]).iter_messages())


def test_style_embedding_end_to_end(sed_dir: Path) -> None:
    files = sorted(sed_dir.glob("*.tsv"))
    adapter = StyleEmbeddingDataAdapter(files, audit_config=AuditConfig(min_messages=10))
    audit = adapter.inspect_source()
    assert audit.n_authors == 12
    assert not any("published upstream split" in w for w in audit.warnings)
    manifest = _check_build(adapter)
    assert sum(manifest.authors_per_split.values()) == 12


def test_style_embedding_flags_authors_across_published_splits(sed_dir: Path) -> None:
    dev = next(sed_dir.glob("dev-*.tsv"))
    train = next(sed_dir.glob("train-*.tsv"))
    lines = dev.read_text().splitlines()
    # Re-label one dev row's U2 author as a train author: cross-split author upstream.
    cells = lines[1].split("\t")
    cells[9] = "user00"
    dev.write_text("\n".join([lines[0], "\t".join(cells), *lines[2:]]) + "\n")
    audit = StyleEmbeddingDataAdapter([train, dev]).inspect_source()
    assert any(
        w == "1 authors appear in more than one published upstream split" for w in audit.warnings
    )


def test_gated_datasets_need_rights_decision(tmp_path: Path) -> None:
    cfg = {"dataset": "convokit_subreddit", "source": "x", "subreddits": ["a"], "seed": 1}
    with pytest.raises(PermissionError):
        make_adapter(cfg, tmp_path)
    with pytest.raises(PermissionError):
        make_adapter({**cfg, "dataset": "style_embedding_data"}, tmp_path)


def test_synthetic_manifest_build_is_reproducible(tmp_path: Path) -> None:
    p1 = build(SYNTH_CONFIG, tmp_path / "a", REPO)
    p2 = build(SYNTH_CONFIG, tmp_path / "b", REPO)
    for kind in p1:
        assert p1[kind].read_bytes() == p2[kind].read_bytes(), kind
    manifest = DatasetManifest.model_validate_json(p1["dataset_manifest"].read_text())
    pairs = json.loads(p1["pair_manifest"].read_text())
    assert manifest.pair_manifest_hash == pairs["manifest_hash"]
    assert sum(manifest.pairs_per_split.values()) == len(pairs["pairs"])
    assert manifest.split_manifest_hash == pairs["split_manifest_hash"]
    # Committed-text guard: no fixture message text in any written file.
    texts = [json.loads(line)["text"] for line in FIXTURE.read_text().splitlines()]
    long_texts = [t for t in texts if len(t) > 25]
    for path in p1.values():
        body = path.read_text()
        assert not any(t in body for t in long_texts), path.name


def test_convokit_date_range_filters_while_streaming(convokit_root: Callable[..., Path]) -> None:
    from datetime import UTC, datetime

    from textstyle_eval.datasets.build import _utc, make_adapter

    root = convokit_root()
    # synthA timestamps start 2017-07-14T02:40Z; synthB/C start a day or more later.
    adapter = ConvoKitSubredditAdapter(
        root,
        ["synthA", "synthB", "synthC"],
        audit_config=AuditConfig(min_messages=10),
        date_to=datetime(2017, 7, 15, tzinfo=UTC),
    )
    msgs = list(adapter._read_raw())
    assert msgs and {m.topic for m in msgs} == {"synthA"}
    assert any("outside the configured date range" in w for w in adapter._read_warnings)
    with pytest.raises(ValueError, match="before"):
        ConvoKitSubredditAdapter(
            root,
            ["synthA"],
            date_from=datetime(2018, 1, 1, tzinfo=UTC),
            date_to=datetime(2017, 1, 1, tzinfo=UTC),
        )
    assert _utc("2018-01-01") == datetime(2018, 1, 1, tzinfo=UTC)
    cfg = {
        "dataset": "convokit_subreddit",
        "source": str(root),
        "subreddits": ["synthA", "synthB"],
        "source_rights_decision_id": "test-ok",
        "date_range": {"to": "2017-07-15"},
    }
    built = make_adapter(cfg, Path("/"))
    assert isinstance(built, ConvoKitSubredditAdapter)
    assert built.date_to == datetime(2017, 7, 15, tzinfo=UTC)
