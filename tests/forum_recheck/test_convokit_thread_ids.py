"""ConvoKit thread IDs from `root` and fresh-population exclusions (forum re-check).

Synthetic files only: random made-up words, written to tmp_path. The local ConvoKit release
names the thread `root` and has no `conversation_id` (docs/notes/convokit-thread-ids.md).
"""

from __future__ import annotations

import json
import random
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from textstyle_eval.datasets.audit import AuditConfig
from textstyle_eval.datasets.build import make_adapter
from textstyle_eval.datasets.convokit_subreddit import AuthorExclusion, ConvoKitSubredditAdapter

_SYL = ["ka", "lo", "mi", "ne", "su", "ta", "ri", "vo", "ze", "pa", "qu", "fi", "do", "ge"]
T0 = int(datetime(2016, 3, 1, tzinfo=UTC).timestamp())
PAIRS = {"messages_per_side": [5], "questioned_sizes": [3]}
CFG = {"split_fractions": {"train": 0.5, "val": 0.25, "test": 0.25}, "pairs": PAIRS}


def _text(rng: random.Random) -> str:
    return " ".join(
        "".join(rng.choices(_SYL, k=rng.randint(1, 3))) for _ in range(rng.randint(8, 16))
    )


def _write(root: Path, sub: str, rows: list[dict[str, Any]]) -> None:
    d = root / f"subreddit-{sub}"
    d.mkdir(parents=True, exist_ok=True)
    with (d / "utterances.jsonl").open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")


def _rows(sub: str, n_authors: int = 16, per_author: int = 24, n_threads: int = 6) -> list[Any]:
    """Old-release field names: `user` and `root`, no `conversation_id`."""
    rng = random.Random(sub)
    return [
        {
            "id": f"{sub}_u{a:02d}_{i:03d}",
            "user": f"user{a:02d}",
            "root": f"{sub}_r{(a + i) % n_threads}",
            "reply_to": None,
            "timestamp": T0 + a * 1000 + i,
            "text": _text(rng),
        }
        for a in range(n_authors)
        for i in range(per_author)
    ]


def _adapter(root: Path, subs: list[str], **kw: Any) -> ConvoKitSubredditAdapter:
    return ConvoKitSubredditAdapter(root, subs, audit_config=AuditConfig(min_messages=10), **kw)


def test_root_fallback_and_default(tmp_path: Path) -> None:
    rows = _rows("pets", n_authors=2, per_author=3)
    rows[0]["conversation_id"] = "explicit"
    _write(tmp_path, "pets", rows)
    legacy = {m.message_id: m.conversation_id for m in _adapter(tmp_path, ["pets"]).iter_messages()}
    fixed = {
        m.message_id: m.conversation_id
        for m in _adapter(tmp_path, ["pets"], thread_ids="conversation_id_or_root").iter_messages()
    }
    first = rows[0]["id"]
    # default is the original behaviour: only conversation_id, so root-only rows get None
    assert legacy[first] == "explicit"
    assert all(v is None for k, v in legacy.items() if k != first)
    # the fix prefers conversation_id and falls back to root
    assert fixed[first] == "explicit"
    assert all(fixed[r["id"]] == r["root"] for r in rows[1:])


def test_bad_thread_mode_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="thread_ids"):
        _adapter(tmp_path, ["pets"], thread_ids="root")


def test_splits_unchanged_and_sampler_uses_threads(tmp_path: Path) -> None:
    _write(tmp_path, "pets", _rows("pets"))
    _write(tmp_path, "cars", _rows("cars"))
    builds = {}
    for mode in ("conversation_id", "conversation_id_or_root"):
        ad = _adapter(tmp_path, ["pets", "cars"], thread_ids=mode)
        ad.build_corpora(CFG, seed=13)
        builds[mode] = ad.build_result
    old, new = builds["conversation_id"], builds["conversation_id_or_root"]
    # authors are assigned before pairing and never read threads
    assert old.split_manifest.authors == new.split_manifest.authors
    assert old.split_manifest.manifest_hash == new.split_manifest.manifest_hash

    def strata(b: Any) -> set[str]:
        return {r.stratum for r in b.pair_manifest.pairs}

    assert "negative_same_conversation" not in strata(old)
    assert "negative_same_conversation" in strata(new)
    conv = {m.message_id: m.conversation_id for m in new.messages}
    threads: dict[str, set[str | None]] = {}
    for m in new.messages:
        threads.setdefault(m.author_id, set()).add(m.conversation_id)
    for r in new.pair_manifest.pairs:
        if r.stratum == "negative_same_conversation":
            both = threads[r.author_a] & threads[r.author_b]
            assert {conv[i] for i in (*r.message_ids_a, *r.message_ids_b)} <= both
    # positives: side B avoids side A's threads whenever the author has enough other messages
    pos = [r for r in new.pair_manifest.pairs if r.label == 1 and r.questioned_size is None]
    shared = sum(
        bool({conv[i] for i in r.message_ids_a} & {conv[i] for i in r.message_ids_b}) for r in pos
    )
    assert pos and shared < len(pos)


def test_exclusion_drops_later_and_other_subreddit_accounts(tmp_path: Path) -> None:
    rows = _rows("pets", n_authors=4, per_author=12)
    later = int(datetime(2017, 2, 1, tzinfo=UTC).timestamp())
    _write(tmp_path, "pets", rows)
    _write(tmp_path, "pets2017", [{**rows[0], "id": "x1", "timestamp": later}])  # user00
    _write(tmp_path, "chess", [{**rows[0], "id": "x2", "user": "user01", "timestamp": T0 - 10**8}])
    ex = AuthorExclusion(
        active_from=datetime(2017, 1, 1, tzinfo=UTC),
        scan=("pets", "pets2017"),
        any_time_in=("chess",),
    )
    ad = _adapter(tmp_path, ["pets"], exclude_authors=ex)
    assert ad.excluded_speakers() == {"user00", "user01"}
    kept = {m.author_id for m in ad.iter_messages()}
    assert kept == {"user02", "user03"}
    assert any("excluded accounts" in w for w in ad._read_warnings)


def test_exclusion_rule_validation() -> None:
    with pytest.raises(ValueError, match="go together"):
        AuthorExclusion(active_from=datetime(2017, 1, 1, tzinfo=UTC))
    with pytest.raises(ValueError, match="any_time_in"):
        AuthorExclusion()


def test_make_adapter_reads_new_keys(tmp_path: Path) -> None:
    cfg = {
        "dataset": "convokit_subreddit",
        "source": str(tmp_path),
        "subreddits": ["pets"],
        "source_rights_decision_id": "test-ok",
        "dataset_version": "synthetic+adapter-2",
        "seed": 1,
        "thread_ids": "conversation_id_or_root",
        "exclude_authors": {
            "active_from": "2017-01-01",
            "scan": ["pets"],
            "any_time_in": ["chess"],
        },
    }
    ad = make_adapter(cfg, tmp_path)
    assert isinstance(ad, ConvoKitSubredditAdapter)
    assert ad.thread_ids == "conversation_id_or_root"
    assert ad.exclude_authors == AuthorExclusion(
        active_from=datetime(2017, 1, 1, tzinfo=UTC), scan=("pets",), any_time_in=("chess",)
    )
    legacy = make_adapter({k: v for k, v in cfg.items() if k != "thread_ids"}, tmp_path)
    assert isinstance(legacy, ConvoKitSubredditAdapter)
    assert legacy.thread_ids == "conversation_id"
