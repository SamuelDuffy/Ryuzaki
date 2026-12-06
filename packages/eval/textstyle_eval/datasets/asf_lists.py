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
import unicodedata
from collections import Counter
from collections.abc import Iterator, Sequence
from datetime import datetime
from email.errors import HeaderParseError
from email.header import decode_header, make_header
from email.utils import parseaddr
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


def normalise_display_name(name: str) -> str | None:
    """A display name usable for grouping one person's addresses, or None if too weak.

    Lower-cased, NFKC, quotes and bracketed parts dropped, a trailing "via <list>" dropped,
    whitespace collapsed. At least two alphabetic words are required, so a bare first name or
    a handle never groups strangers."""
    n = unicodedata.normalize("NFKC", name).lower()
    n = re.sub(r"\(.*?\)|\[.*?\]|<.*?>", " ", n)
    n = re.sub(r"\s+via\s+.*$", "", n)
    n = re.sub(r"[\"'`,]", " ", n)
    n = " ".join(n.split())
    words = [w for w in n.split() if re.fullmatch(r"[^\W\d_][\w.-]*", w)]
    return n if len(words) >= 2 else None


def display_names(files: list[Path]) -> dict[str, Counter[str]]:
    """address -> normalised display names seen in its From headers (headers only, fast)."""
    out: dict[str, Counter[str]] = {}
    for f in files:
        in_headers = False
        current: list[str] = []
        with f.open("rb") as fh:
            for raw in fh:
                if raw.startswith(b"From "):
                    in_headers, current = True, []
                    continue
                if not in_headers:
                    continue
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                if current and line[:1] in (" ", "\t"):
                    current.append(line.strip())
                    continue
                if current:
                    _add_from(" ".join(current), out)
                    current = []
                if not line:
                    in_headers = False
                elif line.lower().startswith("from:"):
                    current = [line[5:].strip()]
    return out


def _add_from(value: str, out: dict[str, Counter[str]]) -> None:
    try:
        decoded = str(make_header(decode_header(value)))
    except (UnicodeError, LookupError, HeaderParseError):
        decoded = value
    name, addr = parseaddr(decoded)
    norm = normalise_display_name(name) if name else None
    if addr and norm:
        out.setdefault(addr.lower(), Counter())[norm] += 1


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

    def split_units(self, eligible: Sequence[str]) -> tuple[dict[str, str], dict[str, str]] | None:
        """Leakage guard (W6, owner-approved 2026-11-29): addresses whose most common display
        name is the same normalised full name form one split unit, so one person's addresses
        can't land in different splits. They stay separate authors for pairs. Strata = each
        author's main project (most messages), so every project is spread over the splits."""
        lists = sorted(p for p in self.root.iterdir() if p.is_dir() and "@" in p.name)
        names: dict[str, Counter[str]] = {}
        for lst in lists:
            for addr, cnt in display_names(sorted(lst.glob("*.mbox"))).items():
                names.setdefault(addr, Counter()).update(cnt)
        keep = set(eligible)
        by_name: dict[str, list[str]] = {}
        for addr in sorted(keep):
            if addr in names:
                top = min(names[addr].items(), key=lambda kv: (-kv[1], kv[0]))[0]
                by_name.setdefault(top, []).append(addr)
        units = {
            a: "name:" + hashlib.sha256(n.encode()).hexdigest()[:12]
            for n, addrs in by_name.items()
            if len(addrs) > 1
            for a in addrs
        }
        per_project: dict[str, Counter[str]] = {}
        for m in self._run_audit().clean_messages:
            if m.author_id in keep and m.topic is not None:
                per_project.setdefault(m.author_id, Counter())[m.topic] += 1
        strata = {
            a: min(cnt.items(), key=lambda kv: (-kv[1], kv[0]))[0] for a, cnt in per_project.items()
        }
        self._read_warnings.append(
            f"split units: {len(set(units.values()))} multi-address group(s) covering "
            f"{len(units)} address(es)"
        )
        return units, strata
