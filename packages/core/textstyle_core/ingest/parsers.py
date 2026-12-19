"""TXT and JSON chat parsers (outline 06.1-06.2).

Supported inputs:

- ``txt_chat``: lines ``[YYYY-MM-DD HH:MM:SS] Speaker: text``. The speaker is
  everything up to the first ``": "`` after the timestamp (so speaker names cannot
  contain ``": "``; message text may contain colons). Lines that do not start with a
  header are continuation lines of the previous message (multi-line messages).
  Non-blank lines before the first header are counted in ``n_unparsed_lines``.
  Timestamps carry no zone and are interpreted as UTC. One file = one
  conversation (``conversation_id = source_id``).
- ``txt_single``: one message per non-blank line, all by one caller-named speaker.
- ``json_chat``: a JSON array of ``{speaker, content, timestamp?, conversation_id?}``.
  Timestamps are ISO-8601; naive values are interpreted as UTC; unparseable values
  become ``None`` and are counted in ``n_bad_timestamps``.

All text goes through the style-preserving view (BOM strip, CRLF -> LF, NFC).
Parse errors never include message content, only positions.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

from textstyle_core.normalize import style_view
from textstyle_core.schemas.account_identity import IdentityBasis
from textstyle_core.schemas.relationships import ConversationKind, RecipientField

ChatFormat = Literal["txt_chat", "txt_single", "json_chat"]
TimeBasis = Literal["offset", "epoch", "zoneless", "unreadable"]
"""How a message's time was read from the source (RawMessage.time_basis):
- ``offset``: the source value carried a UTC offset or zone;
- ``epoch``: epoch seconds (UTC by definition);
- ``zoneless``: the source gave a local time with no zone, read as UTC by the importer's policy;
- ``unreadable``: the source had a value that could not be read (``timestamp_utc`` is None)."""


class ParseError(ValueError):
    """Input rejected. Messages contain positions only, never content."""


@dataclass(frozen=True)
class ParseConfig:
    """Safety limits (outline 06.2 step 3). Defaults are operational limits, not tuned."""

    max_bytes: int = 20_000_000
    max_messages: int = 500_000


@dataclass(frozen=True)
class Recipient:
    """One explicit recipient of an email: the address as the header states it (local part as
    written, domain case-folded) and the header fields that list it."""

    address: str
    fields: tuple[RecipientField, ...]
    display_name: str | None = field(default=None, repr=False)
    """Kept apart from the address; case data, never logged or used for identity."""


@dataclass(frozen=True)
class MessageRecipients:
    """The recipients one message states. Only readable single addresses are entries; a group,
    a malformed header or an address without a domain is counted in `n_unreadable`, never
    guessed. A repeated address is one entry (`n_duplicates` counts the repeats)."""

    recipients: tuple[Recipient, ...]
    n_unreadable: int = 0
    n_duplicates: int = 0


@dataclass(frozen=True)
class RawMessage:
    """One parsed message from any speaker. `text` is the style-preserving view."""

    index: int
    speaker: str
    text: str = field(repr=False)
    timestamp_utc: datetime | None = None
    conversation_id: str | None = None
    source_message_id: str | None = None
    """The platform's own message id, when the export has one (for reply links)."""
    reply_to: str | None = None
    """source_message_id of the message this one replies to, when the export records it."""
    time_basis: TimeBasis | None = field(default=None, compare=False)
    """How `timestamp_utc` was read (see TimeBasis). None: the source had no time value.
    Descriptive metadata only: it never changes `timestamp_utc`, so it is left out of
    equality."""
    conversation_kind: ConversationKind | None = field(default=None, compare=False)
    """The conversation kind the export states explicitly (`direct`: a two-party direct
    conversation, `group`: a multi-party one). None: the export states none the importer
    recognises. Descriptive metadata for relationship edges; left out of equality, and it never
    changes a parsed value (no parser version bump)."""
    recipients: MessageRecipients | None = field(default=None, compare=False)
    """Explicit recipients (email To/Cc/Bcc). None: the importer reads none, or the message has
    no recipient header. Same rule as `conversation_kind`: descriptive metadata only, left out
    of equality, never changes a parsed value, ref or text view."""
    speaker_id: str | None = None
    """The platform's own id of the account that wrote the message, when the export has one.
    The account is then (this id, display name): a same-name pair with different ids is two
    accounts, and `speaker` names each with an id suffix (see importers). Part of equality:
    it changes the account a message belongs to. Never logged."""


def identity_basis(importer: str, raw: RawMessage) -> IdentityBasis:
    """The basis of `raw`'s account in an export read by `importer` (see IdentityBasis)."""
    if raw.speaker_id is not None:
        return "native_id"
    return "email_address" if importer == "email" else "display_name_only"


@dataclass(frozen=True)
class ParseResult:
    source_id: str
    format: ChatFormat
    messages: tuple[RawMessage, ...]
    n_unparsed_lines: int = 0
    n_bad_timestamps: int = 0


_UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")


def decode_input(data: bytes | str, config: ParseConfig | None = None) -> str:
    """Validate size and encoding, return style-view text.

    Accepts UTF-8 (with or without BOM) and UTF-16 with a BOM. Rejects anything
    else, and rejects content containing NUL characters (binary files).
    """
    cfg = config or ParseConfig()
    if isinstance(data, bytes):
        if len(data) > cfg.max_bytes:
            raise ParseError(f"input exceeds max_bytes={cfg.max_bytes}")
        try:
            if data.startswith(_UTF16_BOMS):
                text = data.decode("utf-16")
            else:
                text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ParseError(f"unsupported encoding (invalid byte at {exc.start})") from None
    else:
        if len(data.encode("utf-8", "surrogatepass")) > cfg.max_bytes:
            raise ParseError(f"input exceeds max_bytes={cfg.max_bytes}")
        text = data
    if "\x00" in text:
        raise ParseError("input contains NUL characters (binary content?)")
    return style_view(text)


_HEADER_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\] (.+?):(?: |$)(.*)$")
_HEADER_FMT = "%Y-%m-%d %H:%M:%S"


def _check_count(n: int, cfg: ParseConfig) -> None:
    if n > cfg.max_messages:
        raise ParseError(f"input exceeds max_messages={cfg.max_messages}")


def parse_txt_chat(
    data: bytes | str, *, source_id: str, config: ParseConfig | None = None
) -> ParseResult:
    cfg = config or ParseConfig()
    text = decode_input(data, cfg)
    # Each entry: [speaker, lines, timestamp]
    entries: list[tuple[str, list[str], datetime | None]] = []
    unparsed = bad_ts = 0
    for line in text.split("\n"):
        m = _HEADER_RE.match(line)
        if m:
            try:
                ts: datetime | None = datetime.strptime(m.group(1), _HEADER_FMT).replace(tzinfo=UTC)
            except ValueError:
                ts = None
                bad_ts += 1
            entries.append((m.group(2), [m.group(3)], ts))
            _check_count(len(entries), cfg)
        elif entries:
            entries[-1][1].append(line)
        elif line.strip():
            unparsed += 1
    messages = tuple(
        RawMessage(
            index=i,
            speaker=speaker,
            # A file's trailing newline yields an empty continuation line; drop it.
            text="\n".join(lines).rstrip("\n"),
            timestamp_utc=ts,
            conversation_id=source_id,
            time_basis="zoneless" if ts is not None else "unreadable",
        )
        for i, (speaker, lines, ts) in enumerate(entries)
    )
    return ParseResult(source_id, "txt_chat", messages, unparsed, bad_ts)


def parse_txt_single(
    data: bytes | str, *, speaker: str, source_id: str, config: ParseConfig | None = None
) -> ParseResult:
    """One message per line; blank lines are separators and are skipped."""
    if not speaker:
        raise ParseError("speaker must be non-empty")
    cfg = config or ParseConfig()
    text = decode_input(data, cfg)
    lines = [ln for ln in text.split("\n") if ln.strip()]
    _check_count(len(lines), cfg)
    messages = tuple(RawMessage(index=i, speaker=speaker, text=ln) for i, ln in enumerate(lines))
    return ParseResult(source_id, "txt_single", messages)


def _parse_iso_basis(value: object) -> tuple[datetime | None, TimeBasis | None]:
    """Return (timestamp, how it was read). `None`/missing gives (None, None); anything
    unparseable gives (None, "unreadable"); naive values are read as UTC ("zoneless")."""
    if value is None:
        return None, None
    if not isinstance(value, str):
        return None, "unreadable"
    try:
        ts = datetime.fromisoformat(value)
    except ValueError:
        return None, "unreadable"
    if ts.tzinfo is None:
        return ts.replace(tzinfo=UTC), "zoneless"
    return ts.astimezone(UTC), "offset"


def parse_json_chat(
    data: bytes | str, *, source_id: str, config: ParseConfig | None = None
) -> ParseResult:
    cfg = config or ParseConfig()
    text = decode_input(data, cfg)
    if not text.strip():
        return ParseResult(source_id, "json_chat", ())
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ParseError(f"invalid JSON at line {exc.lineno} column {exc.colno}") from None
    if not isinstance(payload, list):
        raise ParseError("top-level JSON value must be an array")
    _check_count(len(payload), cfg)
    messages: list[RawMessage] = []
    bad_ts = 0
    for i, item in enumerate(payload):
        if not isinstance(item, dict):
            raise ParseError(f"item {i} is not an object")
        speaker, content = item.get("speaker"), item.get("content")
        if not isinstance(speaker, str) or not speaker:
            raise ParseError(f"item {i}: 'speaker' must be a non-empty string")
        if not isinstance(content, str):
            raise ParseError(f"item {i}: 'content' must be a string")
        conv = item.get("conversation_id")
        if conv is not None and not isinstance(conv, str):
            raise ParseError(f"item {i}: 'conversation_id' must be a string or null")
        ts, basis = _parse_iso_basis(item.get("timestamp"))
        bad_ts += basis == "unreadable"
        messages.append(
            RawMessage(
                index=i,
                speaker=style_view(speaker),
                text=style_view(content),
                timestamp_utc=ts,
                conversation_id=conv,
                time_basis=basis,
            )
        )
    return ParseResult(source_id, "json_chat", tuple(messages), 0, bad_ts)


def parse(
    data: bytes | str,
    fmt: ChatFormat,
    *,
    source_id: str,
    speaker: str | None = None,
    config: ParseConfig | None = None,
) -> ParseResult:
    """Dispatch on format. `speaker` is required for (and only used by) ``txt_single``."""
    if fmt == "txt_chat":
        return parse_txt_chat(data, source_id=source_id, config=config)
    if fmt == "json_chat":
        return parse_json_chat(data, source_id=source_id, config=config)
    if speaker is None:
        raise ParseError("txt_single requires an explicit speaker")
    return parse_txt_single(data, speaker=speaker, source_id=source_id, config=config)
