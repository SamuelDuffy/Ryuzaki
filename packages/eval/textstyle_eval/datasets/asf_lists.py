"""Adapter for Apache Software Foundation public mailing lists (approved 2026-11-26; see
docs/dataset_cards/asf_mailing_lists.md).

Layout: <root>/<list@domain>/<YYYY-MM>.mbox, fetched by scripts/fetch_asf_lists.py.

- Parsing and cleaning reuse the case-import path (textstyle_core.ingest.import_email): sender =
  From address (lower-cased), plain-text body, quotes / reply headers / '>' lines / signature
  delimiter cut, repeated per-sender signature blocks removed.
- author_id = the sender address (one person may use several addresses; that makes negatives
  slightly noisy). Messages from automated senders are dropped.
- topic = the project (e.g. "spark"), so the pair sampler can build SAME-PROJECT different-
  author negatives (the hardest case, W3-E / X18). conversation_id = the thread.
- Messages that are mostly code, logs or stack traces are dropped: they carry tool output,
  not the writer's style.
Message text is never logged; warnings carry counts only.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from textstyle_core.ingest import importers as _importers
from textstyle_core.ingest.importers import import_email
from textstyle_core.schemas import Message

from textstyle_eval.datasets.audit import AuditConfig
from textstyle_eval.datasets.base import BaseAdapter

_AUTOMATED = re.compile(
    r"(jira|git(hub|box)?|jenkins|buildbot|build|ci|noreply|no-reply|notifications?|commits?|"
    r"issues|reviews?|bot|announce|mailer-daemon|postmaster)[^@]*@",
    re.IGNORECASE,
)
_CODEY = re.compile(r"[{};=<>]|^\s*at [\w.$]+\(|^\s*(\$|#|>>>) |Exception|\.java:\d+|^\s{4,}\S")


def is_automated(sender: str) -> bool:
    """Automated senders (issue trackers, CI, commit and notification robots)."""
    return bool(_AUTOMATED.match(sender))


def mostly_code(text: str, share: float = 0.4) -> bool:
    lines = [ln for ln in text.split("\n") if ln.strip()]
    if not lines:
        return True
    return sum(bool(_CODEY.search(ln)) for ln in lines) / len(lines) >= share


CACHE_VERSION = "asf-parse-cache-1"
DEFAULT_CACHE = Path("data/derived/asf_parsed")  # gitignored: holds message text


def _list_key(files: list[Path]) -> str:
    """Cache key: file contents of the whole list + the importer's code (cleaning rules)."""
    h = hashlib.sha256(CACHE_VERSION.encode())
    h.update(hashlib.sha256(Path(_importers.__file__).read_bytes()).digest())
    for f in files:
        h.update(f.name.encode())
        with f.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
    return h.hexdigest()[:24]


def _parsed_rows(
    files: list[Path], source_id: str, cache_dir: Path | None
) -> tuple[list[dict[str, Any]], int]:
    """import_email over all of one list's months (signature removal needs every message of a
    sender), cached on disk because parsing mbox attachments is slow."""
    path = None if cache_dir is None else cache_dir / f"{source_id}-{_list_key(files)}.jsonl.gz"
    if path is not None and path.exists():
        with gzip.open(path, "rt", encoding="utf-8") as f:
            head = json.loads(f.readline())
            return [json.loads(line) for line in f], int(head["skipped"])
    parsed = import_email(files, source_id=source_id)
    rows = [
        {
            "index": m.index,
            "speaker": m.speaker,
            "text": m.text,
            "ts": None if m.timestamp_utc is None else m.timestamp_utc.isoformat(),
            "conv": m.conversation_id,
            "mid": m.source_message_id,
        }
        for m in parsed.messages
    ]
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".part")
        with gzip.open(tmp, "wt", encoding="utf-8") as f:
            f.write(json.dumps({"skipped": parsed.n_unparsed_lines}) + "\n")
            for r in rows:
                f.write(json.dumps(r) + "\n")
        tmp.rename(path)
    return rows, parsed.n_unparsed_lines


class AsfListsAdapter(BaseAdapter):
    dataset_id = "asf_mailing_lists"
    author_id_semantics = (
        "sender email address on ASF public mailing lists (lower-cased); one person may use "
        "several addresses, and a shared or role address could merge people"
    )

    def __init__(
        self,
        root: Path,
        *,
        audit_config: AuditConfig | None = None,
        dataset_version: str | None = None,
        source_rights_decision_id: str | None = None,
        cache_dir: Path | None = DEFAULT_CACHE,
    ) -> None:
        super().__init__(
            audit_config=audit_config,
            dataset_version=dataset_version,
            source_rights_decision_id=source_rights_decision_id,
        )
        self.root = root
        self.cache_dir = cache_dir

    def _read_raw(self) -> Iterator[Message]:
        lists = sorted(p for p in self.root.iterdir() if p.is_dir() and "@" in p.name)
        if not lists:
            raise FileNotFoundError("no <list@domain>/ folders under the configured source")
        counts: Counter[str] = Counter()
        seen: set[str] = set()
        for lst in lists:
            project = lst.name.split("@", 1)[1].split(".")[0]
            rows, skipped = _parsed_rows(sorted(lst.glob("*.mbox")), lst.name, self.cache_dir)
            counts["skipped_unparseable_or_empty"] += skipped
            for r in rows:
                if is_automated(r["speaker"]):
                    counts["automated_sender"] += 1
                    continue
                if mostly_code(r["text"]):
                    counts["mostly_code_or_logs"] += 1
                    continue
                # scoped to the list: a cross-posted message appears once per list, and the
                # audit's duplicate removal then drops the copy
                key = f"{lst.name}:{r['mid'] or r['index']}"
                # archives can carry the same Message-ID twice (resends, month-boundary
                # copies); keep the first so message ids stay unique
                if key in seen:
                    counts["repeated_message_id"] += 1
                    continue
                seen.add(key)
                yield Message(
                    message_id="asf:" + hashlib.sha256(key.encode()).hexdigest()[:16],
                    author_id=r["speaker"],
                    conversation_id=None
                    if r["conv"] is None
                    else "asf:" + hashlib.sha256(r["conv"].encode()).hexdigest()[:16],
                    platform="email",
                    timestamp_utc=None if r["ts"] is None else datetime.fromisoformat(r["ts"]),
                    text=r["text"],
                    topic=project,
                )
        for reason, n in sorted(counts.items()):
            self._read_warnings.append(f"skipped {n} message(s): {reason}")
