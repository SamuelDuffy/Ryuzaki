"""Adapter for ConvoKit subreddit corpora (outline 05A.4). Gated: see dataset card.

Expected layout (one unzipped ConvoKit corpus per subreddit, as produced by
`convokit.download("subreddit-<Name>")`):

    <root>/subreddit-<Name>/utterances.jsonl   one JSON utterance per line:
        {"id", "speaker" (older releases: "user"), "conversation_id",
         "reply_to", "timestamp" (unix seconds), "text", "meta": {...}}
    <root>/subreddit-<Name>/speakers.json, conversations.json, corpus.json, index.json

Only utterances.jsonl is read. The subreddit name is used as the message topic.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from textstyle_core.schemas import Message

from textstyle_eval.datasets.audit import AuditConfig
from textstyle_eval.datasets.base import BaseAdapter


def _parse_timestamp(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    try:
        return datetime.fromtimestamp(float(value), tz=UTC)
    except (TypeError, ValueError, OverflowError):
        return None


class ConvoKitSubredditAdapter(BaseAdapter):
    dataset_id = "convokit_subreddit"
    author_id_semantics = (
        "Reddit account name (account, not person; one person may run several "
        "accounts and '[deleted]' merges many people)"
    )

    def __init__(
        self,
        root: Path,
        subreddits: Sequence[str],
        *,
        audit_config: AuditConfig | None = None,
        dataset_version: str | None = None,
        source_rights_decision_id: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
    ) -> None:
        """date_from (inclusive) / date_to (exclusive), UTC: optional streaming filter.

        Applied while reading, before the audit, to bound memory on large subreddits.
        Utterances without a timestamp are dropped when a range is set (and counted).
        """
        if date_from is not None and date_to is not None and date_from >= date_to:
            raise ValueError("date_from must be before date_to")
        self.date_from = date_from
        self.date_to = date_to
        if len(set(subreddits)) != len(subreddits) or not subreddits:
            raise ValueError("subreddits must be a non-empty list of distinct names")
        super().__init__(
            audit_config=audit_config,
            dataset_version=dataset_version,
            source_rights_decision_id=source_rights_decision_id,
        )
        self.root = root
        self.subreddits = tuple(subreddits)

    def corpus_dir(self, subreddit: str) -> Path:
        return self.root / f"subreddit-{subreddit}"

    def _read_raw(self) -> Iterator[Message]:
        seen: set[str] = set()
        n_dup_ids = 0
        n_bad = 0
        n_out_of_range = 0
        ranged = self.date_from is not None or self.date_to is not None
        for sub in self.subreddits:
            path = self.corpus_dir(sub) / "utterances.jsonl"
            if not path.is_file():
                raise FileNotFoundError(f"missing ConvoKit utterances file for subreddit {sub!r}")
            with path.open(encoding="utf-8") as fh:
                for line in fh:
                    if not line.strip():
                        continue
                    rec = json.loads(line)
                    uid = rec.get("id")
                    speaker = rec.get("speaker", rec.get("user"))
                    if not uid or not speaker or not isinstance(rec.get("text"), str):
                        n_bad += 1
                        continue
                    uid = str(uid)
                    ts = _parse_timestamp(rec.get("timestamp"))
                    if ranged and (
                        ts is None
                        or (self.date_from is not None and ts < self.date_from)
                        or (self.date_to is not None and ts >= self.date_to)
                    ):
                        n_out_of_range += 1
                        continue
                    if uid in seen:
                        n_dup_ids += 1
                        continue
                    seen.add(uid)
                    conv = rec.get("conversation_id")
                    yield Message(
                        message_id=uid,
                        author_id=str(speaker),
                        conversation_id=str(conv) if conv else None,
                        reply_to_id=str(rec["reply_to"]) if rec.get("reply_to") else None,
                        platform="reddit",
                        timestamp_utc=ts,
                        text=rec["text"],
                        topic=sub,
                    )
        if n_out_of_range:
            self._read_warnings.append(
                f"dropped {n_out_of_range} utterances outside the configured date range"
            )
        if n_dup_ids:
            self._read_warnings.append(f"skipped {n_dup_ids} repeated utterance IDs")
        if n_bad:
            self._read_warnings.append(f"skipped {n_bad} utterances missing id/speaker/text")
