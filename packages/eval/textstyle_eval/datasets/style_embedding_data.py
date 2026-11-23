"""Adapter for AnnaWegmann/StyleEmbeddingData (outline 05A.3). Gated: see dataset card.

Upstream ships three tab-separated files (train/dev/test, e.g.
`train-210000__subreddits-100-2018_tasks-300000__topic-variable-conversation.tsv`).
Each row is one contrastive task with three utterances, A, U1 and U2, and per-slot
columns `ID <s>`, `Author <s>`, `Conversation ID <s>`, `Subreddit <s>`, plus
`Same Author Label`. The adapter flattens rows into unique utterances keyed by ID,
ignores the published split (TextStyle re-splits by author) and reports how
many authors the published files put in more than one split.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Iterator, Sequence
from pathlib import Path

import pandas as pd
from textstyle_core.schemas import Message

from textstyle_eval.datasets.audit import AuditConfig
from textstyle_eval.datasets.base import BaseAdapter

TEXT_COLUMNS = {"A": "Anchor (A)", "U1": "Utterance 1 (U1)", "U2": "Utterance 2 (U2)"}


def slot_columns(slot: str) -> dict[str, str]:
    return {
        "text": TEXT_COLUMNS[slot],
        "id": f"ID {slot}",
        "author": f"Author {slot}",
        "conversation": f"Conversation ID {slot}",
        "subreddit": f"Subreddit {slot}",
    }


def published_split(path: Path) -> str:
    return path.name.split("-", 1)[0]


class StyleEmbeddingDataAdapter(BaseAdapter):
    dataset_id = "style_embedding_data"
    author_id_semantics = (
        "Reddit account name as released upstream (account, not person); "
        "upstream sample is 2018 Reddit from 100 subreddits via ConvoKit"
    )

    def __init__(
        self,
        files: Sequence[Path],
        *,
        audit_config: AuditConfig | None = None,
        dataset_version: str | None = None,
        source_rights_decision_id: str | None = None,
    ) -> None:
        if not files:
            raise ValueError("need at least one StyleEmbeddingData TSV file")
        super().__init__(
            audit_config=audit_config,
            dataset_version=dataset_version,
            source_rights_decision_id=source_rights_decision_id,
        )
        self.files = tuple(files)

    def _read_raw(self) -> Iterator[Message]:
        text_hash: dict[str, str] = {}
        author_splits: dict[str, set[str]] = defaultdict(set)
        n_conflicts = 0
        n_bad = 0
        for path in self.files:
            df = pd.read_csv(path, sep="\t", dtype=str, keep_default_na=False)
            needed = [c for s in TEXT_COLUMNS for c in slot_columns(s).values()]
            missing = [c for c in needed if c not in df.columns]
            if missing:
                raise ValueError(f"{path.name}: missing columns {missing}")
            pub = published_split(path)
            for slot in TEXT_COLUMNS:
                cols = slot_columns(slot)
                sub = df[list(cols.values())]
                for uid, author, conv, subreddit, text in zip(
                    sub[cols["id"]],
                    sub[cols["author"]],
                    sub[cols["conversation"]],
                    sub[cols["subreddit"]],
                    sub[cols["text"]],
                    strict=True,
                ):
                    if not uid or not author:
                        n_bad += 1
                        continue
                    author_splits[author].add(pub)
                    h = hashlib.sha256(text.encode("utf-8")).hexdigest()
                    if uid in text_hash:
                        if text_hash[uid] != h:
                            n_conflicts += 1
                        continue
                    text_hash[uid] = h
                    yield Message(
                        message_id=uid,
                        author_id=author,
                        conversation_id=conv or None,
                        platform="reddit",
                        text=text,
                        topic=subreddit or None,
                    )
        n_cross = sum(1 for s in author_splits.values() if len(s) > 1)
        if n_cross:
            self._read_warnings.append(
                f"{n_cross} authors appear in more than one published upstream split"
            )
        if n_conflicts:
            self._read_warnings.append(f"{n_conflicts} utterance IDs reused with different text")
        if n_bad:
            self._read_warnings.append(f"skipped {n_bad} utterances missing ID or author")
