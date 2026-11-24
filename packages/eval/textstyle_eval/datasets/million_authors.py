"""Adapter for the Million Authors Corpus (MAC; Israeli et al., ACL Findings 2025), English.
Gated: see docs/dataset_cards/million_authors_corpus.md.

Source: Zenodo record 15538126 (CC BY 4.0), MAC-full-dataset.zip. English shards
`authorship_wiki_extractor_ver_1.2/en/*.jsonl.bz2` are fetched individually via HTTP range
reads into <root>/en/. A seeded shard sample is listed in <root>/<shard_list>.
Each JSONL record has: id (revision), timestamp, user {id, text}, page {id, title, namespace},
new_text (the contiguous text the editor added; a string or a list of strings), deleted, ...

Persona-shift design (register as "topic"):
- topic = "article" (namespace 0: encyclopedic prose) or "talk" (namespaces 1 and 3: article
  talk and user talk, i.e. conversational discussion). Other namespaces are skipped.
- The pair sampler's positive_cross_topic then yields the SAME editor's article prose vs
  their talk-page posts, which is the "public voice vs back-channel" proxy.
- author_id = Wikipedia user id. Anonymous (IP) edits, deleted revisions and usernames that
  look like bots are skipped.
- conversation_id = page id.
"""

from __future__ import annotations

import bz2
import json
import re
from collections import Counter
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from textstyle_core.schemas import Message

from textstyle_eval.datasets.audit import AuditConfig
from textstyle_eval.datasets.base import BaseAdapter

NAMESPACE_TOPIC = {0: "article", 1: "talk", 3: "talk"}
_BOT_NAME = re.compile(r"bot\b|bot$", re.IGNORECASE)


def _text(value: Any) -> str:
    if isinstance(value, list):
        return "\n".join(str(v) for v in value).strip()
    return str(value or "").strip()


def _ts(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


class MillionAuthorsAdapter(BaseAdapter):
    dataset_id = "million_authors_corpus"
    author_id_semantics = (
        "Wikipedia registered account (user id); an account, not a verified person; "
        "anonymous IP edits excluded"
    )

    def __init__(
        self,
        root: Path,
        *,
        shard_list: str | None = None,
        audit_config: AuditConfig | None = None,
        dataset_version: str | None = None,
        source_rights_decision_id: str | None = None,
    ) -> None:
        super().__init__(
            audit_config=audit_config,
            dataset_version=dataset_version,
            source_rights_decision_id=source_rights_decision_id,
        )
        self.root = root
        self.shard_list = shard_list

    def shards(self) -> list[Path]:
        en = self.root / "en"
        if self.shard_list:
            names = [
                Path(line.strip()).name
                for line in (self.root / self.shard_list).read_text().splitlines()
                if line.strip()
            ]
            paths = [en / n for n in names]
            missing = [p.name for p in paths if not p.is_file()]
            if missing:
                raise FileNotFoundError(f"{len(missing)} listed MAC shard(s) not downloaded")
            return paths
        return sorted(en.glob("*.jsonl.bz2"))

    def _read_raw(self) -> Iterator[Message]:
        counts: Counter[str] = Counter()
        seen: set[str] = set()
        for shard in self.shards():
            with bz2.open(shard, "rt", encoding="utf-8") as fh:
                for line in fh:
                    rec = json.loads(line)
                    user = rec.get("user") or {}
                    page = rec.get("page") or {}
                    ns = page.get("namespace")
                    topic = NAMESPACE_TOPIC.get(ns) if isinstance(ns, int) else None
                    if topic is None:
                        counts["other_namespace"] += 1
                        continue
                    if "id" not in user:
                        counts["anonymous_ip_edit"] += 1
                        continue
                    if rec.get("deleted") or _BOT_NAME.search(str(user.get("text", ""))):
                        counts["deleted_or_bot"] += 1
                        continue
                    text = _text(rec.get("new_text"))
                    mid = f"wp:{rec.get('id')}"
                    if not text or mid in seen:
                        counts["empty_or_duplicate"] += 1
                        continue
                    seen.add(mid)
                    yield Message(
                        message_id=mid,
                        author_id=f"wpuser:{user['id']}",
                        conversation_id=f"wppage:{page.get('id')}",
                        platform="wikipedia",
                        timestamp_utc=_ts(rec.get("timestamp")),
                        text=text,
                        topic=topic,
                    )
        for reason, n in sorted(counts.items()):
            self._read_warnings.append(f"skipped {n} record(s): {reason}")
