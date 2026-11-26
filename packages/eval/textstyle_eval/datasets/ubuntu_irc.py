"""Adapter for the #ubuntu IRC logs, 2004-2019 (Kummerfeld et al. 2019; CC-BY-4.0). Gated:
see docs/dataset_cards/ubuntu_irc.md.

File: <root>/acl19-irc-disentanglement_auto-data-full.txt.bz2. One message per line,
`YYYY-MM-DD-ubuntu.txt:[HH:MM] <nick> text`; a blank line ends an automatically disentangled
conversation (496,469 of them).

- author_id = normalized nick: lowercase, drop an "|away"-style suffix and trailing `_ ` ^ -`.
  So `Bob`, `bob_` and `bob|work` merge. A nick is not a verified person (see the card).
- conversation_id = disentangled conversation index, so negative_same_conversation pairs two
  people who talked in the same thread (the hardest negative).
- Removed: bots (ubottu, ubotu, ...), bot commands ("!foo"), and lines that are mostly not
  letters (pasted commands, paths, output).
- Leak control (cf. the X7 Wikipedia signature leak): a leading addressee ("bob: ...",
  "bob, ...") is stripped when it is a nick active that day, and any other token equal to a
  nick active that day is replaced by "@user". Addressees reveal who someone talks to, not
  how they write.
- Scale control: only nicks with >= min_author_messages usable lines are read, and at most
  max_messages_per_author of them (a seeded sample) per nick.
Message text is never logged; warnings carry counts only.
"""

from __future__ import annotations

import bz2
import hashlib
import re
from collections import Counter, defaultdict
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from textstyle_core.schemas import Message

from textstyle_eval.datasets.audit import AuditConfig
from textstyle_eval.datasets.base import BaseAdapter

ARCHIVE = "acl19-irc-disentanglement_auto-data-full.txt.bz2"
_LINE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})-ubuntu\.txt:\[(\d{2}):(\d{2})\] <([^>]+)> (.*)$")
_BOT = re.compile(r"^(ubot|ubottu|ubotu|floodbot|chanserv|nickserv|lambdabot)", re.IGNORECASE)
_ADDRESSEE = re.compile(r"^\s*@?([^\s:,]+)\s*[:,]\s*(.*)$")
_TOKEN = re.compile(r"[^\s,:;.!?()\"']+")


def norm_nick(nick: str) -> str:
    n = nick.strip().lower().split("|")[0]
    return n.rstrip("_`^-")


def _usable(text: str) -> bool:
    t = text.strip()
    if len(t) < 2 or t.startswith("!"):
        return False
    letters = sum(ch.isalpha() for ch in t)
    return letters / len(t) >= 0.5


def clean_text(text: str, day_nicks: set[str]) -> str:
    """Strip a leading addressee and mask other nicks active that day (see module doc)."""
    m = _ADDRESSEE.match(text)
    if m and norm_nick(m.group(1)) in day_nicks:
        text = m.group(2)

    def mask(tok: re.Match[str]) -> str:
        w = tok.group(0)
        return "@user" if len(w) >= 3 and norm_nick(w) in day_nicks else w

    return _TOKEN.sub(mask, text).strip()


class UbuntuIrcAdapter(BaseAdapter):
    dataset_id = "ubuntu_irc"
    author_id_semantics = (
        "normalized IRC nick on #ubuntu (case, '|suffix' and trailing _`^- removed); a nick is "
        "not a verified person: one person may use unrelated nicks, and a nick may be reused"
    )

    def __init__(
        self,
        root: Path,
        *,
        min_author_messages: int = 200,
        max_messages_per_author: int = 200,
        below_author_messages: int | None = None,
        seed: int = 13,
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
        self.min_author_messages = min_author_messages
        self.max_messages_per_author = max_messages_per_author
        # Exclusive upper bound on usable lines (None = no bound). Used to build a FRESH
        # population of nicks that a ">= N lines" build never made eligible (W4 follow-up).
        self.below_author_messages = below_author_messages
        self.seed = seed

    def _lines(self) -> Iterator[tuple[int, re.Match[str] | None]]:
        """(conversation index, parsed line or None for unparseable lines)."""
        path = self.root / ARCHIVE
        if not path.is_file():
            raise FileNotFoundError("missing Ubuntu IRC archive under the configured source")
        conv = 0
        with bz2.open(path, "rt", encoding="utf-8", errors="replace") as f:
            for raw in f:
                line = raw.rstrip("\n")
                if not line.strip():
                    conv += 1
                    continue
                yield conv, _LINE.match(line)

    def _read_raw(self) -> Iterator[Message]:
        counts: Counter[str] = Counter()
        usable: Counter[str] = Counter()
        day_nicks: dict[str, set[str]] = defaultdict(set)
        # Pass 1: who is active each day, and how many usable lines each nick has.
        for _, m in self._lines():
            if m is None:
                counts["unparseable_line"] += 1
                continue
            nick = norm_nick(m.group(6))
            day = "-".join(m.group(1, 2, 3))
            day_nicks[day].add(nick)
            if nick and not _BOT.match(nick) and _usable(m.group(7)):
                usable[nick] += 1
        below = self.below_author_messages
        eligible = {
            a: n
            for a, n in usable.items()
            if n >= self.min_author_messages and (below is None or n < below)
        }
        keep: dict[str, set[int]] = {}
        for a, n in eligible.items():
            k = min(n, self.max_messages_per_author)
            key = int(hashlib.sha256(f"{self.seed}:{a}".encode()).hexdigest()[:8], 16)
            keep[a] = set(np.random.default_rng(key).choice(n, size=k, replace=False).tolist())
        # Pass 2: emit the sampled lines of eligible nicks, cleaned.
        ordinal: Counter[str] = Counter()
        for conv, m in self._lines():
            if m is None:
                continue
            nick = norm_nick(m.group(6))
            if nick not in keep or _BOT.match(nick) or not _usable(m.group(7)):
                continue
            i = ordinal[nick]
            ordinal[nick] += 1
            if i not in keep[nick]:
                continue
            day = "-".join(m.group(1, 2, 3))
            text = clean_text(m.group(7), day_nicks[day])
            if not _usable(text):
                counts["empty_after_cleaning"] += 1
                continue
            y, mo, d, hh, mi = (int(g) for g in m.group(1, 2, 3, 4, 5))
            yield Message(
                message_id=f"ubuntu:{hashlib.sha256(f'{nick}:{i}'.encode()).hexdigest()[:16]}",
                author_id=nick,
                conversation_id=f"ubuntu:conv{conv}",
                platform="irc",
                timestamp_utc=datetime(y, mo, d, hh, mi, tzinfo=UTC),
                text=text,
                topic=None,
            )
        self._read_warnings.append(
            f"{len(eligible)} nick(s) with >= {self.min_author_messages} usable lines; "
            f"sampled <= {self.max_messages_per_author} each"
        )
        for reason, n in sorted(counts.items()):
            self._read_warnings.append(f"skipped {n} line(s): {reason}")
