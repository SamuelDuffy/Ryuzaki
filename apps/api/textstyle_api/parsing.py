"""TEMPORARY chat parser. Replace with the W1-B parser once it lands.

Swap point: `ChatParser` (one method). Routes only call `parser.parse(...)`.
This stand-in handles just the two synthetic fixture formats:
- TXT: one `[YYYY-MM-DD HH:MM:SS] Speaker: text` per line.
- JSON: array of `{speaker, content, timestamp?, conversation_id?}`.
It does NOT handle multiline TXT messages, system/bot/media/quote lines, other
timestamp formats or language detection. Lines it can't read are only counted.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol

from .transport import ChatFormat


class ParseError(Exception):
    """Unusable contents. `reason` is a fixed code, never user content."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class ParsedMessage:
    speaker: str
    text: str = field(repr=False)
    timestamp_utc: datetime | None


@dataclass(frozen=True)
class ParsedChat:
    format: ChatFormat
    messages: list[ParsedMessage]
    n_unparsed_lines: int
    excluded_reason_counts: dict[str, int]


class ChatParser(Protocol):
    version: str

    def parse(self, data: bytes, fmt: ChatFormat) -> ParsedChat: ...


_TXT_LINE = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\] ([^:]+?): (.*)$")


def _parse_ts(value: object, fmt: str) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value, fmt).replace(tzinfo=UTC)
    except ValueError:
        return None


class TemporaryChatParser:
    version = "api-temp-parser-0"

    def parse(self, data: bytes, fmt: ChatFormat) -> ParsedChat:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ParseError("not_utf8") from None
        text = text.replace("\r\n", "\n")
        return self._parse_json(text) if fmt == "json" else self._parse_txt(text)

    def _parse_txt(self, text: str) -> ParsedChat:
        messages: list[ParsedMessage] = []
        unparsed = 0
        excluded: dict[str, int] = {}
        for line in text.split("\n"):
            if not line.strip():
                continue
            m = _TXT_LINE.match(line)
            if m is None:
                unparsed += 1
                continue
            ts, speaker, body = m.groups()
            if not body.strip():
                excluded["empty"] = excluded.get("empty", 0) + 1
                continue
            messages.append(ParsedMessage(speaker, body, _parse_ts(ts, "%Y-%m-%d %H:%M:%S")))
        return ParsedChat("txt", messages, unparsed, excluded)

    def _parse_json(self, text: str) -> ParsedChat:
        if not text.strip():
            return ParsedChat("json", [], 0, {})
        try:
            rows = json.loads(text)
        except json.JSONDecodeError:
            raise ParseError("invalid_json") from None
        if not isinstance(rows, list):
            raise ParseError("json_not_array")
        messages: list[ParsedMessage] = []
        unparsed = 0
        excluded: dict[str, int] = {}
        for row in rows:
            if not isinstance(row, dict):
                unparsed += 1
                continue
            speaker, content = row.get("speaker"), row.get("content")
            if not isinstance(speaker, str) or not speaker or not isinstance(content, str):
                unparsed += 1
                continue
            if not content.strip():
                excluded["empty"] = excluded.get("empty", 0) + 1
                continue
            ts = _parse_ts(row.get("timestamp"), "%Y-%m-%dT%H:%M:%SZ")
            messages.append(ParsedMessage(speaker, content, ts))
        return ParsedChat("json", messages, unparsed, excluded)
