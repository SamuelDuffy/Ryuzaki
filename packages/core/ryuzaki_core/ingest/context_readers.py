"""Context readers (review platform RP06): the serialized relationships a message export holds
beyond the messages the importers read, as metadata only.

For each source record (one email in an mbox, one item of a Telegram or Discord `messages`
array) a reader states, when the source serializes them:
- the record's native id, conversation and reply id (read exactly as the importer reads them);
- the sender label as the importer labels it, plus the native user id (Telegram `from_id`,
  Discord `author.id`) and the email From display name;
- attachments: MIME parts, Telegram `photo` / `file` fields, Discord `attachments`;
- explicit calls: Telegram `phone_call` service records, Discord `Call` messages.

Readers never read message bodies into their output and never decide links: the API resolves
attachment parents by native id inside the exhibit (`schemas.context`). Source fields present
but not interpreted are counted by name. Importers other than email, Telegram and Discord have
no context reader: their support is `unsupported_by_reader`, never "none found".
"""

from __future__ import annotations

import email
import email.policy
import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from email.message import EmailMessage, Message
from email.utils import parseaddr
from typing import Any

from ryuzaki_core.file_checks import Detection, detect_type
from ryuzaki_core.normalize import style_view
from ryuzaki_core.schemas.context import AttachmentBasis, CallBasis, ContentStatus

from .importers import _thread_id, split_mbox
from .parsers import ParseConfig, ParseError, TimeBasis, _parse_iso_basis, decode_input

CONTEXT_READER_VERSION = "1"
CONTEXT_IMPORTERS = ("email", "telegram", "discord")
"""Importers (API format names) with a context reader."""

_NOT_INCLUDED = "(File not included"
_ACTION_NAME = re.compile(r"^[a-z_]{1,40}$")
_TELEGRAM_UNSUPPORTED = (
    "forwarded_from",
    "reactions",
    "edited",
    "poll",
    "location_information",
    "contact_information",
    "sticker_emoji",
    "via_bot",
)
_DISCORD_UNSUPPORTED = ("reactions", "embeds", "stickers", "mentions")


@dataclass(frozen=True)
class SourceAttachment:
    ordinal: int
    basis: AttachmentBasis
    content: ContentStatus
    filename: str | None = field(default=None, repr=False)
    media_type: str | None = None
    n_bytes: int | None = None
    sha256: str | None = None
    file_type: Detection | None = None
    """The content type by signature (file triage), for bytes inside the exhibit only."""


@dataclass(frozen=True)
class SourceCall:
    basis: CallBasis
    native_time: str | None
    time: datetime | None
    time_basis: TimeBasis | None
    duration_s: int | None = None
    outcome: str | None = None
    ended_native_time: str | None = None


@dataclass(frozen=True)
class SourceRecord:
    item: int
    native_id: str | None = None
    conversation_id: str | None = None
    reply_to: str | None = None
    sender_label: str | None = field(default=None, repr=False)
    sender_native_id: str | None = None
    sender_display_name: str | None = field(default=None, repr=False)
    attachments: tuple[SourceAttachment, ...] = ()
    call: SourceCall | None = None


@dataclass(frozen=True)
class ExhibitContext:
    records: tuple[SourceRecord, ...]
    unsupported: tuple[tuple[str, int], ...] = ()
    native_user_ids: bool = False


def _str(value: object, limit: int = 300) -> str | None:
    if value is None or isinstance(value, (dict, list, bool)):
        return None
    s = str(value).strip()
    return s[:limit] if s else None


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _time(value: object) -> tuple[str | None, datetime | None, TimeBasis | None]:
    raw = value[:64] if isinstance(value, str) else None
    ts, basis = _parse_iso_basis(value)
    return raw, ts, basis


# -- email ------------------------------------------------------------------------------------


def _mime_attachment(i: int, part: Message) -> SourceAttachment:
    media_type = part.get_content_type()[:120]
    try:
        filename = part.get_filename()
    except (LookupError, ValueError):  # a malformed parameter: the name is not guessed
        filename = None
    payload = None if part.is_multipart() else part.get_payload(decode=True)
    data = payload if isinstance(payload, bytes) else None
    return SourceAttachment(
        ordinal=i,
        basis="mime_part",
        content="in_source",
        filename=_str(filename),
        media_type=media_type,
        n_bytes=None if data is None else len(data),
        sha256=None if data is None else hashlib.sha256(data).hexdigest(),
        file_type=None if data is None else detect_type(data),
    )


def _email_record(item: int, m: EmailMessage, seen: Counter[str]) -> SourceRecord:
    name, addr = parseaddr(str(m.get("From") or ""))
    try:
        parts = list(m.iter_attachments()) if m.is_multipart() else []
    except (LookupError, ValueError):
        parts = []
    for p in parts:
        if p.get_content_type() == "message/rfc822":
            seen["embedded_message"] += 1
    if m.get_content_type() == "multipart/encrypted":
        seen["encrypted_body"] += 1
    return SourceRecord(
        item=item,
        native_id=str(m.get("Message-ID") or "").strip() or None,
        conversation_id=_thread_id(m),
        reply_to=str(m.get("In-Reply-To") or "").strip() or None,
        sender_label=addr.lower() or None,
        sender_display_name=_str(name),
        attachments=tuple(_mime_attachment(i, p) for i, p in enumerate(parts)),
    )


def _read_email(data: bytes) -> ExhibitContext:
    raw = split_mbox(data) if data.lstrip().startswith(b"From ") else [data]
    seen: Counter[str] = Counter()
    records = []
    for i, b in enumerate(raw):
        msg = email.message_from_bytes(b, policy=email.policy.default)
        if isinstance(msg, EmailMessage):
            records.append(_email_record(i, msg, seen))
    return ExhibitContext(tuple(records), tuple(sorted(seen.items())))


# -- Telegram ---------------------------------------------------------------------------------


def _telegram_attachments(it: dict[str, Any]) -> Iterator[SourceAttachment]:
    n = 0
    for key in ("photo", "file"):
        value = it.get(key)
        if not isinstance(value, str) or not value:
            continue
        missing = value.startswith(_NOT_INCLUDED)
        name = it.get("file_name") if key == "file" else None
        yield SourceAttachment(
            ordinal=n,
            basis="telegram_media",
            content="not_included" if missing else "referenced",
            filename=_str(name) or (None if missing else _str(value.rsplit("/", 1)[-1])),
            media_type=_str(it.get("mime_type"), 120) if key == "file" else None,
            n_bytes=_int(it.get("file_size" if key == "file" else "photo_file_size")),
        )
        n += 1


def _telegram_record(item: int, it: dict[str, Any], conv: str, seen: Counter[str]) -> SourceRecord:
    for key in _TELEGRAM_UNSUPPORTED:
        if it.get(key):
            seen[key] += 1
    native = _str(it.get("id"))
    raw, ts, basis = _time(it.get("date"))
    if it.get("type") == "service":
        action = it.get("action")
        if action != "phone_call":
            if isinstance(action, str) and _ACTION_NAME.match(action):
                seen[f"service:{action}"] += 1
            return SourceRecord(item=item, native_id=native, conversation_id=conv)
        actor = it.get("actor")
        call = SourceCall(
            basis="telegram_phone_call",
            native_time=raw,
            time=ts,
            time_basis=basis,
            duration_s=_int(it.get("duration_seconds")),
            outcome=_str(it.get("discard_reason"), 40),
        )
        return SourceRecord(
            item=item,
            native_id=native,
            conversation_id=conv,
            sender_label=style_view(str(actor)) if actor else None,
            sender_native_id=_str(it.get("actor_id")),
            call=call,
        )
    sender = it.get("from")
    return SourceRecord(
        item=item,
        native_id=native,
        conversation_id=conv,
        reply_to=_str(it.get("reply_to_message_id")),
        sender_label=style_view(str(sender)) if sender else None,
        sender_native_id=_str(it.get("from_id")),
        attachments=tuple(_telegram_attachments(it)),
    )


def _read_telegram(payload: dict[str, Any], source_id: str) -> ExhibitContext:
    conv = str(payload.get("id") or source_id)
    seen: Counter[str] = Counter()
    records = tuple(
        _telegram_record(i, it, conv, seen)
        for i, it in enumerate(payload["messages"])
        if isinstance(it, dict)
    )
    return ExhibitContext(records, tuple(sorted(seen.items())), native_user_ids=True)


# -- Discord ----------------------------------------------------------------------------------


def _discord_attachments(it: dict[str, Any]) -> tuple[SourceAttachment, ...]:
    items = it.get("attachments")
    if not isinstance(items, list):
        return ()
    return tuple(
        SourceAttachment(
            ordinal=i,
            basis="discord_attachment",
            content="referenced",
            filename=_str(a.get("fileName")),
            n_bytes=_int(a.get("fileSizeBytes")),
        )
        for i, a in enumerate(x for x in items if isinstance(x, dict))
    )


def _discord_record(item: int, it: dict[str, Any], conv: str, seen: Counter[str]) -> SourceRecord:
    for key in _DISCORD_UNSUPPORTED:
        if it.get(key):
            seen[key] += 1
    author = it.get("author") if isinstance(it.get("author"), dict) else {}
    name = (author or {}).get("name") or (author or {}).get("nickname") or (author or {}).get("id")
    ref = it.get("reference") if isinstance(it.get("reference"), dict) else {}
    call = None
    if it.get("type") == "Call":
        raw, ts, basis = _time(it.get("timestamp"))
        ended = it.get("callEndedTimestamp")
        call = SourceCall(
            basis="discord_call",
            native_time=raw,
            time=ts,
            time_basis=basis,
            ended_native_time=ended[:64] if isinstance(ended, str) else None,
        )
    return SourceRecord(
        item=item,
        native_id=_str(it.get("id")),
        conversation_id=conv,
        reply_to=_str((ref or {}).get("messageId")),
        sender_label=style_view(str(name)) if name else None,
        sender_native_id=_str((author or {}).get("id")),
        attachments=_discord_attachments(it),
        call=call,
    )


def _read_discord(payload: dict[str, Any], source_id: str) -> ExhibitContext:
    chan = payload.get("channel") if isinstance(payload.get("channel"), dict) else {}
    conv = str((chan or {}).get("id") or source_id)
    seen: Counter[str] = Counter()
    records = tuple(
        _discord_record(i, it, conv, seen)
        for i, it in enumerate(payload["messages"])
        if isinstance(it, dict)
    )
    return ExhibitContext(records, tuple(sorted(seen.items())), native_user_ids=True)


# -- dispatch ---------------------------------------------------------------------------------


def read_context(
    importer: str, data: bytes, *, source_id: str, config: ParseConfig | None = None
) -> ExhibitContext | None:
    """The exhibit's serialized context, or None when the importer has no context reader.
    Raises `ParseError` (positions only) when bytes the importer read are not the expected
    export shape."""
    if importer == "email":
        return _read_email(data)
    if importer not in ("telegram", "discord"):
        return None
    try:
        payload = json.loads(decode_input(data, config or ParseConfig()))
    except json.JSONDecodeError as exc:
        raise ParseError(f"invalid JSON at line {exc.lineno} column {exc.colno}") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("messages"), list):
        raise ParseError("expected an export object with a 'messages' array")
    if importer == "telegram":
        return _read_telegram(payload, source_id)
    return _read_discord(payload, source_id)
