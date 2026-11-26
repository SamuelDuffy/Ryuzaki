"""Riddell-Juola adversarial adapter on a synthetic corpus (no real essay text in tests)."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import numpy as np
import pytest
from textstyle_eval.datasets.build import make_adapter
from textstyle_eval.datasets.rj_adversarial import RjAdversarialAdapter, chunk_text

WORDS = ("tok",)  # every synthetic word starts with this


def _text(seed: int, n_sent: int) -> str:
    rng = np.random.default_rng(seed)
    sents = [
        " ".join(f"tok{int(v)}" for v in rng.integers(0, 50_000, size=6 + i % 5)) + "."
        for i in range(n_sent)
    ]
    return " ".join(sents[: n_sent // 2]) + "\n\n" + " ".join(sents[n_sent // 2 :])


def _corpus(root: Path) -> Path:
    c = root / "corpus"
    rows = ["id,gender,age,duration,date,plagiarism_detected,notes"]
    tasks = {"a01": "control", "a02": "obfuscation", "a03": "imitation", "a04": "control"}
    for i, (a, task) in enumerate(tasks.items()):
        (c / a).mkdir(parents=True)
        for b in range(3):
            (c / a / f"{a}_{b:02d}.txt").write_text(_text(10 * i + b, 40))
        (c / f"attacks_{task}").mkdir(parents=True, exist_ok=True)
        (c / f"attacks_{task}" / f"{a}.txt").write_text(_text(100 + i, 40))
        rows.append(f"{a},m,18-34,00:20,2019-05-30,{'1' if a == 'a04' else ''},")
    (c / "attacks_imitation" / "e99.txt").write_text(_text(200, 40))  # essay-only participant
    (c / "attacks_special_english").mkdir()
    (c / "attacks_special_english" / "a01.txt").write_text(_text(300, 40))  # ignored task
    (root / "metadata.csv").write_text("\n".join(rows) + "\n")
    return root


def test_chunk_text_is_sentence_aligned_and_bounded() -> None:
    chunks = chunk_text("One two three. Four five!\n\nSix " + "w " * 30 + "end.", max_words=8)
    assert chunks[0] == "One two three. Four five!"
    assert all(len(ch.split()) <= 8 for ch in chunks)
    assert sum(len(ch.split()) for ch in chunks) == 5 + 32


def test_reader_tasks_topics_and_flagged_authors(tmp_path: Path) -> None:
    ad = RjAdversarialAdapter(_corpus(tmp_path))
    msgs = list(ad._read_raw())
    by = Counter((m.author_id, m.topic) for m in msgs)
    assert "a04" not in {m.author_id for m in msgs}  # plagiarism-flagged: dropped whole
    assert {t for _, t in by} == {"known", "essay:control", "essay:obfuscation", "essay:imitation"}
    assert ("e99", "essay:imitation") in by and ("e99", "known") not in by
    assert len({m.message_id for m in msgs}) == len(msgs)
    assert "plagiarism" in " ".join(ad._read_warnings)
    assert all(WORDS[0] not in w for w in ad._read_warnings)


def test_pairs_strata_and_fixed_samples(tmp_path: Path) -> None:
    cfg = {
        "dataset": "rj_adversarial",
        "source": str(_corpus(tmp_path)),
        "source_rights_decision_id": "ok",
        "audit": {"min_messages": 5},
    }
    ad = make_adapter(cfg, Path("/"))
    pair_cfg = {
        "split_fractions": {"train": 0.0, "val": 1.0, "test": 0.0},
        "pairs": {
            "messages_per_side": [12],
            "questioned_sizes": [3, 6],
            "strata": [
                "positive_control",
                "positive_obfuscation",
                "positive_imitation",
                "negative_control",
                "negative_obfuscation",
                "negative_imitation",
            ],
        },
    }
    ad.build_corpora(pair_cfg, seed=1)
    pm = ad.build_result.pair_manifest
    strata = Counter((p.questioned_size, p.stratum) for p in pm.pairs)
    # authors with known writing: a01 (control), a02 (obf), a03 (imit); essays: those + e99
    assert strata[(3, "positive_control")] == 1
    assert strata[(3, "positive_imitation")] == 1
    assert strata[(3, "negative_imitation")] == 3 + 2  # e99 vs all three, a03 vs two others
    assert strata[(6, "negative_control")] == 2
    for p in pm.pairs:
        assert p.split == "val" and p.questioned_size in (3, 6)
        assert p.topics_a == ("known",) and p.topics_b[0].startswith("essay:")
        assert (p.label == 1) == p.stratum.startswith("positive_")
    # one fixed known sample per author and k, reused across pairs
    known = {(p.author_a, p.message_ids_a) for p in pm.pairs}
    assert len(known) == len({p.author_a for p in pm.pairs})


def test_rj_is_gated(tmp_path: Path) -> None:
    cfg = {"dataset": "rj_adversarial", "source": str(_corpus(tmp_path))}
    with pytest.raises(PermissionError):
        make_adapter(cfg, Path("/"))


def test_backtranslation_tasks_are_opt_in(tmp_path: Path) -> None:
    root = _corpus(tmp_path)
    bt = root / "corpus" / "attacks_backtranslation_de"
    bt.mkdir()
    (bt / "a01.txt").write_text(_text(400, 40))  # machine back-translation of a01's control essay
    default_topics = {m.topic for m in RjAdversarialAdapter(root)._read_raw()}
    assert "essay:backtranslation_de" not in default_topics  # X8 behaviour unchanged
    ad = RjAdversarialAdapter(root, tasks=("control", "backtranslation_de"))
    by = Counter((m.author_id, m.topic) for m in ad._read_raw())
    assert ("a01", "essay:backtranslation_de") in by and ("a01", "essay:control") in by
    assert not any(t == "essay:obfuscation" for _, t in by)
    with pytest.raises(ValueError, match="unknown"):
        RjAdversarialAdapter(root, tasks=("special_english",))
