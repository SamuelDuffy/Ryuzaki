"""Million Authors Corpus adapter on a synthetic shard (no real Wikipedia text in tests)."""

from __future__ import annotations

import bz2
import json
from pathlib import Path

import pytest
from textstyle_eval.datasets.build import make_adapter
from textstyle_eval.datasets.million_authors import MillionAuthorsAdapter, clean_text


def _shard(root: Path, name: str = "s1.jsonl.bz2") -> Path:
    recs = [
        {
            "id": 1,
            "timestamp": "2020-01-01T00:00:00Z",
            "user": {"id": 7, "text": "Alice"},
            "page": {"id": 10, "namespace": 0},
            "new_text": ["article prose one", "more"],
            "deleted": False,
        },
        {
            "id": 2,
            "timestamp": "2020-01-02T00:00:00Z",
            "user": {"id": 7, "text": "Alice"},
            "page": {"id": 11, "namespace": 1},
            "new_text": "talk reply",
            "deleted": False,
        },
        {
            "id": 3,
            "timestamp": "2020-01-03T00:00:00Z",
            "user": {"id": 7, "text": "Alice"},
            "page": {"id": 12, "namespace": 3},
            "new_text": "user talk note",
            "deleted": False,
        },
        {
            "id": 4,
            "user": {"text": "1.2.3.4"},
            "page": {"id": 10, "namespace": 0},
            "new_text": "anon edit",
        },
        {
            "id": 5,
            "user": {"id": 9, "text": "CleanupBot"},
            "page": {"id": 10, "namespace": 0},
            "new_text": "bot edit",
        },
        {
            "id": 6,
            "user": {"id": 8, "text": "Bob"},
            "page": {"id": 13, "namespace": 2},
            "new_text": "user page",
        },
        {
            "id": 7,
            "user": {"id": 8, "text": "Bob"},
            "page": {"id": 10, "namespace": 0},
            "new_text": "deleted",
            "deleted": True,
        },
    ]
    en = root / "en"
    en.mkdir(parents=True, exist_ok=True)
    with bz2.open(en / name, "wt", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps(r) + "\n")
    return root


def test_mac_adapter_topics_and_exclusions(tmp_path: Path) -> None:
    ad = MillionAuthorsAdapter(_shard(tmp_path))
    msgs = list(ad._read_raw())
    assert [m.message_id for m in msgs] == ["wp:1", "wp:2", "wp:3"]
    assert [m.topic for m in msgs] == ["article", "talk", "talk"]
    assert msgs[0].text == "article prose one\nmore"
    assert {m.author_id for m in msgs} == {"wpuser:7"}
    assert all(m.platform == "wikipedia" and m.timestamp_utc for m in msgs)
    warn = " ".join(ad._read_warnings)
    for reason in ("anonymous_ip_edit", "deleted_or_bot", "other_namespace"):
        assert reason in warn


def test_shard_list_and_gate(tmp_path: Path) -> None:
    root = _shard(tmp_path)
    (root / "list.txt").write_text("prefix/en/s1.jsonl.bz2\n")
    assert len(MillionAuthorsAdapter(root, shard_list="list.txt").shards()) == 1
    (root / "bad.txt").write_text("prefix/en/missing.jsonl.bz2\n")
    with pytest.raises(FileNotFoundError):
        MillionAuthorsAdapter(root, shard_list="bad.txt").shards()
    cfg = {"dataset": "million_authors_corpus", "source": str(root)}
    with pytest.raises(PermissionError):
        make_adapter(cfg, Path("/"))
    cfg["source_rights_decision_id"] = "ok"
    assert isinstance(make_adapter(cfg, Path("/")), MillionAuthorsAdapter)


def test_deleted_flags_dict_and_title_conversations(tmp_path: Path) -> None:
    """Real MAC records carry `deleted` as a dict of flags; an all-false dict is NOT deleted.
    An article and its talk page share a title, so they share a conversation id."""
    flags = {"comment": False, "text": False, "user": False}
    recs = [
        {"id": 1, "user": {"id": 7, "text": "Alice"}, "deleted": flags,
         "page": {"id": 10, "title": "Kettle", "namespace": 0}, "new_text": ["prose"]},
        {"id": 2, "user": {"id": 7, "text": "Alice"}, "deleted": {**flags, "comment": True},
         "page": {"id": 99, "title": "Kettle", "namespace": 1}, "new_text": ["reply"]},
        {"id": 3, "user": {"id": 7, "text": "Alice"}, "deleted": {**flags, "text": True},
         "page": {"id": 10, "title": "Kettle", "namespace": 0}, "new_text": ["gone"]},
        {"id": 4, "user": {"id": 7, "text": "Alice"}, "deleted": flags,
         "page": {"id": 50, "title": "Kettle", "namespace": 3}, "new_text": ["note"]},
    ]  # fmt: skip
    en = tmp_path / "en"
    en.mkdir()
    with bz2.open(en / "s.jsonl.bz2", "wt", encoding="utf-8") as f:
        f.write("\n".join(json.dumps(r) for r in recs) + "\n")
    msgs = list(MillionAuthorsAdapter(tmp_path)._read_raw())
    assert [m.message_id for m in msgs] == ["wp:1", "wp:2", "wp:4"]
    assert msgs[0].conversation_id == msgs[1].conversation_id == "wptitle:Kettle"
    assert msgs[2].conversation_id == "wpusertalk:Kettle"


def test_clean_text_strips_signatures_and_own_name() -> None:
    raw = (
        ":::I agree with the merge.\n"
        "Some Editor (talk · contribs) 12:34, 5 May 2010 (UTC)\n"
        "::Fine by me.--Some_Editor (talk) 01:02, 6 May 2010 (UTC)\n"
        "Other Person 09:21, 22 March 2007 (UTC)"
    )
    out = clean_text(raw, "Some Editor")
    assert "Some" not in out and "(talk" not in out and "UTC" not in out and ":" not in out
    assert out.splitlines()[:2] == ["I agree with the merge.", "Fine by me."]
    assert "Other Person" in out  # other editors' names are not removed (documented limit)
    assert clean_text("The cat sat.", "cat") == "The cat sat."  # short names are kept
