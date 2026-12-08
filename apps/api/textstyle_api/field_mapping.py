"""Structure of a CSV / JSON / JSON Lines file, and field mappings for it (F7b, A4).

A file whose format isn't recognised can still be read by core `import_mapped` once someone says
which field holds the account, the message text and (optionally) the time and conversation.
This module is the deterministic part:

- `load_records` reads the records exactly as `import_mapped` does (JSON array, JSON Lines, or
  CSV with a header row).
- `inspect` describes the file's STRUCTURE without its content: field paths, inferred kinds,
  fill rates and aggregate shape statistics, plus a few sample rows in which every value is
  replaced by its shape (see "Redaction" below).
- `check_mapping` validates a mapping against that structure (used for assistant proposals, the
  heuristic and the examiner's own choice alike).
- `heuristic_mapping` proposes a mapping from the structure alone, with no model.

Redaction (what "redacted" means here). No value from the file ever leaves this module:
- every value is replaced by a `ValueShape`: its kind (text, timestamp, other_date, number,
  email, url, boolean, list, object, empty) plus, for text, its length in characters and words,
  and for a list its number of items. Numbers, booleans, dates, e-mail addresses, URLs and short
  values such as account names are NOT shown either: account names appear only after the
  examiner previews the mapping (the normal parse-preview card).
- per-field statistics are aggregates over all records: fill rate, share of distinct values,
  median characters and words.
- field names are shown (they are the file's structure and the only way to choose a mapping),
  but only name-like ones: a JSON key or CSV column must look like a short identifier
  (`_NAME`), and a JSON path must be present in at least `MIN_PATH_SHARE` of the records, so a
  file keyed by content (e.g. one key per user) does not expose those keys. A CSV whose first
  row doesn't look like column names (likely no header: the row would be a message) is refused
  outright. Hidden fields are counted, not named.
"""

from __future__ import annotations

import csv
import io
import json
import re
import statistics
import types
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from textstyle_core.ingest import ParseConfig, ParseError
from textstyle_core.ingest.parsers import decode_input

ROLES = ("speaker", "text", "timestamp", "conversation_id")
REQUIRED_ROLES = ("speaker", "text")
MAX_DEPTH = 4
MAX_FIELDS = 60
MIN_PATH_SHARE = 0.05
N_SAMPLE_ROWS = 3
KIND_SHARE = 0.8
"""A field's kind is its most common non-empty value kind when at least this share has it."""

Container = Literal["csv", "json_array", "json_lines"]
ValueKind = Literal[
    "text",
    "timestamp",
    "other_date",
    "number",
    "email",
    "url",
    "boolean",
    "list",
    "object",
    "empty",
]
FieldKind = Literal[
    "text",
    "timestamp",
    "other_date",
    "number",
    "email",
    "url",
    "boolean",
    "list",
    "object",
    "mixed",
]

REDACTION_NOTE = (
    "No values from the file: every sample value is replaced by its kind and size. Field names "
    "are shown only when they look like column names."
)

# A field name: starts with a letter or underscore, then letters, digits, space, _ - ( ) / #.
# At most 48 characters and 4 words. No dots (they separate JSON path parts).
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_ ()/#-]{0,47}$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_URL = re.compile(r"^(?:https?|ftp)://\S+$", re.IGNORECASE)
_NUMBER = re.compile(r"^[+-]?\d+(?:\.\d+)?$")
_OTHER_DATE = re.compile(r"^\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4}(?:[ ,T]+\d{1,2}:\d{2}.*)?$")


class NotMappable(Exception):
    """The file can't be read as records. `reason` is a fixed code; `message` has no content."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(reason)
        self.reason = reason
        self.message = message


class _Out(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ValueShape(_Out):
    """One value replaced by its shape. Never the value itself."""

    kind: ValueKind
    chars: int | None = None
    """text only: length in characters."""
    words: int | None = None
    """text only: number of words."""
    items: int | None = None
    """list only: number of items."""


class FieldInfo(_Out):
    path: str
    """Column name (CSV) or dotted path (JSON), e.g. `from.name`."""
    kind: FieldKind
    """Most common kind of its non-empty values (`mixed` when none reaches 80%)."""
    n_filled: int
    fill_rate: float = Field(ge=0, le=1)
    """Share of records with a non-empty value."""
    distinct_rate: float | None = Field(default=None, ge=0, le=1)
    """Distinct values / filled values (scalar fields only). Low = repeated, like account names."""
    median_chars: float | None = None
    """Text values only: median length in characters."""
    median_words: float | None = None
    """Text values only: median number of words."""


class FileStructureResponse(_Out):
    container: Container
    n_records: int
    n_not_records: int
    """Items that aren't records (objects/rows) and would be skipped."""
    fields: list[FieldInfo]
    """Most filled first."""
    n_fields_hidden: int
    """Fields left out because their name doesn't look like a column name, they're too rare,
    too deeply nested or past the field limit. They can't be mapped."""
    sample_rows: list[dict[str, ValueShape]]
    """The first records, every value replaced by its shape (listed fields only)."""
    redaction: str = REDACTION_NOTE


# ---------------------------------------------------------------- reading


def load_records(data: bytes, *, max_bytes: int) -> tuple[Container, list[object]]:
    """The file's records, read exactly as core `import_mapped` reads them."""
    try:
        text = decode_input(data, ParseConfig(max_bytes=max_bytes)).strip()
    except ParseError as e:
        raise NotMappable("unreadable", f"The file could not be read ({e}).") from None
    if text.startswith("["):
        try:
            loaded = json.loads(text)
        except json.JSONDecodeError as e:
            raise NotMappable(
                "invalid_json", f"Invalid JSON at line {e.lineno} column {e.colno}."
            ) from None
        if not isinstance(loaded, list):  # pragma: no cover - starts with "["
            raise NotMappable("json_not_array", "The JSON must be an array of records.")
        return "json_array", loaded
    if text.startswith("{"):
        rows: list[object] = []
        for n, line in enumerate(text.split("\n"), 1):
            if line.strip():
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    raise NotMappable(
                        "not_records",
                        f"Line {n} is not one JSON record. Only a JSON array of records, JSON "
                        "Lines (one record per line) or CSV with a header row can be mapped.",
                    ) from None
        return "json_lines", rows
    reader = csv.DictReader(io.StringIO(text))
    header = reader.fieldnames or []
    named = [h for h in header if h and h.strip()]
    if not named or any(not _name_like(h) for h in named):
        # Likely no header row: the "names" would be the first record's values.
        raise NotMappable(
            "no_header",
            "The first row doesn't look like column names (short names without punctuation). "
            "Add a header row or rename the columns, then add the file again.",
        )
    return "csv", list(reader)


def _name_like(name: str) -> bool:
    return bool(_NAME.fullmatch(name)) and len(name.split()) <= 4 and not _value_like(name)


def _value_like(s: str) -> bool:
    return bool(_EMAIL.match(s) or _URL.match(s) or _NUMBER.match(s) or _OTHER_DATE.match(s))


# ---------------------------------------------------------------- shapes


def _is_iso(s: str) -> bool:
    if len(s) < 8 or not any(c in s for c in "-:"):
        return False
    try:
        datetime.fromisoformat(s)
    except ValueError:
        return False
    return True


# Checked in order: the first match names the kind.
_TYPE_KINDS: tuple[tuple[type | types.UnionType, ValueKind], ...] = (
    (bool, "boolean"),
    (int | float, "number"),
    (list, "list"),
    (dict, "object"),
)
_TEXT_KINDS: tuple[tuple[Callable[[str], object], ValueKind], ...] = (
    (_NUMBER.match, "number"),
    (_is_iso, "timestamp"),
    (_OTHER_DATE.match, "other_date"),
    (_EMAIL.match, "email"),
    (_URL.match, "url"),
    (lambda t: t.lower() in ("true", "false"), "boolean"),
)


def kind_of(value: object) -> ValueKind:
    if value is None:
        return "empty"
    kind = next((k for t, k in _TYPE_KINDS if isinstance(value, t)), None)
    if kind is not None:
        return kind
    s = str(value).strip()
    if not s:
        return "empty"
    return next((k for test, k in _TEXT_KINDS if test(s)), "text")


def shape_of(value: object) -> ValueShape:
    k = kind_of(value)
    if k == "text":
        s = str(value).strip()
        return ValueShape(kind=k, chars=len(s), words=len(s.split()))
    if k == "list" and isinstance(value, list):
        return ValueShape(kind=k, items=len(value))
    return ValueShape(kind=k)


def _flatten(
    obj: Mapping[object, object], prefix: str, depth: int, out: dict[str, object], hidden: set[str]
) -> None:
    """Leaf values by dotted path. Keys that aren't name-like go to `hidden` (in memory only, to
    count them; they are never returned)."""
    for key, value in obj.items():
        if not isinstance(key, str) or not key.strip() or not _name_like(key):
            hidden.add(f"{prefix}{key}")
            continue
        path = f"{prefix}{key}"
        if isinstance(value, dict) and value and depth < MAX_DEPTH:
            _flatten(value, f"{path}.", depth + 1, out, hidden)
        else:
            out[path] = value


@dataclass
class _Acc:
    n_present: int = 0
    n_filled: int = 0
    kinds: Counter[str] | None = None
    distinct: set[str] | None = None
    chars: list[int] | None = None
    words: list[int] | None = None


def inspect(container: Container, rows: list[object]) -> FileStructureResponse:
    """Structure only: paths, kinds, fill rates, aggregate shapes and redacted sample rows."""
    accs: dict[str, _Acc] = {}
    flat_rows: list[dict[str, object]] = []
    hidden_keys: set[str] = set()
    n_not_records = 0
    for row in rows:
        if not isinstance(row, dict):
            n_not_records += 1
            continue
        flat: dict[str, object] = {}
        _flatten(row, "", 1, flat, hidden_keys)
        flat_rows.append(flat)
        for path, value in flat.items():
            a = accs.setdefault(path, _Acc(kinds=Counter(), distinct=set(), chars=[], words=[]))
            assert a.kinds is not None and a.distinct is not None
            assert a.chars is not None and a.words is not None
            a.n_present += 1
            k = kind_of(value)
            if k == "empty":
                continue
            a.n_filled += 1
            a.kinds[k] += 1
            if k not in ("list", "object"):
                a.distinct.add(str(value).strip())
            if k == "text":
                s = str(value).strip()
                a.chars.append(len(s))
                a.words.append(len(s.split()))
    n = len(flat_rows)
    min_present = max(1, int(n * MIN_PATH_SHARE + 0.999999))
    listed = [p for p, a in accs.items() if a.n_present >= min_present]
    listed.sort(key=lambda p: (-accs[p].n_filled, p))
    n_hidden = len(accs) - len(listed[:MAX_FIELDS]) + len(hidden_keys)
    listed = listed[:MAX_FIELDS]
    fields: list[FieldInfo] = []
    for p in listed:
        a = accs[p]
        assert a.kinds is not None and a.distinct is not None
        assert a.chars is not None and a.words is not None
        top = a.kinds.most_common(1)
        kind: FieldKind = "mixed"
        if top and top[0][1] >= KIND_SHARE * a.n_filled:
            kind = top[0][0]  # type: ignore[assignment]
        scalar = kind not in ("list", "object", "mixed")
        fields.append(
            FieldInfo(
                path=p,
                kind=kind,
                n_filled=a.n_filled,
                fill_rate=round(a.n_filled / n, 4) if n else 0.0,
                distinct_rate=round(len(a.distinct) / a.n_filled, 4)
                if scalar and a.n_filled
                else None,
                median_chars=float(statistics.median(a.chars)) if a.chars else None,
                median_words=float(statistics.median(a.words)) if a.words else None,
            )
        )
    keep = {f.path for f in fields}
    samples = [
        {p: shape_of(flat.get(p)) for p in listed if p in keep}
        for flat in flat_rows[:N_SAMPLE_ROWS]
    ]
    return FileStructureResponse(
        container=container,
        n_records=n,
        n_not_records=n_not_records,
        fields=fields,
        n_fields_hidden=n_hidden,
        sample_rows=samples,
    )


def file_structure(data: bytes, *, max_bytes: int) -> FileStructureResponse:
    container, rows = load_records(data, max_bytes=max_bytes)
    s = inspect(container, rows)
    if not s.n_records:
        raise NotMappable("no_records", "The file has no records to map.")
    return s


# ---------------------------------------------------------------- checking a mapping

_ROLE_KINDS: dict[str, frozenset[str]] = {
    "speaker": frozenset({"text", "email", "number"}),
    "text": frozenset({"text"}),
    "timestamp": frozenset({"timestamp", "number"}),
    "conversation_id": frozenset({"text", "number", "email", "url"}),
}
CHECK_CODES = {
    "missing_role": "The author and the message text must both be chosen.",
    "unknown_role": "Only author, message text, time and conversation can be mapped.",
    "unknown_field": "A chosen field isn't one of the file's listed fields.",
    "same_field": "Each field can be used for one thing only.",
    "speaker_wrong_kind": "The author field must hold short text, e-mail addresses or numbers.",
    "text_wrong_kind": "The message text field must hold text (not numbers, dates or lists).",
    "timestamp_wrong_kind": "The time field must hold ISO-8601 times or epoch seconds.",
    "conversation_id_wrong_kind": "The conversation field must hold short text or numbers.",
    "empty_field": "A chosen field is empty in every record.",
    "speaker_is_long_text": "The author field holds long, varied text: it looks like messages.",
}


def check_mapping(structure: FileStructureResponse, mapping: Mapping[str, str | None]) -> list[str]:
    """Reason codes the mapping fails (empty = valid). Deterministic, no model."""
    problems: list[str] = []
    chosen = {r: p for r, p in mapping.items() if p}
    if any(r not in ROLES for r in chosen):
        problems.append("unknown_role")
    if any(r not in chosen for r in REQUIRED_ROLES):
        problems.append("missing_role")
    by_path = {f.path: f for f in structure.fields}
    if any(p not in by_path for p in chosen.values()):
        problems.append("unknown_field")
    if len(set(chosen.values())) != len(chosen):
        problems.append("same_field")
    for role, path in chosen.items():
        f = by_path.get(path)
        if f is None or role not in _ROLE_KINDS:
            continue
        if f.n_filled == 0:
            problems.append("empty_field")
        elif f.kind not in _ROLE_KINDS[role]:
            problems.append(f"{role}_wrong_kind")
    sp = by_path.get(chosen.get("speaker") or "")
    if sp is not None and sp.kind == "text" and (sp.median_words or 0) > 4:
        problems.append("speaker_is_long_text")
    return sorted(set(problems))


# ---------------------------------------------------------------- heuristic proposal

_HINTS: dict[str, tuple[str, ...]] = {
    "text": ("text", "body", "content", "message", "msg", "post", "comment", "selftext"),
    "speaker": (
        "author",
        "user",
        "username",
        "from",
        "sender",
        "speaker",
        "name",
        "nick",
        "handle",
        "poster",
        "screen_name",
    ),
    "timestamp": ("time", "timestamp", "date", "ts", "created", "sent", "posted", "utc"),
    "conversation_id": ("thread", "conversation", "channel", "topic", "chat", "room", "subreddit"),
}


# Words in a field's path that mark it as someone else's account or someone else's text: the
# recipient, the message being replied to or quoted, a mention, an earlier version. Such a field
# never wins the account or the message-text role in the rules below. It is still listed as an
# alternative, and the examiner may still choose it.
NOT_AUTHOR_OR_TEXT = frozenset(
    {
        "to",
        "recipient",
        "recipients",
        "receiver",
        "cc",
        "bcc",
        # Not "reply"/"replied": `reply_text` is usually the writer's own reply; the replied-to
        # message is caught by "to" (`reply_to.author`, `in_reply_to`).
        "parent",
        "quoted",
        "quote",
        "quotes",
        "context",
        "mention",
        "mentions",
        "mentioned",
        "edited",
        "original",
        "forwarded",
        "forward",
        "fwd",
        "target",
    }
)
MAX_ALTERNATIVES = 5


def _parts(path: str) -> list[str]:
    return [x for x in re.split(r"[._ ()/#-]+", path.lower()) if x]


def _hinted(path: str, role: str) -> bool:
    parts = _parts(path)
    return any(h in parts or path.lower().endswith(h) for h in _HINTS[role])


def not_author_or_text(path: str) -> bool:
    """The path names a recipient, a quoted / replied-to / earlier message or a mention. Any
    part of a dotted path counts, so `reply_to.author` and `quoted.body` both qualify."""
    return any(x in NOT_AUTHOR_OR_TEXT for x in _parts(path))


def _could_be_text(f: FieldInfo) -> bool:
    return f.kind == "text" and f.fill_rate >= 0.5 and (f.median_words or 0) > 3


def _could_be_speaker(f: FieldInfo) -> bool:
    if f.kind not in _ROLE_KINDS["speaker"] or f.n_filled == 0:
        return False
    if f.kind == "text" and (f.median_words or 0) > 3:
        return False
    named = _hinted(f.path, "speaker") or not_author_or_text(f.path)
    if f.kind == "number":
        return named
    if not named and any(_hinted(f.path, r) for r in ("text", "timestamp", "conversation_id")):
        return False
    return named or (f.distinct_rate or 1) <= 0.5


def alternatives(
    s: FileStructureResponse, mapping: Mapping[str, str | None]
) -> dict[str, list[str]]:
    """Other fields that could plausibly hold the account or the message text besides the ones
    the mapping chose (role -> field paths; roles with none are left out). Deterministic and
    applied to the assistant's proposal and the rules' proposal alike, so the examiner is told
    to check which field is right."""
    used = {p for p in mapping.values() if p}
    out: dict[str, list[str]] = {}
    for role, could in (("speaker", _could_be_speaker), ("text", _could_be_text)):
        if not mapping.get(role):
            continue
        others = [f.path for f in s.fields if f.path not in used and could(f)]
        if others:
            out[role] = others[:MAX_ALTERNATIVES]
    return out


def named_like_someone_else(mapping: Mapping[str, str | None]) -> list[str]:
    """Codes for a PROPOSED mapping whose account or text field is named like a recipient or a
    quoted / replied-to message. Proposals only: the examiner may still choose such a field."""
    return [
        f"{role}_named_like_someone_else"
        for role in ("speaker", "text")
        if mapping.get(role) and not_author_or_text(str(mapping[role]))
    ]


def _pct(x: float) -> str:
    return f"{round(x * 100)}%"


def field_reason(role: str, f: FieldInfo) -> str:
    """A deterministic one-line reason from the field's statistics (no values)."""
    filled = f"filled in {_pct(f.fill_rate)} of records"
    if role == "text":
        return f"Longest varied text: median {f.median_words or 0:g} words, {filled}."
    if role == "speaker":
        size = f"median {f.median_words or 0:g} words, " if f.kind == "text" else ""
        rep = f"{_pct(f.distinct_rate)} distinct" if f.distinct_rate is not None else "repeated"
        return f"Short repeated values ({size}{rep}), {filled}."
    if role == "timestamp":
        what = "ISO-8601 times" if f.kind == "timestamp" else "numbers (read as epoch seconds)"
        return f"Holds {what}, {filled}."
    return f"Name suggests a thread or conversation; {filled}."


def heuristic_mapping(
    s: FileStructureResponse,
) -> tuple[dict[str, str] | None, dict[str, str]]:
    """A mapping chosen by fixed rules from the structure only, with a reason per field.
    None when no field can hold the message text or the account."""
    fields = [f for f in s.fields if f.n_filled > 0]
    # A recipient, quoted or replied-to field never wins the account or the message text.
    own = [f for f in fields if not not_author_or_text(f.path)]
    texts = [f for f in own if f.kind == "text" and f.fill_rate >= 0.5]
    if not texts:
        return None, {}
    text = max(texts, key=lambda f: (_hinted(f.path, "text"), f.median_words or 0, f.fill_rate))
    used = {text.path}
    speakers = [
        f
        for f in own
        if f.path not in used
        and f.kind in _ROLE_KINDS["speaker"]
        and (f.kind != "text" or (f.median_words or 0) <= 3)
        and (_hinted(f.path, "speaker") or (f.distinct_rate or 1) <= 0.5)
    ]
    if not speakers:
        return None, {}
    speaker = max(
        speakers,
        key=lambda f: (
            _hinted(f.path, "speaker"),
            f.kind == "text",
            f.fill_rate,
            -(f.distinct_rate or 1),
        ),
    )
    used.add(speaker.path)
    mapping = {"speaker": speaker.path, "text": text.path}
    reasons = {"speaker": field_reason("speaker", speaker), "text": field_reason("text", text)}
    times = [f for f in fields if f.path not in used and f.kind == "timestamp"]
    times += [
        f
        for f in fields
        if f.path not in used and f.kind == "number" and _hinted(f.path, "timestamp")
    ]
    if times:
        ts = max(times, key=lambda f: (_hinted(f.path, "timestamp"), f.fill_rate))
        mapping["timestamp"] = ts.path
        reasons["timestamp"] = field_reason("timestamp", ts)
        used.add(ts.path)
    convs = [
        f
        for f in fields
        if f.path not in used
        and f.kind in _ROLE_KINDS["conversation_id"]
        and _hinted(f.path, "conversation_id")
    ]
    if convs:
        conv = max(convs, key=lambda f: f.fill_rate)
        mapping["conversation_id"] = conv.path
        reasons["conversation_id"] = field_reason("conversation_id", conv)
    if check_mapping(s, mapping):  # pragma: no cover - the rules above only pick valid fields
        return None, {}
    return mapping, reasons
