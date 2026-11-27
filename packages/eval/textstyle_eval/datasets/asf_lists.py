"""Adapter for Apache Software Foundation public mailing lists (approved 2026-11-27; see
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

import hashlib
import re
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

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
    ) -> None:
        super().__init__(
            audit_config=audit_config,
            dataset_version=dataset_version,
            source_rights_decision_id=source_rights_decision_id,
        )
        self.root = root

    def _read_raw(self) -> Iterator[Message]:
        lists = sorted(p for p in self.root.iterdir() if p.is_dir() and "@" in p.name)
        if not lists:
            raise FileNotFoundError("no <list@domain>/ folders under the configured source")
        counts: Counter[str] = Counter()
        for lst in lists:
            project = lst.name.split("@", 1)[1].split(".")[0]
            parsed = import_email(sorted(lst.glob("*.mbox")), source_id=lst.name)
            counts["skipped_unparseable_or_empty"] += parsed.n_unparsed_lines
            for m in parsed.messages:
                if is_automated(m.speaker):
                    counts["automated_sender"] += 1
                    continue
                if mostly_code(m.text):
                    counts["mostly_code_or_logs"] += 1
                    continue
                # scoped to the list: a cross-posted message appears once per list, and the
                # audit's duplicate removal then drops the copy
                key = f"{lst.name}:{m.source_message_id or m.index}"
                yield Message(
                    message_id="asf:" + hashlib.sha256(key.encode()).hexdigest()[:16],
                    author_id=m.speaker,
                    conversation_id=None
                    if m.conversation_id is None
                    else "asf:" + hashlib.sha256(m.conversation_id.encode()).hexdigest()[:16],
                    platform="email",
                    timestamp_utc=m.timestamp_utc,
                    text=m.text,
                    topic=project,
                )
        for reason, n in sorted(counts.items()):
            self._read_warnings.append(f"skipped {n} message(s): {reason}")
