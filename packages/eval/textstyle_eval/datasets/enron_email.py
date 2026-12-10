"""Adapter for the CMU Enron Email Dataset (May 2015 version). Gated: see dataset card.

Layout: <root>/maildir/<user>/<folder>/<n>.  (RFC 822 messages, one per file).

Authorship rules (docs/dataset_cards/enron_email.md):
- Only messages in a user's SENT folders (sent, sent_items, _sent_mail) are read.
- The mailbox owner's address is the most frequent `From:` in those folders. Only
  messages from that address are kept, attributed to the mailbox (author_id = folder name).
- Quoted and forwarded material is cut: everything from the first reply/forward header
  ("-----Original Message-----", "----- Forwarded by", an inline "From: ... / Sent|To|Date:"
  block, a Lotus "<name> on MM/DD/YYYY HH:MM" header, or "To: ... / cc:") onward, plus any
  lines starting with ">". Only text the person typed above the quote remains.
- Per-author repeated trailing blocks (sign-off, name, title, phone: the same 1-6 final lines
  in >=10% and >=3 of that author's messages) are stripped as signatures, so a fixed signature
  cannot inflate same-author similarity.
- conversation_id = the normalized subject (Re:/Fw:/Fwd: prefixes stripped), a thread proxy.
- topic = None (Enron has no topic labels), so same-topic negatives will be empty.
Message text is never logged; warnings carry counts only.
"""

from __future__ import annotations

import email
import re
from collections import Counter
from collections.abc import Iterator
from email import policy
from email.message import EmailMessage
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path

from textstyle_core.ingest.importers import strip_email_body
from textstyle_core.schemas import Message

from textstyle_eval.datasets.audit import AuditConfig
from textstyle_eval.datasets.base import BaseAdapter

SENT_FOLDERS = ("sent", "sent_items", "_sent_mail")
_QUOTE_START = re.compile(
    r"^-{2,}\s*Original Message\s*-{2,}"
    r"|^-{3,}\s*Forwarded by"
    r"|^\s*From:\s.+\n\s*(?:Sent|To|Date):"
    r"|^.{1,120}\son\s\d{1,2}/\d{1,2}/\d{2,4}\s+\d{1,2}:\d{2}"
    r"|^\s*To:\s.*\n\s*cc:",
    re.MULTILINE | re.IGNORECASE,
)
SIGNATURE_MAX_LINES = 6
SIGNATURE_MIN_SHARE = 0.10
SIGNATURE_MIN_COUNT = 3


def _norm_line(line: str) -> str:
    return " ".join(line.split()).lower()


def repeated_suffix_lengths(texts: list[str]) -> list[int]:
    """Per text, how many trailing lines form this author's repeated signature block.

    A trailing block of 1..SIGNATURE_MAX_LINES lines counts as a signature when the same
    (whitespace/case-normalized) block ends at least SIGNATURE_MIN_SHARE of the author's
    texts and at least SIGNATURE_MIN_COUNT of them. The longest qualifying block is removed.
    """
    lines = [[ln for ln in t.split("\n")] for t in texts]
    counts: Counter[tuple[str, ...]] = Counter()
    for ls in lines:
        nonblank = [_norm_line(x) for x in ls if x.strip()]
        for n in range(1, min(SIGNATURE_MAX_LINES, len(nonblank) - 1) + 1):
            counts[tuple(nonblank[-n:])] += 1
    need = max(SIGNATURE_MIN_COUNT, SIGNATURE_MIN_SHARE * len(texts))
    out: list[int] = []
    for ls in lines:
        nonblank_idx = [i for i, x in enumerate(ls) if x.strip()]
        cut = 0
        for n in range(min(SIGNATURE_MAX_LINES, len(nonblank_idx) - 1), 0, -1):
            block = tuple(_norm_line(ls[i]) for i in nonblank_idx[-n:])
            if counts[block] >= need:
                cut = len(ls) - nonblank_idx[-n]
                break
        out.append(cut)
    return out


_SUBJECT_PREFIX = re.compile(r"^\s*((re|fw|fwd)\s*:\s*)+", re.IGNORECASE)


def authored_text(body: str) -> str:
    """Body with quoted/forwarded material removed (see module docstring)."""
    body = body.replace("\r\n", "\n").replace("\r", "\n")
    m = _QUOTE_START.search(body)
    if m:
        body = body[: m.start()]
    kept = [line for line in body.split("\n") if not line.lstrip().startswith(">")]
    return "\n".join(kept).strip()


def thread_id(subject: str | None) -> str | None:
    if not subject:
        return None
    norm = " ".join(_SUBJECT_PREFIX.sub("", subject).lower().split())
    return f"subj:{norm}" if norm else None


def _plain_body(msg: EmailMessage) -> str | None:
    part = msg.get_body(preferencelist=("plain",))
    if part is None:
        return None
    try:
        content = part.get_content()
    except (LookupError, ValueError):
        return None
    return content if isinstance(content, str) else None


class EnronEmailAdapter(BaseAdapter):
    dataset_id = "enron_email"
    author_id_semantics = (
        "Enron mailbox (one employee's sent mail, filtered to their own From address); "
        "assistants may occasionally send as the owner"
    )

    def __init__(
        self,
        root: Path,
        *,
        audit_config: AuditConfig | None = None,
        dataset_version: str | None = None,
        source_rights_decision_id: str | None = None,
        quote_rules: str = "v1",
    ) -> None:
        super().__init__(
            audit_config=audit_config,
            dataset_version=dataset_version,
            source_rights_decision_id=source_rights_decision_id,
        )
        self.root = root
        # v1 = original line-start rules (kept so existing runs rebuild identically).
        # v2 = whitespace-tolerant rules from textstyle_core.ingest.importers: fixes indented
        # "Original Message" headers leaking quoted replies (~6.8% of sent mail, 2026-11-24).
        if quote_rules not in ("v1", "v2"):
            raise ValueError("quote_rules must be 'v1' or 'v2'")
        self.quote_rules = quote_rules

    def _owner_texts(
        self, parsed: list[EmailMessage], owner: str, seen: set[str], counts: Counter[str]
    ) -> list[tuple[EmailMessage, str, str]]:
        """The owner's sent messages, once each by Message-ID, with quoted text removed."""
        clean = strip_email_body if self.quote_rules == "v2" else authored_text
        kept: list[tuple[EmailMessage, str, str]] = []
        for msg in parsed:
            if parseaddr(str(msg["From"] or ""))[1].lower() != owner:
                counts["not_from_owner"] += 1
                continue
            mid = str(msg["Message-ID"] or "").strip()
            if not mid or mid in seen:
                counts["duplicate_or_missing_id"] += 1
                continue
            seen.add(mid)
            body = _plain_body(msg)
            text = clean(body) if body is not None else ""
            if not text:
                counts["empty_after_quote_strip"] += 1
                continue
            kept.append((msg, mid, text))
        return kept

    def _user_dirs(self) -> list[Path]:
        maildir = self.root / "maildir"
        if not maildir.is_dir():
            raise FileNotFoundError("missing Enron maildir under the configured source")
        return sorted(p for p in maildir.iterdir() if p.is_dir())

    def _read_raw(self) -> Iterator[Message]:
        counts: Counter[str] = Counter()
        seen: set[str] = set()
        for user in self._user_dirs():
            parsed = _sent_mail(user)
            froms = Counter(parseaddr(str(m["From"] or ""))[1].lower() for m in parsed)
            froms.pop("", None)
            if not froms:
                counts["users_without_sent_mail"] += 1
                continue
            owner = froms.most_common(1)[0][0]
            kept = self._owner_texts(parsed, owner, seen, counts)
            cuts = repeated_suffix_lengths([t for _, _, t in kept])
            for (msg, mid, text), cut in zip(kept, cuts, strict=True):
                if cut:
                    counts["signature_blocks_stripped"] += 1
                    text = "\n".join(text.split("\n")[:-cut]).strip()
                if not text:
                    counts["empty_after_signature_strip"] += 1
                    continue
                yield _message(user.name, msg, mid, text)
        for reason, n in sorted(counts.items()):
            self._read_warnings.append(f"skipped {n} message(s): {reason}")


def _sent_mail(user: Path) -> list[EmailMessage]:
    """Every message in a user's sent folders, in path order."""
    parsed: list[EmailMessage] = []
    for folder in SENT_FOLDERS:
        d = user / folder
        if not d.is_dir():
            continue
        for f in sorted(d.rglob("*")):
            if not f.is_file():
                continue
            with f.open("rb") as fh:
                msg = email.message_from_binary_file(fh, policy=policy.default)
            if isinstance(msg, EmailMessage):
                parsed.append(msg)
    return parsed


def _message(author: str, msg: EmailMessage, mid: str, text: str) -> Message:
    try:
        ts = parsedate_to_datetime(str(msg["Date"])) if msg["Date"] else None
    except (TypeError, ValueError):
        ts = None
    return Message(
        message_id=mid,
        author_id=author,
        conversation_id=thread_id(str(msg["Subject"] or "")),
        platform="email",
        timestamp_utc=ts,
        text=text,
        topic=None,
    )
