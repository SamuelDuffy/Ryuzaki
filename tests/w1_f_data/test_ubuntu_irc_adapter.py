"""Ubuntu IRC adapter on a synthetic log (no real chat text in tests)."""

from __future__ import annotations

import bz2
from collections import Counter
from pathlib import Path

from textstyle_eval.datasets.ubuntu_irc import (
    ARCHIVE,
    UbuntuIrcAdapter,
    clean_text,
    norm_nick,
)


def _write(root: Path, convs: list[list[tuple[str, str]]], day: str = "2010-01-02") -> Path:
    lines: list[str] = []
    for conv in convs:
        for i, (nick, text) in enumerate(conv):
            lines.append(f"{day}-ubuntu.txt:[10:{i % 60:02d}] <{nick}> {text}")
        lines.append("")
    with bz2.open(root / ARCHIVE, "wt", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return root


def test_norm_nick_merges_common_variants() -> None:
    assert norm_nick("Alpha") == norm_nick("alpha_") == norm_nick("alpha|away") == "alpha"
    assert norm_nick("beta^`") == "beta"


def test_clean_text_strips_addressee_and_masks_active_nicks() -> None:
    day = {"alpha", "gamma"}
    assert clean_text("gamma: try the other option please", day) == "try the other option please"
    assert clean_text("ask gamma about the driver", day) == "ask @user about the driver"
    assert clean_text("delta: not active today", day) == "delta: not active today"


def test_reader_filters_bots_commands_and_low_volume_nicks(tmp_path: Path) -> None:
    words = "quick brown words make a usable chat line here"
    convs = [[("alpha", f"{words} {i}"), ("gamma_", f"alpha: {words} reply {i}")] for i in range(6)]
    convs.append([("ubottu", "factoid text from a bot"), ("alpha", "!info thing")])
    convs.append([("rare", "only one line from this nick")])
    convs.append([("alpha", "$ ls -la /usr/lib/x86_64/ 1234567890 /// ###")])
    ad = UbuntuIrcAdapter(_write(tmp_path, convs), min_author_messages=5, max_messages_per_author=4)
    msgs = list(ad._read_raw())
    by = Counter(m.author_id for m in msgs)
    assert set(by) == {"alpha", "gamma"}  # bot, low-volume nick removed; gamma_ merged
    assert by["alpha"] == 4 and by["gamma"] == 4  # capped at max_messages_per_author
    assert all(not m.text.startswith("!") and "ubottu" not in m.text for m in msgs)
    assert all(not m.text.startswith("alpha:") for m in msgs)  # addressee stripped
    assert len({m.message_id for m in msgs}) == len(msgs)
    conv_of = {m.conversation_id for m in msgs if m.author_id == "alpha"}
    assert conv_of & {m.conversation_id for m in msgs if m.author_id == "gamma"}
    assert all(w.startswith(("2 nick", "skipped")) for w in ad._read_warnings)


def test_below_bound_selects_only_never_eligible_nicks(tmp_path: Path) -> None:
    words = "quick brown words make a usable chat line here"
    convs = [[("alpha", f"{words} {i}")] for i in range(8)]  # 8 lines
    convs += [[("beta", f"{words} b{i}")] for i in range(5)]  # 5 lines
    root = _write(tmp_path, convs)
    main = UbuntuIrcAdapter(root, min_author_messages=8, max_messages_per_author=100)
    fresh = UbuntuIrcAdapter(
        root, min_author_messages=4, max_messages_per_author=100, below_author_messages=8
    )
    assert {m.author_id for m in main._read_raw()} == {"alpha"}
    assert {m.author_id for m in fresh._read_raw()} == {"beta"}  # disjoint from the main build
