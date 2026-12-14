"""Adapter for ConvoKit subreddit corpora (outline 05A.4). Gated: see dataset card.

Expected layout (one unzipped ConvoKit corpus per subreddit, as produced by
`convokit.download("subreddit-<Name>")`):

    <root>/subreddit-<Name>/utterances.jsonl   one JSON utterance per line:
        {"id", "speaker" (older releases: "user"), "conversation_id",
         "reply_to", "timestamp" (unix seconds), "text", "meta": {...}}
    <root>/subreddit-<Name>/speakers.json, conversations.json, corpus.json, index.json

Only utterances.jsonl is read. The subreddit name is used as the message topic.

Thread IDs (`thread_ids`): the local release names the thread `root` (the ID of the submission
that starts it) and has no `conversation_id`. The default "conversation_id" keeps the original
behaviour (no thread IDs on that release), so recorded manifests stay byte-identical;
"conversation_id_or_root" falls back to `root` (forum re-check, 2026-12-13). Changing it is a
dataset-version change: give the config its own `dataset_version`.

`exclude_authors` (optional) drops accounts before the audit to build a FRESH population: any
account with an utterance on or after `active_from` in any `scan` subreddit, or with any
utterance at all in an `any_time_in` subreddit. Only speaker names and timestamps are read.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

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


ThreadIds = Literal["conversation_id", "conversation_id_or_root"]
THREAD_ID_MODES: tuple[ThreadIds, ...] = ("conversation_id", "conversation_id_or_root")


@dataclass(frozen=True)
class AuthorExclusion:
    """Accounts to drop before the audit (fresh populations): active on/after `active_from`
    in any `scan` subreddit, or active at any time in an `any_time_in` subreddit."""

    active_from: datetime | None = None
    scan: tuple[str, ...] = ()
    any_time_in: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if (self.active_from is None) != (not self.scan):
            raise ValueError("exclude_authors: active_from and scan go together")
        if self.active_from is None and not self.any_time_in:
            raise ValueError("exclude_authors: give active_from + scan and/or any_time_in")


def _thread_id(rec: dict[str, Any], mode: ThreadIds) -> str | None:
    conv = rec.get("conversation_id")
    if not conv and mode == "conversation_id_or_root":
        conv = rec.get("root")
    return str(conv) if conv else None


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
        thread_ids: ThreadIds = "conversation_id",
        exclude_authors: AuthorExclusion | None = None,
    ) -> None:
        """date_from (inclusive) / date_to (exclusive), UTC: optional streaming filter.

        Applied while reading, before the audit, to bound memory on large subreddits.
        Utterances without a timestamp are dropped when a range is set (and counted).
        """
        if date_from is not None and date_to is not None and date_from >= date_to:
            raise ValueError("date_from must be before date_to")
        if thread_ids not in THREAD_ID_MODES:
            raise ValueError(f"thread_ids must be one of {THREAD_ID_MODES}")
        self.date_from = date_from
        self.date_to = date_to
        self.thread_ids: ThreadIds = thread_ids
        self.exclude_authors = exclude_authors
        self._excluded: frozenset[str] | None = None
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

    def _utterances(self, subreddit: str) -> Iterator[dict[str, Any]]:
        path = self.corpus_dir(subreddit) / "utterances.jsonl"
        if not path.is_file():
            raise FileNotFoundError(f"missing ConvoKit utterances file for subreddit {subreddit!r}")
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    yield json.loads(line)

    def excluded_speakers(self) -> set[str]:
        """Speaker names `exclude_authors` removes (metadata only: speaker and timestamp).
        Computed once per adapter."""
        ex = self.exclude_authors
        if ex is None:
            return set()
        if self._excluded is not None:
            return set(self._excluded)
        out: set[str] = set()
        for sub in ex.any_time_in:
            for rec in self._utterances(sub):
                speaker = rec.get("speaker", rec.get("user"))
                if speaker:
                    out.add(str(speaker))
        for sub in ex.scan:
            for rec in self._utterances(sub):
                speaker = rec.get("speaker", rec.get("user"))
                ts = _parse_timestamp(rec.get("timestamp"))
                if speaker and ts is not None and ex.active_from and ts >= ex.active_from:
                    out.add(str(speaker))
        self._excluded = frozenset(out)
        return out

    def _read_raw(self) -> Iterator[Message]:
        excluded = self.excluded_speakers()
        n_excluded = 0
        seen: set[str] = set()
        n_dup_ids = 0
        n_bad = 0
        n_out_of_range = 0
        ranged = self.date_from is not None or self.date_to is not None
        for sub in self.subreddits:
            for rec in self._utterances(sub):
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
                if str(speaker) in excluded:
                    n_excluded += 1
                    continue
                yield Message(
                    message_id=uid,
                    author_id=str(speaker),
                    conversation_id=_thread_id(rec, self.thread_ids),
                    reply_to_id=str(rec["reply_to"]) if rec.get("reply_to") else None,
                    platform="reddit",
                    timestamp_utc=ts,
                    text=rec["text"],
                    topic=sub,
                )
        if n_excluded:
            self._read_warnings.append(
                f"dropped {n_excluded} utterances by excluded accounts "
                f"({len(excluded)} accounts on the exclusion list)"
            )
        if n_out_of_range:
            self._read_warnings.append(
                f"dropped {n_out_of_range} utterances outside the configured date range"
            )
        if n_dup_ids:
            self._read_warnings.append(f"skipped {n_dup_ids} repeated utterance IDs")
        if n_bad:
            self._read_warnings.append(f"skipped {n_bad} utterances missing id/speaker/text")
