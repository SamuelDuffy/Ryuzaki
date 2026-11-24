"""Adapter for the NUS SMS Corpus, English XML release 2015.03.09 (CC BY 4.0). Gated: see card.

File: <root>/smsCorpus_en_2015.03.09_all.xml (MD5 of the official zip, ScholarBank@NUS:
8b3e0d6496fbb5d9925df4a4d6a43178). One <message id=...> per SMS with:
  text; source/srcNumber (one-way encrypted sender phone); source/userProfile/userID
  (1:1 with srcNumber in this release); destination/destNumber (encrypted recipient or
  "unknown"); messageProfile@time ("YYYY.MM.DD HH:MM[:SS]" variants or "unknown").

- author_id = srcNumber (contributors donated their OWN sent messages only).
- message_id = id + sender: the release REUSES message ids across collection batches
  (10,117 ids occur twice, always with different senders and texts), so id alone is not
  unique. A repeated (id, sender) pair is treated as a true duplicate.
- conversation_id = sender->recipient pair, so positive_random prefers a different recipient
  for side B (an audience shift). Unknown recipient -> None.
- The corpus already replaced dates, numbers, emails and URLs with placeholders (<DATE>,
  <EMAIL>, ...). They are kept as-is and affect both sides alike.
Message text is never logged; warnings carry counts only.
"""

from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from textstyle_core.schemas import Message

from textstyle_eval.datasets.audit import AuditConfig
from textstyle_eval.datasets.base import BaseAdapter

XML_NAME = "smsCorpus_en_2015.03.09_all.xml"
_TIME = re.compile(r"^(\d{4})\.(\d{1,2})\.(\d{1,2})\s+(\d{1,2}):(\d{2})(?::(\d{2}))?\s*$")


def parse_time(value: str | None) -> datetime | None:
    """Corpus times have no timezone; they are recorded as UTC-naive and stored as UTC."""
    m = _TIME.match(value or "")
    if not m:
        return None
    y, mo, d, h, mi, s = (int(g) if g else 0 for g in m.groups())
    try:
        return datetime(y, mo, d, h, mi, s, tzinfo=UTC)
    except ValueError:
        return None


def _conv_id(src: str, dst: str) -> str | None:
    if not dst or dst.lower() == "unknown":
        return None
    return "sms:" + hashlib.sha256(f"{src}\x1f{dst}".encode()).hexdigest()[:16]


class NusSmsAdapter(BaseAdapter):
    dataset_id = "nus_sms_corpus"
    author_id_semantics = (
        "encrypted sender phone number (srcNumber); 1:1 with the contributor's userID in the "
        "2015.03.09 release; a shared phone could merge people (unknown)"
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
        path = self.root / XML_NAME
        if not path.is_file():
            raise FileNotFoundError("missing NUS SMS English XML under the configured source")
        counts: Counter[str] = Counter()
        seen: set[str] = set()
        for _, el in ET.iterparse(path, events=("end",)):
            if el.tag != "message":
                continue
            mid = (el.get("id") or "").strip()
            src = (el.findtext("source/srcNumber") or "").strip()
            text = el.findtext("text") or ""
            if not mid or not src:
                counts["missing_id_or_sender"] += 1
            elif (key := f"{mid}:{hashlib.sha256(src.encode()).hexdigest()[:8]}") in seen:
                counts["duplicate_id_and_sender"] += 1
            elif not text.strip():
                counts["empty_text"] += 1
            else:
                seen.add(key)
                dst = (el.findtext("destination/destNumber") or "").strip()
                prof = el.find("messageProfile")
                yield Message(
                    message_id=f"nus:{key}",
                    author_id=src,
                    conversation_id=_conv_id(src, dst),
                    platform="sms",
                    timestamp_utc=parse_time(prof.get("time") if prof is not None else None),
                    text=text.strip(),
                    topic=None,
                )
            el.clear()
        for reason, n in sorted(counts.items()):
            self._read_warnings.append(f"skipped {n} message(s): {reason}")
