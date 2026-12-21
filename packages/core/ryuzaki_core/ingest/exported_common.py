"""Shared pieces of the exported-artifact parsers (plist, registry hive, MFT).

The parsers take `bytes` (immutable: nothing can be written back to the exhibit), keep every
entry's absolute byte span, and record parse errors as data with their offset. Decoded text
is kept beside the listing (`Parsed.decoded`) and never placed in it, so only the audited byte
view can return it.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from ..schemas.exported_artifacts import (
    ENTRY_MAX,
    ArtifactFormat,
    ParsedEntry,
    ParseIssue,
    ParserName,
    RawField,
    Scalar,
    TimeBasis,
    TimeField,
    ValueKind,
)

FILETIME_EPOCH = datetime(1601, 1, 1, tzinfo=UTC)
APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=UTC)
STEP_BUDGET = 2_000_000
"""Work units (objects, cells, attributes) one parse may visit before it stops."""
DEPTH_MAX = 256


class Budget(Exception):
    """Raised inside a parser when a work budget runs out (caught by the parser)."""


def digest16(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="microseconds").replace("+00:00", "Z")


def filetime_utc(raw: int) -> str | None:
    """FILETIME (100 ns since 1601 UTC) to ISO UTC; null for 0 or out of range."""
    if raw <= 0:
        return None
    try:
        dt = FILETIME_EPOCH + timedelta(microseconds=raw // 10)
    except OverflowError:
        return None
    return _iso(dt)


def apple_utc(raw: float) -> str | None:
    """Seconds since 2001-01-01 UTC to ISO UTC; null when not finite or out of range."""
    if raw != raw or raw in (float("inf"), float("-inf")):
        return None
    try:
        return _iso(APPLE_EPOCH + timedelta(seconds=raw))
    except OverflowError:
        return None


@dataclass
class Parsed:
    format: ArtifactFormat
    parser: ParserName
    parser_version: str
    header: list[RawField] = field(default_factory=list)
    header_times: list[TimeField] = field(default_factory=list)
    entries: list[ParsedEntry] = field(default_factory=list)
    errors: list[ParseIssue] = field(default_factory=list)
    budget_exhausted: bool = False
    decoded: dict[int, tuple[Scalar, ValueKind, str]] = field(default_factory=dict)
    """entry index -> (full typed value, its kind, how it was decoded). Byte view only."""
    n_entries_seen: int = 0
    steps: int = 0

    def step(self, n: int = 1) -> None:
        self.steps += n
        if self.steps > STEP_BUDGET:
            raise Budget

    def error(
        self,
        code: str,
        message: str,
        offset: int,
        length: int | None = None,
        entry: int | None = None,
    ) -> None:
        self.errors.append(
            ParseIssue(
                code=code, message=message, offset=max(0, offset), length=length, entry=entry
            )
        )

    def add(self, **kw: object) -> int:
        """Append an entry (index assigned here); returns the index. Past ENTRY_MAX entries
        are counted, not kept, and the parse goes on for errors."""
        idx = self.n_entries_seen
        self.n_entries_seen += 1
        if idx < ENTRY_MAX:
            self.entries.append(ParsedEntry(index=idx, **kw))  # type: ignore[arg-type,unused-ignore]
        return idx

    def keep(self, idx: int, value: Scalar, kind: ValueKind, note: str) -> None:
        if idx < ENTRY_MAX:
            self.decoded[idx] = (value, kind, note)


def raw_field(name: str, data: bytes, offset: int, length: int, value: Scalar) -> RawField:
    return RawField(
        name=name,
        offset=offset,
        length=length,
        value=value,
        raw_hex=data[offset : offset + length].hex() if not isinstance(value, str) else None,
    )


def time_field(
    name: str, raw: int | float | str, basis: TimeBasis, utc: str | None, offset: int, length: int
) -> TimeField:
    return TimeField(name=name, raw=raw, basis=basis, utc=utc, offset=offset, length=length)


def filetime_field(name: str, data: bytes, offset: int) -> TimeField:
    raw = int.from_bytes(data[offset : offset + 8], "little")
    return time_field(name, raw, "windows_filetime_utc", filetime_utc(raw), offset, 8)
