"""Importers for common real-world exports -> ParseResult (same shape as parsers.py).

Formats (auto-detected by `detect_format`, or chosen explicitly):
- ``whatsapp_txt``: WhatsApp "Export chat" text. Android ``31/12/20, 21:41 - Name: text`` and
  iOS ``[31/12/2020, 21:41:05] Name: text``. Day/month order is inferred from the file (any
  first field > 12 means day-first; otherwise month-first). Lines without ``Name:`` after the
  header are system notices and are skipped. Continuation lines join the previous message.
- ``slack_export``: an unzipped Slack export directory (``users.json`` + one folder per
  channel of daily JSON arrays). Message subtypes (joins, bots, edits) are skipped.
  conversation_id = channel, or channel/thread for threaded replies.
- ``discord_json``: DiscordChatExporter JSON (``{"channel": ..., "messages": [...]}``). Bot
  authors are skipped. conversation_id = channel id. The account is (``author.id``, name).
- ``telegram_json``: Telegram Desktop "Export chat history" JSON. Service messages are
  skipped; rich-text entity lists are flattened to plain text. The account is (``from_id``,
  ``from``).

Discord and Telegram: when two accounts of one export share a display name (different native
ids, or one with and one without an id), each one with an id is named with a short id suffix,
``Name (id …1234)``, so they stay two speakers everywhere a speaker is chosen by name. An
export with no such collision keeps exactly the speaker names it had before. A message without
a native id keeps the display name alone (`identity_basis` "display_name_only").
- ``email``: ``.mbox`` files or single ``.eml`` files. The speaker is the From address
  (lowercased). The text is the plain-text body with quoted replies (``>`` lines,
  "On ... wrote:" blocks, "-----Original Message-----" and forwarded sections) and the
  signature (after a ``-- `` line) removed, because those are someone else's words or
  boilerplate, not the sender's style. conversation_id = the thread root (References /
  In-Reply-To), else the normalized subject.
- ``mapped``: any JSON array / JSON Lines / CSV with a caller-supplied field mapping, e.g.
  ``{"speaker": "from.name", "text": "body", "timestamp": "ts", "conversation_id": "thread"}``
  (dotted paths into nested objects). This is the hook for agent-proposed mappings: the
  agent proposes the mapping, this deterministic code applies it.

All text goes through the style-preserving view. Errors carry positions only, never content.
"""

from __future__ import annotations

import csv
import email
import email.policy
import io
import json
import mailbox
import re
from collections.abc import Iterable, Mapping
from dataclasses import replace
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path
from typing import Any, Literal

from textstyle_core.normalize import style_view
from textstyle_core.schemas.relationships import ConversationKind, RecipientField

from .parsers import (
    MessageRecipients,
    ParseConfig,
    ParseError,
    ParseResult,
    RawMessage,
    Recipient,
    TimeBasis,
    _check_count,
    _parse_iso_basis,
)

ImportFormat = Literal[
    "whatsapp_txt", "slack_export", "discord_json", "telegram_json", "email", "mapped"
]

# ---------------------------------------------------------------- WhatsApp
_WA_ANDROID = re.compile(
    r"^(\d{1,2})/(\d{1,2})/(\d{2,4}),? (\d{1,2}):(\d{2})(?::(\d{2}))?\s*([AaPp][Mm])? - (.*)$"
)
_WA_IOS = re.compile(
    r"^‎?\[(\d{1,2})/(\d{1,2})/(\d{2,4}),? (\d{1,2}):(\d{2})(?::(\d{2}))?\s*([AaPp][Mm])?\] (.*)$"
)
_WA_SPEAKER = re.compile(r"^([^:]{1,80}?): (.*)$", re.DOTALL)


def _wa_header(line: str) -> re.Match[str] | None:
    return _WA_ANDROID.match(line) or _WA_IOS.match(line)


def _wa_time(m: re.Match[str], day_first: bool) -> datetime | None:
    a, b, y, h, mi, s, ampm = m.group(1, 2, 3, 4, 5, 6, 7)
    day, month = (int(a), int(b)) if day_first else (int(b), int(a))
    year = int(y) + (2000 if len(y) == 2 else 0)
    hour = int(h)
    if ampm:
        hour = hour % 12 + (12 if ampm.lower() == "pm" else 0)
    try:
        return datetime(year, month, day, hour, int(mi), int(s or 0), tzinfo=UTC)
    except ValueError:
        return None


def import_whatsapp(data: str, *, source_id: str, config: ParseConfig | None = None) -> ParseResult:
    cfg = config or ParseConfig()
    lines = style_view(data).split("\n")
    headers = [m for line in lines if (m := _wa_header(line))]
    day_first = any(int(m.group(1)) > 12 for m in headers)
    msgs: list[RawMessage] = []
    cur: dict[str, Any] | None = None
    unparsed = skipped = 0

    def flush() -> None:
        if cur is not None:
            msgs.append(
                RawMessage(
                    index=len(msgs),
                    speaker=cur["speaker"],
                    text="\n".join(cur["text"]),
                    timestamp_utc=cur["ts"],
                    conversation_id=source_id,
                    time_basis="zoneless" if cur["ts"] is not None else "unreadable",
                )
            )

    for line in lines:
        m = _wa_header(line)
        if m is None:
            if cur is not None:
                cur["text"].append(line)
            elif line.strip():
                unparsed += 1
            continue
        flush()
        cur = None
        sm = _WA_SPEAKER.match(m.group(8))
        if sm is None:  # system notice ("Messages are end-to-end encrypted", joins, ...)
            skipped += 1
            continue
        cur = {"speaker": sm.group(1).strip(), "text": [sm.group(2)], "ts": _wa_time(m, day_first)}
    flush()
    _check_count(len(msgs), cfg)
    return ParseResult(source_id, "json_chat", tuple(msgs), unparsed + skipped, 0)


# ---------------------------------------------------------------- Slack / Discord / Telegram
def _ts_from_epoch(value: object) -> datetime | None:
    try:
        return datetime.fromtimestamp(float(str(value)), tz=UTC)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def import_slack(root: Path, *, source_id: str, config: ParseConfig | None = None) -> ParseResult:
    cfg = config or ParseConfig()
    users: dict[str, str] = {}
    users_path = root / "users.json"
    if users_path.is_file():
        for u in json.loads(users_path.read_text(encoding="utf-8")):
            if isinstance(u, dict) and isinstance(u.get("id"), str):
                prof = u.get("profile") if isinstance(u.get("profile"), dict) else {}
                users[u["id"]] = str(u.get("name") or (prof or {}).get("real_name") or u["id"])
    msgs: list[RawMessage] = []
    skipped = bad_ts = 0
    for chan in sorted(p for p in root.iterdir() if p.is_dir()):
        for day in sorted(chan.glob("*.json")):
            items = json.loads(day.read_text(encoding="utf-8"))
            if not isinstance(items, list):
                raise ParseError(f"{chan.name}/{day.name}: expected a JSON array")
            for it in items:
                if not isinstance(it, dict) or it.get("type") != "message" or it.get("subtype"):
                    skipped += 1
                    continue
                user, text = it.get("user"), it.get("text")
                if not isinstance(user, str) or not isinstance(text, str) or not text.strip():
                    skipped += 1
                    continue
                ts = _ts_from_epoch(it.get("ts"))
                bad_ts += ts is None
                thread = it.get("thread_ts")
                is_reply = bool(thread) and thread != it.get("ts")
                conv = f"{chan.name}/{thread}" if is_reply else chan.name
                msgs.append(
                    RawMessage(
                        index=len(msgs),
                        speaker=style_view(users.get(user, user)),
                        text=style_view(text),
                        timestamp_utc=ts,
                        conversation_id=conv,
                        source_message_id=f"{chan.name}/{it.get('ts')}" if it.get("ts") else None,
                        reply_to=f"{chan.name}/{thread}" if is_reply else None,
                        time_basis="epoch" if ts is not None else "unreadable",
                    )
                )
    _check_count(len(msgs), cfg)
    return ParseResult(source_id, "json_chat", tuple(msgs), skipped, bad_ts)


# DiscordChatExporter `channel.type` values that state the conversation kind. Announcement
# (news) channels, categories and unknown values state none: no edge is derived from them.
_DISCORD_KINDS: dict[str, ConversationKind] = {
    "DirectTextChat": "direct",
    "DirectGroupTextChat": "group",
    "GuildTextChat": "group",
    "GuildVoiceChat": "group",
    "GuildPublicThread": "group",
    "GuildPrivateThread": "group",
}


def import_discord(data: str, *, source_id: str, config: ParseConfig | None = None) -> ParseResult:
    cfg = config or ParseConfig()
    payload = _json(data)
    if not isinstance(payload, dict) or not isinstance(payload.get("messages"), list):
        raise ParseError("expected a DiscordChatExporter object with a 'messages' array")
    chan = payload.get("channel") if isinstance(payload.get("channel"), dict) else {}
    conv = str((chan or {}).get("id") or source_id)
    kind = _DISCORD_KINDS.get(str((chan or {}).get("type")))
    msgs: list[RawMessage] = []
    skipped = bad_ts = 0
    for i, it in enumerate(payload["messages"]):
        author = it.get("author") if isinstance(it, dict) else None
        content = it.get("content") if isinstance(it, dict) else None
        if not isinstance(author, dict) or not isinstance(content, str):
            raise ParseError(f"message {i}: missing author object or content string")
        if author.get("isBot") or not content.strip():
            skipped += 1
            continue
        ts, basis = _parse_iso_basis(it.get("timestamp"))
        bad_ts += basis == "unreadable"
        name = author.get("name") or author.get("nickname") or author.get("id")
        native = author.get("id")
        ref = it.get("reference") if isinstance(it.get("reference"), dict) else {}
        msgs.append(
            RawMessage(
                index=len(msgs),
                speaker=style_view(str(name)),
                speaker_id=None if native in (None, "") else str(native),
                text=style_view(content),
                timestamp_utc=ts,
                conversation_id=conv,
                source_message_id=str(it["id"]) if it.get("id") is not None else None,
                reply_to=str(ref["messageId"]) if (ref or {}).get("messageId") else None,
                time_basis=basis,
                conversation_kind=kind,
            )
        )
    _check_count(len(msgs), cfg)
    return ParseResult(source_id, "json_chat", _label_same_names(msgs), skipped, bad_ts)


def _telegram_text(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(
            part if isinstance(part, str) else str(part.get("text", ""))
            for part in value
            if isinstance(part, (str, dict))
        )
    return ""


# Telegram Desktop export top-level `type` values that state the conversation kind. Channels
# (broadcast), saved messages and bot chats state none.
_TELEGRAM_KINDS: dict[str, ConversationKind] = {
    "personal_chat": "direct",
    "private_group": "group",
    "private_supergroup": "group",
    "public_supergroup": "group",
}


def import_telegram(data: str, *, source_id: str, config: ParseConfig | None = None) -> ParseResult:
    cfg = config or ParseConfig()
    payload = _json(data)
    if not isinstance(payload, dict) or not isinstance(payload.get("messages"), list):
        raise ParseError("expected a Telegram export object with a 'messages' array")
    conv = str(payload.get("id") or source_id)
    kind = _TELEGRAM_KINDS.get(str(payload.get("type")))
    msgs: list[RawMessage] = []
    skipped = bad_ts = 0
    for it in payload["messages"]:
        if not isinstance(it, dict) or it.get("type") != "message" or not it.get("from"):
            skipped += 1
            continue
        text = _telegram_text(it.get("text"))
        if not text.strip():
            skipped += 1
            continue
        ts, basis = _parse_iso_basis(it.get("date"))
        bad_ts += basis == "unreadable"
        native = it.get("from_id")
        msgs.append(
            RawMessage(
                index=len(msgs),
                speaker=style_view(str(it["from"])),
                speaker_id=None if native in (None, "") else str(native),
                text=style_view(text),
                timestamp_utc=ts,
                conversation_id=conv,
                source_message_id=str(it["id"]) if it.get("id") is not None else None,
                reply_to=str(it["reply_to_message_id"]) if it.get("reply_to_message_id") else None,
                time_basis=basis,
                conversation_kind=kind,
            )
        )
    _check_count(len(msgs), cfg)
    return ParseResult(source_id, "json_chat", _label_same_names(msgs), skipped, bad_ts)


def account_labels(accounts: Iterable[tuple[str, str | None]]) -> dict[tuple[str, str], str]:
    """Speaker names for the (display name, native id) accounts of one export that need one.
    When one display name belongs to more than one account, every account of it with a native
    id is named `Name (id …<suffix>)`, the suffix being the shortest tail (4 characters or
    more) that tells its id apart from the others of that name and takes no name already in
    use, or else the whole id. The account without an id (if any) keeps the bare name, as does
    every account whose name is its own. Only renamed accounts are in the result."""
    ids_by_name: dict[str, dict[str | None, None]] = {}
    for name, native in accounts:
        ids_by_name.setdefault(name, {})[native] = None
    taken = set(ids_by_name)
    labels: dict[tuple[str, str], str] = {}
    for name, ids in ids_by_name.items():
        if len(ids) < 2:
            continue
        native_ids = [i for i in ids if i is not None]
        for i in native_ids:
            labels[(name, i)] = _id_label(name, i, native_ids, taken)
    return labels


def _label_same_names(msgs: list[RawMessage]) -> tuple[RawMessage, ...]:
    """Each account its own speaker name (`account_labels`). Nothing changes without a
    same-name collision, so such exports keep their speaker names and groupings."""
    labels = account_labels((m.speaker, m.speaker_id) for m in msgs)
    if not labels:
        return tuple(msgs)
    return tuple(
        m
        if m.speaker_id is None
        else replace(m, speaker=labels.get((m.speaker, m.speaker_id), m.speaker))
        for m in msgs
    )


_ID_PREFIX = re.compile(r"[A-Za-z]+(\d+)")
"""Telegram ids carry a kind prefix (`user123`): the suffix is taken from the digits."""


def _id_label(name: str, native_id: str, same_name: list[str], taken: set[str]) -> str:
    def digits(i: str) -> str:
        m = _ID_PREFIX.fullmatch(i)
        return m.group(1) if m else i

    core, others = digits(native_id), [digits(o) for o in same_name]
    # All the digits may be shown after a stripped prefix; otherwise "…" always hides some.
    for n in range(min(4, len(core)), len(core) + (core != native_id)):
        tail = core[-n:]
        label = f"{name} (id …{tail})"
        if sum(o.endswith(tail) for o in others) == 1 and label not in taken:
            break
    else:
        label = f"{name} (id {native_id})"
    taken.add(label)
    return label


# ---------------------------------------------------------------- Email
# Start of material the sender did not write in this message (searched over the whole body;
# everything from the earliest match on is cut). Union of common client formats and the Enron
# benchmark adapter's rules, tolerant of leading whitespace (indented Outlook headers are
# common: validated on Enron, scripts/validate_normalizer.py).
_QUOTE_START = re.compile(
    r"^\s*-{2,}\s*Original Message\s*-{2,}"
    r"|^\s*-{2,}\s*Forwarded (?:by|message)"
    r"|^\s*Begin forwarded message:"
    r"|^\s*On .{0,200}wrote:\s*$"
    r"|^\s*From:\s.+\n\s*(?:Sent|To|Date|Subject):"
    r"|^.{1,120}\son\s\d{1,2}/\d{1,2}/\d{2,4}\s+\d{1,2}:\d{2}"  # Lotus Notes reply header
    r"|^\s*To:\s.*\n\s*cc:"
    r"|^--\s?$",  # signature delimiter
    re.MULTILINE | re.IGNORECASE,
)
_SUBJECT_PREFIX = re.compile(r"^\s*((re|fw|fwd|aw|sv)\s*:\s*)+", re.IGNORECASE)


def strip_email_body(body: str) -> str:
    """Keep only the sender's own words: cut at the earliest quote/forward/reply-header marker
    or signature delimiter, and drop '>'-quoted lines. (Repeated per-sender signatures without
    a delimiter are removed afterwards by `clean_sender_bodies`.)"""
    body = body.replace("\r\n", "\n").replace("\r", "\n")
    m = _QUOTE_START.search(body)
    if m:
        body = body[: m.start()]
    return "\n".join(ln for ln in body.split("\n") if not ln.lstrip().startswith(">")).strip()


SIGNATURE_MAX_LINES = 6
SIGNATURE_MIN_SHARE = 0.10
SIGNATURE_MIN_COUNT = 3


def _norm_line(line: str) -> str:
    return " ".join(line.split()).lower()


def clean_sender_bodies(texts: list[str]) -> list[str]:
    """Remove each sender's repeated trailing block (sign-off, name, title, phone).

    A trailing block of 1..6 non-blank lines counts as a signature when the same
    (whitespace/case-normalized) block ends >= 10% and >= 3 of this sender's texts; the longest
    such block is removed. Same rule as the Enron benchmark adapter, so a fixed signature cannot
    inflate same-author similarity. Pass ALL texts of ONE sender."""
    lines = [t.split("\n") for t in texts]
    counts: dict[tuple[str, ...], int] = {}
    for ls in lines:
        nonblank = [_norm_line(x) for x in ls if x.strip()]
        for n in range(1, min(SIGNATURE_MAX_LINES, len(nonblank) - 1) + 1):
            block = tuple(nonblank[-n:])
            counts[block] = counts.get(block, 0) + 1
    need = max(SIGNATURE_MIN_COUNT, SIGNATURE_MIN_SHARE * len(texts))
    out: list[str] = []
    for ls in lines:
        idx = [i for i, x in enumerate(ls) if x.strip()]
        keep = len(ls)
        for n in range(min(SIGNATURE_MAX_LINES, len(idx) - 1), 0, -1):
            if counts.get(tuple(_norm_line(ls[i]) for i in idx[-n:]), 0) >= need:
                keep = idx[-n]
                break
        out.append("\n".join(ls[:keep]).strip())
    return out


def _plain_body(msg: EmailMessage) -> str | None:
    part = msg.get_body(preferencelist=("plain",))
    if part is None:
        return None
    try:
        content = part.get_content()
    except (LookupError, ValueError):
        return None
    return content if isinstance(content, str) else None


def _thread_id(msg: EmailMessage) -> str | None:
    refs = str(msg.get("References") or "").split()
    if refs:
        return refs[0]
    irt = str(msg.get("In-Reply-To") or "").strip()
    if irt:
        return irt
    subject = _SUBJECT_PREFIX.sub("", str(msg.get("Subject") or "")).strip().lower()
    return f"subject:{subject}" if subject else None


_RECIPIENT_FIELDS: tuple[RecipientField, ...] = ("To", "Cc", "Bcc")


def _recipients(msg: EmailMessage) -> MessageRecipients | None:
    """The explicit recipients the message itself states (To, Cc and, only if the stored message
    has one, Bcc). Address: local part as written, domain case-folded; display name kept apart.
    Anything not a plain single address is counted as unreadable and never guessed: a group
    (even one that lists members), a header with parse defects, an address without a local part
    or a domain. A repeated address is one entry, the header fields merged. None: no recipient
    header at all."""
    entries: dict[str, tuple[list[RecipientField], str | None]] = {}
    unreadable = duplicates = 0
    seen_header = False
    for name in _RECIPIENT_FIELDS:
        for header in msg.get_all(name) or []:
            seen_header = True
            groups = getattr(header, "groups", None)
            if groups is None or getattr(header, "defects", None):
                unreadable += 1
                continue
            for group in groups:
                if group.display_name is not None:  # a named group, however many members
                    unreadable += 1
                    continue
                for a in group.addresses:
                    if not a.username or not a.domain:
                        unreadable += 1
                        continue
                    addr = f"{a.username}@{a.domain.casefold()}"
                    if addr in entries:
                        duplicates += 1
                        if name not in entries[addr][0]:
                            entries[addr][0].append(name)
                    else:
                        entries[addr] = ([name], a.display_name or None)
    if not seen_header:
        return None
    return MessageRecipients(
        tuple(Recipient(addr, tuple(f), n) for addr, (f, n) in entries.items()),
        n_unreadable=unreadable,
        n_duplicates=duplicates,
    )


def _as_email(data: bytes) -> EmailMessage:
    msg = email.message_from_bytes(data, policy=email.policy.default)
    if not isinstance(msg, EmailMessage):  # policy.default always yields EmailMessage
        raise ParseError("could not parse an email message")
    return msg


def split_mbox(data: bytes) -> list[bytes]:
    """Split an mbox (mboxo/mboxrd) into raw messages, the same rule as `mailbox.mbox`:
    a line starting with ``From `` opens a message. Works in memory (no temp files)."""
    out: list[bytes] = []
    cur: list[bytes] = []
    for line in data.splitlines(keepends=True):
        if line.startswith(b"From "):
            if cur:
                out.append(b"".join(cur))
            cur = []
            continue
        cur.append(line)
    if cur and any(ln.strip() for ln in cur):
        out.append(b"".join(cur))
    return out


def import_email(
    paths: Iterable[Path], *, source_id: str, config: ParseConfig | None = None
) -> ParseResult:
    raw_msgs: list[EmailMessage] = []
    for p in sorted(paths):
        if p.suffix.lower() == ".mbox":
            box = mailbox.mbox(p, factory=None, create=False)
            for boxed in box:
                raw_msgs.append(_as_email(boxed.as_bytes()))
        else:
            raw_msgs.append(_as_email(p.read_bytes()))
    return _import_email_messages(raw_msgs, source_id=source_id, config=config)


def import_email_bytes(
    data: bytes, *, is_mbox: bool, source_id: str, config: ParseConfig | None = None
) -> ParseResult:
    """`import_email` for an in-memory upload: one ``.eml`` message or a whole ``.mbox``."""
    parts = split_mbox(data) if is_mbox else [data]
    return _import_email_messages([_as_email(b) for b in parts], source_id=source_id, config=config)


def _import_email_messages(
    raw_msgs: list[EmailMessage], *, source_id: str, config: ParseConfig | None
) -> ParseResult:
    cfg = config or ParseConfig()
    skipped = bad_ts = 0
    # (sender, stripped text, time, thread, message id, in-reply-to, time basis), in input order.
    rows: list[
        tuple[
            str,
            str,
            datetime | None,
            str | None,
            str | None,
            str | None,
            TimeBasis | None,
            MessageRecipients | None,
        ]
    ] = []
    for m in raw_msgs:
        sender = parseaddr(str(m.get("From") or ""))[1].lower()
        body = _plain_body(m)
        if not sender or not body:
            skipped += 1
            continue
        basis: TimeBasis | None = "offset"
        try:
            ts: datetime | None = parsedate_to_datetime(str(m.get("Date")))
            if ts is not None and ts.tzinfo is None:
                ts = ts.replace(tzinfo=UTC)
                basis = "zoneless"
        except (TypeError, ValueError, IndexError):
            ts = None
        bad_ts += ts is None
        if ts is None:
            basis = None if m.get("Date") is None else "unreadable"
        ts_utc = ts.astimezone(UTC) if ts else None
        mid = str(m.get("Message-ID") or "").strip() or None
        irt = str(m.get("In-Reply-To") or "").strip() or None
        rows.append(
            (
                sender,
                strip_email_body(style_view(body)),
                ts_utc,
                _thread_id(m),
                mid,
                irt,
                basis,
                _recipients(m),
            )
        )
    # Repeated per-sender signatures (no "-- " delimiter in most corporate mail).
    by_sender: dict[str, list[int]] = {}
    for i, row in enumerate(rows):
        by_sender.setdefault(row[0], []).append(i)
    texts = [row[1] for row in rows]
    for idxs in by_sender.values():
        for i, t in zip(idxs, clean_sender_bodies([texts[i] for i in idxs]), strict=True):
            texts[i] = t
    msgs: list[RawMessage] = []
    for (sender, _, ts_utc, thread, mid, irt, basis, recips), text in zip(rows, texts, strict=True):
        if not text:
            skipped += 1
            continue
        msgs.append(
            RawMessage(
                index=len(msgs),
                speaker=sender,
                text=text,
                timestamp_utc=ts_utc,
                conversation_id=thread,
                source_message_id=mid,
                reply_to=irt,
                time_basis=basis,
                recipients=recips,
            )
        )
    _check_count(len(msgs), cfg)
    return ParseResult(source_id, "json_chat", tuple(msgs), skipped, bad_ts)


# --- Mapped (generic) records ---
def _get(obj: object, path: str) -> object:
    cur = obj
    for key in path.split("."):
        if not isinstance(cur, Mapping) or key not in cur:
            return None
        cur = cur[key]
    return cur


def _records(text: str) -> list[object]:
    """A JSON array, JSON Lines, or CSV with a header, as a list of records."""
    if text.startswith("["):
        loaded = _json(text)
        if not isinstance(loaded, list):
            raise ParseError("top-level JSON value must be an array")
        return loaded
    if not text.startswith("{"):
        return list(csv.DictReader(io.StringIO(text)))
    rows: list[object] = []
    for n, line in enumerate(text.split("\n"), 1):
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                raise ParseError(f"invalid JSON Lines record at line {n}") from None
    return rows


def _mapped_time(raw: object) -> tuple[datetime | None, TimeBasis | None]:
    """ISO-8601 or epoch seconds, and how it was read; (None, None) when missing."""
    if raw in (None, ""):
        return None, None
    ts, basis = _parse_iso_basis(raw)
    if ts is not None:
        return ts, basis
    epoch = _ts_from_epoch(raw)
    return (epoch, "epoch") if epoch is not None else (None, "unreadable")


def import_mapped(
    data: str,
    mapping: Mapping[str, str],
    *,
    source_id: str,
    config: ParseConfig | None = None,
) -> ParseResult:
    """`mapping` needs "speaker" and "text"; "timestamp" (ISO-8601 or epoch seconds) and
    "conversation_id" are optional. Input: JSON array, JSON Lines, or CSV with a header."""
    cfg = config or ParseConfig()
    for need in ("speaker", "text"):
        if need not in mapping:
            raise ParseError(f"mapping must name a '{need}' field")
    rows = _records(style_view(data).strip())
    _check_count(len(rows), cfg)
    msgs: list[RawMessage] = []
    skipped = bad_ts = 0
    for row in rows:
        speaker, body = _get(row, mapping["speaker"]), _get(row, mapping["text"])
        if speaker in (None, "") or not isinstance(body, str) or not body.strip():
            skipped += 1
            continue
        raw_ts = _get(row, mapping["timestamp"]) if "timestamp" in mapping else None
        ts, basis = _mapped_time(raw_ts)
        bad_ts += basis == "unreadable"
        conv = _get(row, mapping["conversation_id"]) if "conversation_id" in mapping else None
        msgs.append(
            RawMessage(
                index=len(msgs),
                speaker=style_view(str(speaker)),
                text=style_view(body),
                timestamp_utc=ts,
                conversation_id=None if conv is None else str(conv),
                time_basis=basis,
            )
        )
    return ParseResult(source_id, "json_chat", tuple(msgs), skipped, bad_ts)


# ---------------------------------------------------------------- detection
def _json(data: str) -> object:
    try:
        return json.loads(data)
    except json.JSONDecodeError as exc:
        raise ParseError(f"invalid JSON at line {exc.lineno} column {exc.colno}") from None


def detect_format(path: Path) -> ImportFormat | None:
    """Best-effort format guess from the path and a small prefix of the content."""
    if path.is_dir():
        return "slack_export" if (path / "users.json").is_file() else None
    if path.suffix.lower() in (".mbox", ".eml"):
        return "email"
    head = path.read_text(encoding="utf-8", errors="replace")[:4000]
    return detect_format_from(path.name, head)


def detect_format_from(name: str, head: str) -> ImportFormat | None:
    """`detect_format` for a file name plus the first ~4,000 characters of its content
    (uploads). Directory formats (Slack exports) can't be detected this way."""
    suffix = Path(name).suffix.lower()
    if suffix in (".mbox", ".eml"):
        return "email"
    if suffix == ".txt":
        first = [ln for ln in head.split("\n") if ln.strip()][:20]
        n_wa = sum(1 for ln in first if _wa_header(style_view(ln)))
        if first and n_wa >= max(1, len(first) // 2):
            return "whatsapp_txt"
        return None
    if suffix == ".json":
        if '"guild"' in head and '"messages"' in head:
            return "discord_json"
        if '"messages"' in head and ('"from_id"' in head or '"personal_chat"' in head):
            return "telegram_json"
    return None
