"""Synthetic data builders for W1-F tests. All text here is random made-up words."""

from __future__ import annotations

import json
import random
from collections.abc import Callable
from pathlib import Path

import pytest
from textstyle_core.schemas import Message

FIXTURE_JSONL = Path(__file__).parents[1] / "fixtures" / "synthetic_only" / "messages.jsonl"
SAMPLES = Path(__file__).parent / "samples"

_SYLLABLES = ["ka", "lo", "mi", "ne", "su", "ta", "ri", "vo", "ze", "pa", "qu", "fi", "do", "ge"]


def fake_text(rng: random.Random, n_words: int) -> str:
    words = ["".join(rng.choices(_SYLLABLES, k=rng.randint(1, 3))) for _ in range(n_words)]
    return " ".join(words)


def make_messages(
    n_authors: int = 12,
    n_topics: int = 3,
    per_topic: int = 8,
    n_convs_per_topic: int = 4,
    seed: int = 0,
) -> list[Message]:
    rng = random.Random(seed)
    out: list[Message] = []
    for a in range(n_authors):
        for t in range(n_topics):
            for i in range(per_topic):
                out.append(
                    Message(
                        message_id=f"a{a:03d}_t{t}_m{i:03d}",
                        author_id=f"author{a:03d}",
                        conversation_id=f"t{t}_c{i % n_convs_per_topic}",
                        platform="synthetic",
                        text=fake_text(rng, rng.randint(6, 18)),
                        topic=f"topic{t}",
                    )
                )
    return out


@pytest.fixture
def messages() -> list[Message]:
    return make_messages()


@pytest.fixture
def message_factory() -> Callable[..., list[Message]]:
    return make_messages


def write_convokit_corpus(root: Path, subreddit: str, rows: list[dict[str, object]]) -> None:
    d = root / f"subreddit-{subreddit}"
    d.mkdir(parents=True, exist_ok=True)
    with (d / "utterances.jsonl").open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
    for name in ("speakers.json", "conversations.json", "corpus.json"):
        (d / name).write_text("{}")
    (d / "index.json").write_text("{}")


@pytest.fixture
def convokit_root(tmp_path: Path) -> Callable[..., Path]:
    """Write a ConvoKit-layout root with synthetic utterances for each subreddit."""

    def build(subreddits: tuple[str, ...] = ("synthA", "synthB", "synthC")) -> Path:
        rng = random.Random(7)
        root = tmp_path / "convokit"
        for s_i, sub in enumerate(subreddits):
            rows: list[dict[str, object]] = []
            for a in range(10):
                for i in range(12):
                    rows.append(
                        {
                            "id": f"{sub}_u{a:02d}_{i:03d}",
                            "speaker": f"user{a:02d}",
                            "conversation_id": f"{sub}_c{i % 4}",
                            "reply_to": None,
                            "timestamp": 1500000000 + s_i * 100000 + a * 1000 + i,
                            "text": fake_text(rng, rng.randint(6, 16)),
                            "meta": {"score": 1},
                        }
                    )
            write_convokit_corpus(root, sub, rows)
        return root

    return build


SED_HEADER = [
    "",
    "Anchor (A)",
    "Utterance 1 (U1)",
    "Utterance 2 (U2)",
    "ID A",
    "ID U1",
    "ID U2",
    "Author A",
    "Author U1",
    "Author U2",
    "Conversation ID A",
    "Conversation ID U1",
    "Conversation ID U2",
    "Subreddit A",
    "Subreddit U1",
    "Subreddit U2",
    "Same Author Label",
]


def write_sed_tsv(path: Path, rows: list[list[str]]) -> None:
    lines = ["\t".join(SED_HEADER)] + ["\t".join(r) for r in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


@pytest.fixture
def sed_dir(tmp_path: Path) -> Path:
    """Synthetic StyleEmbeddingData-format TSVs (train/dev/test) with 12 authors."""
    rng = random.Random(3)
    out = tmp_path / "sed"
    out.mkdir()
    authors = [f"user{a:02d}" for a in range(12)]
    pools = {
        a: [(f"{a}_m{i:03d}", fake_text(rng, rng.randint(6, 16))) for i in range(30)]
        for a in authors
    }
    subs = ["synthA", "synthB", "synthC"]
    for split, chunk in (("train", authors[:8]), ("dev", authors[8:10]), ("test", authors[10:])):
        rows: list[list[str]] = []
        for idx, a in enumerate(chunk):
            others = [b for b in chunk if b != a]
            for j in range(0, 30, 2):
                (ida, ta), (idu1, tu1) = pools[a][j], pools[a][j + 1]
                b = others[j % len(others)]
                idu2, tu2 = pools[b][j]
                sub = subs[j % 3]
                conv = f"{sub}_c{j % 5}"
                texts = [ta, tu1, tu2]
                meta = [ida, idu1, idu2, a, a, b, conv, conv, conv, sub, sub, sub, "1"]
                rows.append([str(idx * 100 + j), *texts, *meta])
        write_sed_tsv(
            out
            / f"{split}-{len(rows)}__subreddits-3-2018_tasks-x__topic-variable-conversation.tsv",
            rows,
        )
    return out
