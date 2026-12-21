"""A bounded Sigma subset and the one exported log schema it reads.

Log schema `ryuzaki-process-jsonl-v1`: process-creation events exported as JSON Lines (UTF-8,
one JSON object per line, blank lines skipped). Every record holds `EventID` and `UtcTime`,
only the schema's fields, and scalar values (string, number, boolean, null). Anything else
makes the whole exhibit `unsupported_format`, with the first failing line.

Sigma subset (engine `ryuzaki-sigma-subset`, version `SIGMA_ENGINE_VERSION`):

- the rule's `logsource` must equal the schema's (`product: windows`,
  `category: process_creation`);
- `detection` holds named selections and one string `condition`; `timeframe` and correlation
  are refused;
- a selection is a mapping (fields AND-ed) or a list of mappings (OR-ed); keyword lists are
  refused;
- a field key is `Field` or `Field|modifier...` with modifiers `contains`, `startswith`,
  `endswith`, `all` and `cased`; any other modifier (`re`, `base64`, `cidr`, ...) is refused;
- values are strings (Sigma wildcards `*` and `?`, backslash escapes), integers, booleans or
  null (the field is absent or empty); a list of values is OR-ed (`all`: AND-ed);
- string matching is case-insensitive unless `cased`; wildcards use a linear-time matcher (no
  regular expressions, so no catastrophic backtracking);
- the condition grammar is `and`, `or`, `not`, parentheses, selection names and
  `1 of` / `all of` a name, a `name*` pattern or `them`. Aggregations (`|`) are refused.

Nothing here logs or returns a record value: matching returns booleans and field names.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from ..schemas.rule_match import RuleRefusal, TargetReason

SIGMA_ENGINE = "ryuzaki-sigma-subset"
SIGMA_ENGINE_VERSION = "1"

SCHEMA_FIELDS: tuple[str, ...] = (
    "UtcTime",
    "EventID",
    "Computer",
    "ProcessId",
    "Image",
    "OriginalFileName",
    "CommandLine",
    "CurrentDirectory",
    "User",
    "IntegrityLevel",
    "Hashes",
    "ParentProcessId",
    "ParentImage",
    "ParentCommandLine",
)
REQUIRED_FIELDS = ("EventID", "UtcTime")
SCHEMA_LOGSOURCE = {"product": "windows", "category": "process_creation"}
DECLARED_STATUSES = ("stable", "test", "experimental", "deprecated", "unsupported")
MODIFIERS = frozenset({"contains", "startswith", "endswith", "all", "cased"})
VALUE_MAX = 1024
VALUES_PER_FIELD_MAX = 64
SELECTIONS_MAX = 32
CONDITION_TOKENS_MAX = 128
CONDITION_DEPTH_MAX = 16
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\*?$")
_TOKEN = re.compile(r"\s*(\(|\)|[^\s()]+)")


class SigmaRefused(Exception):
    def __init__(self, code: RuleRefusal) -> None:
        super().__init__(code)
        self.code: RuleRefusal = code


# -- values -----------------------------------------------------------------------------------


def _glob(pattern: list[str | None], text: str) -> bool:
    """Linear-time wildcard match. `pattern` items are literal characters, or None for `*`
    and the empty string for `?` (any one character)."""
    p = t = 0
    star = -1
    mark = 0
    while t < len(text):
        if p < len(pattern) and pattern[p] is not None and pattern[p] in ("", text[t]):
            p += 1
            t += 1
        elif p < len(pattern) and pattern[p] is None:
            star, mark = p, t
            p += 1
        elif star >= 0:
            p = star + 1
            mark += 1
            t = mark
        else:
            return False
    while p < len(pattern) and pattern[p] is None:
        p += 1
    return p == len(pattern)


def _compile_glob(value: str, *, cased: bool) -> list[str | None]:
    out: list[str | None] = []
    i = 0
    while i < len(value):
        c = value[i]
        if c == "\\" and i + 1 < len(value) and value[i + 1] in "*?\\":
            out.append(value[i + 1] if cased else value[i + 1].casefold())
            i += 2
            continue
        if c == "*":
            if not out or out[-1] is not None:
                out.append(None)
        elif c == "?":
            out.append("")
        else:
            out.extend(list(c if cased else c.casefold()))
        i += 1
    return out


def _canonical(value: Any) -> str | None:
    """A record or rule scalar as the string it is matched as (None: absent or null)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)
    return str(value)


@dataclass(frozen=True)
class _Value:
    null: bool
    glob: list[str | None] | None
    """None for an exact (non-string) value."""
    exact: str | None


@dataclass(frozen=True)
class _FieldTest:
    field: str
    values: tuple[_Value, ...]
    all_values: bool
    cased: bool

    def holds(self, record: dict[str, Any]) -> bool:
        raw = _canonical(record.get(self.field))
        results = (self._one(v, raw) for v in self.values)
        return all(results) if self.all_values else any(results)

    def _one(self, v: _Value, raw: str | None) -> bool:
        if v.null:
            return raw is None or raw == ""
        if raw is None:
            return False
        if v.glob is None:
            return raw == v.exact
        return _glob(v.glob, raw if self.cased else raw.casefold())


def _value(item: Any, mods: set[str], *, cased: bool) -> _Value:
    if item is None:
        if mods - {"all", "cased"}:
            raise SigmaRefused("unsupported_value")
        return _Value(null=True, glob=None, exact=None)
    if isinstance(item, bool | int):
        if mods - {"all", "cased"}:
            raise SigmaRefused("unsupported_value")
        return _Value(null=False, glob=None, exact=_canonical(item))
    if not isinstance(item, str) or len(item) > VALUE_MAX:
        raise SigmaRefused("unsupported_value")
    s = item
    if "contains" in mods:
        s = f"*{s}*"
    elif "startswith" in mods:
        s = f"{s}*"
    elif "endswith" in mods:
        s = f"*{s}"
    return _Value(null=False, glob=_compile_glob(s, cased=cased), exact=None)


def _field_test(key: Any, raw: Any) -> _FieldTest:
    if not isinstance(key, str):
        raise SigmaRefused("invalid_detection")
    name, *mod_list = key.split("|")
    mods = set(mod_list)
    if len(mods) != len(mod_list) or not mods <= MODIFIERS:
        raise SigmaRefused("unsupported_modifier")
    if len(mods & {"contains", "startswith", "endswith"}) > 1:
        raise SigmaRefused("unsupported_modifier")
    if name not in SCHEMA_FIELDS:
        raise SigmaRefused("unknown_field")
    items = raw if isinstance(raw, list) else [raw]
    if not items or len(items) > VALUES_PER_FIELD_MAX:
        raise SigmaRefused("unsupported_value")
    cased = "cased" in mods
    return _FieldTest(
        field=name,
        values=tuple(_value(i, mods, cased=cased) for i in items),
        all_values="all" in mods,
        cased=cased,
    )


@dataclass(frozen=True)
class _Selection:
    alternatives: tuple[tuple[_FieldTest, ...], ...]
    """OR of AND groups."""

    @property
    def fields(self) -> tuple[str, ...]:
        return tuple(sorted({t.field for group in self.alternatives for t in group}))

    def holds(self, record: dict[str, Any]) -> bool:
        return any(all(t.holds(record) for t in group) for group in self.alternatives)


def _mapping(m: Any) -> tuple[_FieldTest, ...]:
    if not isinstance(m, dict) or not m:
        raise SigmaRefused("invalid_detection")
    return tuple(_field_test(k, v) for k, v in m.items())


def _selection(raw: Any) -> _Selection:
    if isinstance(raw, dict):
        return _Selection((_mapping(raw),))
    if isinstance(raw, list) and raw:
        if all(isinstance(x, dict) for x in raw):
            return _Selection(tuple(_mapping(x) for x in raw))
        if all(not isinstance(x, dict | list) for x in raw):
            raise SigmaRefused("keywords")
    raise SigmaRefused("invalid_detection")


# -- condition --------------------------------------------------------------------------------

Cond = Callable[[dict[str, bool]], bool]


def _any(parts: tuple[Cond, ...]) -> Cond:
    return lambda s: any(p(s) for p in parts)


def _all(parts: tuple[Cond, ...]) -> Cond:
    return lambda s: all(p(s) for p in parts)


class _Parser:
    def __init__(self, text: str, names: tuple[str, ...]) -> None:
        if "|" in text:
            raise SigmaRefused("unsupported_condition")
        self.tokens = [m.group(1) for m in _TOKEN.finditer(text)]
        if not self.tokens or len(self.tokens) > CONDITION_TOKENS_MAX:
            raise SigmaRefused("too_complex" if self.tokens else "unsupported_condition")
        self.names = names
        self.i = 0
        self.used: set[str] = set()

    def parse(self) -> Cond:
        cond = self._or(0)
        if self.i != len(self.tokens):
            raise SigmaRefused("unsupported_condition")
        return cond

    def _peek(self) -> str | None:
        return self.tokens[self.i].lower() if self.i < len(self.tokens) else None

    def _take(self) -> str:
        if self.i >= len(self.tokens):
            raise SigmaRefused("unsupported_condition")
        self.i += 1
        return self.tokens[self.i - 1]

    def _or(self, depth: int) -> Cond:
        parts = [self._and(depth)]
        while self._peek() == "or":
            self._take()
            parts.append(self._and(depth))
        return parts[0] if len(parts) == 1 else _any(tuple(parts))

    def _and(self, depth: int) -> Cond:
        parts = [self._not(depth)]
        while self._peek() == "and":
            self._take()
            parts.append(self._not(depth))
        return parts[0] if len(parts) == 1 else _all(tuple(parts))

    def _not(self, depth: int) -> Cond:
        if self._peek() == "not":
            self._take()
            inner = self._not(depth + 1)
            return lambda s: not inner(s)
        return self._atom(depth)

    def _atom(self, depth: int) -> Cond:
        if depth > CONDITION_DEPTH_MAX:
            raise SigmaRefused("too_complex")
        tok = self._take()
        low = tok.lower()
        if tok == "(":
            inner = self._or(depth + 1)
            if self._take() != ")":
                raise SigmaRefused("unsupported_condition")
            return inner
        if low in ("1", "all") and self._peek() == "of":
            self._take()
            group = self._group(self._take())
            if low == "all":
                return lambda s: all(s[n] for n in group)
            return lambda s: any(s[n] for n in group)
        if low in ("and", "or", "of", ")") or not _IDENT.match(tok) or tok.endswith("*"):
            raise SigmaRefused("unsupported_condition")
        if tok not in self.names:
            raise SigmaRefused("unknown_selection")
        self.used.add(tok)
        return lambda s: s[tok]

    def _group(self, tok: str) -> tuple[str, ...]:
        if tok.lower() == "them":
            group = tuple(n for n in self.names if not n.startswith("_"))
        elif _IDENT.match(tok):
            prefix = tok[:-1] if tok.endswith("*") else None
            group = tuple(
                n for n in self.names if (n.startswith(prefix) if prefix is not None else n == tok)
            )
        else:
            raise SigmaRefused("unsupported_condition")
        if not group:
            raise SigmaRefused("unknown_selection")
        self.used.update(group)
        return group


# -- rules ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SigmaRule:
    rule_id: str
    title: str
    declared_status: str | None
    selections: dict[str, _Selection]
    condition: Cond

    def evaluate(self, record: dict[str, Any]) -> tuple[str, ...] | None:
        """The selections that held when the rule matches the record, else None."""
        state = {n: s.holds(record) for n, s in self.selections.items()}
        if not self.condition(state):
            return None
        return tuple(n for n in self.selections if state[n])

    def fields_of(self, selections: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(sorted({f for n in selections for f in self.selections[n].fields}))


def rule_header(raw: Any) -> tuple[str | None, str | None, str | None]:
    """The rule's id, title and declared status as written, when they have the right type."""
    if not isinstance(raw, dict):
        return None, None, None

    def text(key: str, limit: int) -> str | None:
        v = raw.get(key)
        return v[:limit] if isinstance(v, str) and v.strip() else None

    status = raw.get("status")
    return (
        text("id", 128),
        text("title", 200),
        status if isinstance(status, str) and status in DECLARED_STATUSES else None,
    )


def _header(raw: Any) -> tuple[str, str, str | None]:
    if not isinstance(raw, dict):
        raise SigmaRefused("invalid_detection")
    rule_id, title, _ = rule_header(raw)
    if rule_id is None:
        raise SigmaRefused("missing_id")
    if not _UUID.match(rule_id):
        raise SigmaRefused("invalid_id")
    if title is None:
        raise SigmaRefused("missing_title")
    status = raw.get("status")
    if status is not None and status not in DECLARED_STATUSES:
        raise SigmaRefused("invalid_status")
    if status == "unsupported":
        raise SigmaRefused("declared_unsupported")
    return rule_id, title, status


def compile_rule(raw: Any) -> SigmaRule:
    """One Sigma rule of the subset, or `SigmaRefused` with the first reason it is outside."""
    rule_id, title, status = _header(raw)
    if "correlation" in raw:
        raise SigmaRefused("unsupported_condition")
    logsource = raw.get("logsource")
    if (
        not isinstance(logsource, dict)
        or {k: v for k, v in logsource.items() if k in ("product", "category", "service")}
        != SCHEMA_LOGSOURCE
    ):
        raise SigmaRefused("logsource_mismatch")
    detection = raw.get("detection")
    if not isinstance(detection, dict):
        raise SigmaRefused("invalid_detection")
    if "timeframe" in detection:
        raise SigmaRefused("unsupported_condition")
    condition = detection.get("condition")
    if not isinstance(condition, str):
        raise SigmaRefused("unsupported_condition")
    names = [k for k in detection if k != "condition"]
    if (
        not names
        or len(names) > SELECTIONS_MAX
        or not all(isinstance(n, str) and _IDENT.match(n) and not n.endswith("*") for n in names)
    ):
        raise SigmaRefused("invalid_detection" if len(names) <= SELECTIONS_MAX else "too_complex")
    selections = {n: _selection(detection[n]) for n in names}
    cond = _Parser(condition, tuple(names)).parse()
    return SigmaRule(
        rule_id=rule_id,
        title=title,
        declared_status=status,
        selections=selections,
        condition=cond,
    )


# -- the log schema ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LogRecord:
    index: int
    line: int
    byte_offset: int
    byte_length: int
    values: dict[str, Any]


class LogRefused(Exception):
    def __init__(self, reason: TargetReason, line: int | None = None) -> None:
        super().__init__(reason)
        self.reason: TargetReason = reason
        self.line = line


def _lines(data: bytes) -> Iterator[tuple[int, int, bytes]]:
    """(1-based line, byte offset, line bytes without its terminator)."""
    offset = 0
    for n, raw in enumerate(data.split(b"\n"), start=1):
        body = raw[:-1] if raw.endswith(b"\r") else raw
        yield n, offset, body
        offset += len(raw) + 1


def read_log(data: bytes, *, max_records: int, max_line_bytes: int) -> list[LogRecord]:
    """Every record of a `ryuzaki-process-jsonl-v1` export, or `LogRefused` (format or limit)."""
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        raise LogRefused("not_utf8") from None
    out: list[LogRecord] = []
    for n, offset, body in _lines(data):
        if not body.strip():
            continue
        if len(body) > max_line_bytes:
            raise LogRefused("line_bytes", n)
        if len(out) >= max_records:
            raise LogRefused("records", n)
        try:
            values = json.loads(body)
        except (json.JSONDecodeError, RecursionError):
            raise LogRefused("malformed_record", n) from None
        if not isinstance(values, dict):
            raise LogRefused("malformed_record", n)
        if any(isinstance(v, dict | list) for v in values.values()):
            raise LogRefused("nested_value", n)
        if any(k not in SCHEMA_FIELDS for k in values):
            raise LogRefused("unknown_field", n)
        if any(values.get(k) in (None, "") for k in REQUIRED_FIELDS):
            raise LogRefused("missing_required_field", n)
        out.append(LogRecord(len(out), n, offset, len(body), values))
    if not out:
        raise LogRefused("no_records")
    return out
