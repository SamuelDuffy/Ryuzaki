"""YARA rules through the pinned `yara-python` engine.

The engine is pinned twice: `yara-python==4.5.4` in the core package's dependencies (hashed
in uv.lock), and here, where `engine_info()` refuses any other installed version. Each profile
entry is one rule's source text; it is compiled on its own, so every rule keeps its own id,
hash and refusal. Rules may not `import` a module or `include` a file (includes are also
disabled in the compiler), so a rule can read nothing but the bytes it is given.

A scan returns string identifiers with byte offsets and lengths only: the matched bytes are
never read out of the engine's result.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

from ..schemas.rule_match import RuleEngineInfo, RuleRefusal

YARA_ENGINE = "yara-python"
YARA_PINNED_VERSION = "4.5.4"
RULE_SOURCE_MAX = 16_384
_IMPORT = re.compile(r"(?m)^\s*import\s+\"")
_INCLUDE = re.compile(r"(?m)^\s*include\s+\"")
_STATUSES = ("stable", "test", "experimental", "deprecated", "unsupported")


class YaraUnavailable(Exception):
    """The pinned engine is not installed (or another version is)."""

    def __init__(self, reason: Literal["not_installed", "version_mismatch"]) -> None:
        super().__init__(reason)
        self.reason: Literal["not_installed", "version_mismatch"] = reason


def _import() -> Any:
    try:
        import yara
    except ImportError:
        raise YaraUnavailable("not_installed") from None
    return yara


def _yara() -> Any:
    yara = _import()
    if getattr(yara, "__version__", None) != YARA_PINNED_VERSION:
        raise YaraUnavailable("version_mismatch")
    return yara


@dataclass(frozen=True)
class EngineStatus:
    available: bool
    installed_version: str | None
    library_version: str | None
    reason: Literal["not_installed", "version_mismatch"] | None


def engine_status() -> EngineStatus:
    """What is installed, for the profile list (never raises)."""
    try:
        yara = _import()
    except YaraUnavailable:
        return EngineStatus(False, None, None, "not_installed")
    installed = str(getattr(yara, "__version__", ""))
    library = str(getattr(yara, "YARA_VERSION", "")) or None
    if installed != YARA_PINNED_VERSION:
        return EngineStatus(False, installed or None, library, "version_mismatch")
    return EngineStatus(True, installed, library, None)


def engine_info() -> RuleEngineInfo:
    yara = _yara()
    return RuleEngineInfo(
        engine="yara",
        name=YARA_ENGINE,
        version=str(yara.__version__),
        library_version=str(yara.YARA_VERSION),
    )


class YaraRefused(Exception):
    def __init__(self, code: RuleRefusal) -> None:
        super().__init__(code)
        self.code: RuleRefusal = code


@dataclass(frozen=True)
class YaraRuleHeader:
    rule_id: str
    title: str | None
    declared_status: str | None


def check_rule(source: Any) -> YaraRuleHeader:
    """Compile one entry on its own: exactly one rule, no imports or includes."""
    if not isinstance(source, str) or not source.strip():
        raise YaraRefused("syntax_error")
    if len(source.encode()) > RULE_SOURCE_MAX:
        raise YaraRefused("rule_too_long")
    if _IMPORT.search(source):
        raise YaraRefused("module_import")
    if _INCLUDE.search(source):
        raise YaraRefused("include")
    yara = _yara()
    try:
        compiled = yara.compile(source=source, includes=False)
    except yara.SyntaxError:
        raise YaraRefused("syntax_error") from None
    except yara.Error:
        raise YaraRefused("syntax_error") from None
    rules = list(compiled)
    if len(rules) != 1:
        raise YaraRefused("rule_count")
    rule = rules[0]
    meta = dict(rule.meta or {})
    status = meta.get("status")
    if status is not None and status not in _STATUSES:
        raise YaraRefused("invalid_status")
    if status == "unsupported":
        raise YaraRefused("declared_unsupported")
    title = meta.get("title") if isinstance(meta.get("title"), str) else None
    return YaraRuleHeader(
        rule_id=str(rule.identifier),
        title=title[:200] if title else None,
        declared_status=status,
    )


@dataclass(frozen=True)
class StringHit:
    string_id: str
    offset: int
    length: int


@dataclass(frozen=True)
class RuleHit:
    namespace: str
    hits: tuple[StringHit, ...]
    total: int
    """Every string instance the engine reported (`hits` holds the first ones by offset)."""


class ScanTimeout(Exception):
    pass


class ScanFailed(Exception):
    pass


@dataclass(frozen=True)
class CompiledSet:
    rules: Any

    def scan(self, data: bytes, *, timeout: int, max_citations: int) -> list[RuleHit]:
        yara = _yara()
        try:
            matches = self.rules.match(data=data, timeout=timeout)
        except yara.TimeoutError:
            raise ScanTimeout from None
        except yara.Error:
            raise ScanFailed from None
        out = []
        for m in matches:
            hits = sorted(
                (
                    StringHit(str(s.identifier), int(i.offset), int(i.matched_length))
                    for s in m.strings
                    for i in s.instances
                ),
                key=lambda h: (h.offset, h.string_id, h.length),
            )
            out.append(RuleHit(str(m.namespace), tuple(hits[:max_citations]), len(hits)))
        return out


def compile_set(sources: dict[str, str]) -> CompiledSet:
    """The loaded rules in one compiled set, one namespace per rule (its profile ordinal)."""
    yara = _yara()
    return CompiledSet(yara.compile(sources=sources, includes=False))
