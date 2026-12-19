"""What either parser returns for an SMS-backup XML. Data shapes only: no parsing code is shared
between the two parsers (each has its own tokenising, field reading and recovery)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

FieldName = Literal["native_id", "address", "time", "direction", "body", "read"]
FIELD_NAMES: tuple[FieldName, ...] = ("native_id", "address", "time", "direction", "body", "read")
TEXT_FIELDS: frozenset[str] = frozenset({"native_id", "address", "body"})
"""Fields shown as a digest and a length, never as text."""


@dataclass(frozen=True)
class Read:
    """One field as a parser reads it. `raw` is the attribute value the XML library handed over;
    `value` what the parser reports. `conversion` names the rule when value != raw by design."""

    status: Literal["ok", "absent", "unreadable", "unplaced"]
    value: str | int | None = None
    raw: str | None = None
    conversion: str | None = None


@dataclass
class Row:
    ordinal: int
    tag: str
    byte_offset: int | None
    line: int | None
    fields: dict[str, Read]
    unknown_attrs: tuple[str, ...] = ()
    n_unread_parts: int = 0


@dataclass(frozen=True)
class Issue:
    kind: Literal[
        "unreadable_row", "unparsed_remainder", "unknown_element", "unterminated_document"
    ]
    ordinal: int | None
    byte_offset: int | None
    line: int | None
    code: str


@dataclass
class Parsed:
    rows: list[Row] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    declared_count: int | None = None
    stopped_early: bool = False
