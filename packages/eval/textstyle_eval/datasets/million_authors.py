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
- author_id = Wikipedia user id. Anonymous (IP) edits, revisions whose text or user was
  deleted (`deleted` is a dict of flags in the source) and usernames that look like bots are
  skipped.
- conversation_id = the page TITLE family: an article and its talk page share a title in the
  source (the namespace is separate), so both map to `wptitle:<title>` and the sampler's
  "side B avoids side A's conversations" rule keeps a cross-register positive from pairing an
  article with its own talk page (topic leakage). User talk pages map to `wpusertalk:<title>`.

Identity leakage control (X7): talk posts carry signatures ("Name (talk) 12:34, 5 May 2010
(UTC)"), which would let any character model match an editor by username. `clean_text`
removes signature timestamps, "(talk ...)" / "(contribs)" parentheticals, the editor's own
username, and talk-thread indentation colons. Other editors' names quoted in a post remain.
Templated posts (welcome/warning messages) are mostly removed by the audit's near-duplicate
filter.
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
_BOT_NAME = re.compile(r"bot\b|bot$|^conversion script$", re.IGNORECASE)
_SIG_TIMESTAMP = re.compile(r"\d{1,2}:\d{2}, \d{1,2} [A-Z][a-z]+ \d{4} \(UTC\)\.?")
_SIG_LINKS = re.compile(r"\((?:talk|contribs)\b[^)\n]{0,40}\)", re.IGNORECASE)
_INDENT = re.compile(r"^[:]+\s*", re.MULTILINE)
_SPACES = re.compile(r"[ \t]{2,}")
_SIG_DASHES = " -~\u2014\u2013"  # "--Name" signature prefixes left after name removal
_MIN_NAME_CHARS = 4  # shorter usernames are too likely to be ordinary words


def clean_text(text: str, username: str) -> str:
    """Strip signature material and the editor's own username (see module docstring)."""
    text = _SIG_TIMESTAMP.sub(" ", text)
    text = _SIG_LINKS.sub(" ", text)
    name = username.strip()
    if len(name) >= _MIN_NAME_CHARS:
        variants = {name, name.replace("_", " "), name.replace(" ", "_")}
        alt = "|".join(re.escape(v) for v in sorted(variants, key=len, reverse=True))
        text = re.sub(rf"(?<!\w)(?:{alt})(?!\w)", " ", text, flags=re.IGNORECASE)
    text = _INDENT.sub("", text)
    text = _SPACES.sub(" ", text)
    lines = (line.strip().rstrip(_SIG_DASHES).rstrip() for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def _is_deleted(value: Any) -> bool:
    """Source `deleted` is a dict of flags ({"text":..,"user":..,"comment":..}); a deleted
    comment alone does not affect the added text."""
    if isinstance(value, dict):
        return bool(value.get("text") or value.get("user"))
    return bool(value)


def _conversation(page: dict[str, Any], ns: Any) -> str:
    title = str(page.get("title") or page.get("id"))
    return f"wpusertalk:{title}" if ns == 3 else f"wptitle:{title}"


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
                    username = str(user.get("text", ""))
                    if _is_deleted(rec.get("deleted")) or _BOT_NAME.search(username):
                        counts["deleted_or_bot"] += 1
                        continue
                    text = clean_text(_text(rec.get("new_text")), username)
                    mid = f"wp:{rec.get('id')}"
                    if not text or mid in seen:
                        counts["empty_or_duplicate"] += 1
                        continue
                    seen.add(mid)
                    yield Message(
                        message_id=mid,
                        author_id=f"wpuser:{user['id']}",
                        conversation_id=_conversation(page, ns),
                        platform="wikipedia",
                        timestamp_utc=_ts(rec.get("timestamp")),
                        text=text,
                        topic=topic,
                    )
        for reason, n in sorted(counts.items()):
            self._read_warnings.append(f"skipped {n} record(s): {reason}")
