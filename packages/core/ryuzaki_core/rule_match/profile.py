"""Rule profiles (`ryuzaki-rule-profile-v1`): one YAML document per profile.

```yaml
format: ryuzaki-rule-profile-v1
name: Synthetic process rules
version: "1.0.0"
engine: sigma                      # or yara
log_schema: ryuzaki-process-jsonl-v1   # Sigma only
limits:                            # optional; each at most the engine ceiling
  max_target_bytes: 65536
rules:
  - {title: ..., id: <uuid>, status: test, logsource: {...}, detection: {...}}  # Sigma
  - |                                                                            # YARA
    rule synthetic_marker { strings: $a = "MARKER" condition: $a }
```

The document is read with a safe loader that also refuses aliases (no expansion bombs) and is
size-capped. A structural problem refuses the whole profile (`ProfileError`, a code and a
message that never quotes the file). A rule outside the supported subset is kept as `refused`
with its reason, so the profile still states every rule it holds.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Literal, cast

import yaml

from ..schemas.rule_match import (
    PROFILE_NAME_MAX,
    PROFILE_VERSION_MAX,
    RULE_PROFILE_FORMAT,
    RULES_PER_PROFILE_MAX,
    SIGMA_LOG_SCHEMA,
    DeclaredStatus,
    RuleEngine,
    RuleEngineInfo,
    RuleInfo,
    RuleLimits,
)
from . import sigma, yara_scan

PROFILE_BYTES_MAX = 512 * 1024
LIMIT_CEILINGS = RuleLimits(
    max_targets=20,
    max_target_bytes=8 * 1024 * 1024,
    max_total_bytes=32 * 1024 * 1024,
    max_line_bytes=64 * 1024,
    max_records=100_000,
    max_evaluations=2_000_000,
    max_candidates=500,
    max_citations=20,
    timeout_seconds=10,
)
_TOP_KEYS = frozenset({"format", "name", "version", "engine", "log_schema", "limits", "rules"})


class ProfileError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class _NoAliasLoader(yaml.SafeLoader):
    def compose_node(self, parent: Any, index: Any) -> Any:
        if self.check_event(yaml.AliasEvent):
            raise yaml.YAMLError("aliases are not supported")
        return super().compose_node(parent, index)


def sigma_engine() -> RuleEngineInfo:
    return RuleEngineInfo(
        engine="sigma", name=sigma.SIGMA_ENGINE, version=sigma.SIGMA_ENGINE_VERSION
    )


def current_engine(engine: RuleEngine) -> RuleEngineInfo:
    """The installed engine (`yara_scan.YaraUnavailable` if YARA is not the pinned one)."""
    return sigma_engine() if engine == "sigma" else yara_scan.engine_info()


def _canonical_sha256(obj: Any) -> str:
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode()).hexdigest()


@dataclass(frozen=True)
class LoadedRule:
    info: RuleInfo
    sigma_rule: sigma.SigmaRule | None = None
    yara_source: str | None = None


@dataclass(frozen=True)
class ParsedProfile:
    name: str
    version: str
    engine: RuleEngineInfo
    log_schema: Literal["ryuzaki-process-jsonl-v1"] | None
    limits: RuleLimits
    rules: tuple[LoadedRule, ...]


def _text(doc: dict[str, Any], key: str, limit: int) -> str:
    v = doc.get(key)
    if isinstance(v, int | float) and not isinstance(v, bool):
        v = str(v)
    if not isinstance(v, str) or not v.strip() or len(v.strip()) > limit:
        raise ProfileError("invalid_profile", f"The profile needs a {key} of 1 to {limit} chars.")
    return v.strip()


def _limits(raw: Any) -> RuleLimits:
    if raw is None:
        return LIMIT_CEILINGS
    ceilings = LIMIT_CEILINGS.model_dump()
    if not isinstance(raw, dict) or not set(raw) <= set(ceilings):
        raise ProfileError("invalid_limits", "The profile's limits name an unknown limit.")
    for k, v in raw.items():
        if not isinstance(v, int) or isinstance(v, bool) or not 1 <= v <= ceilings[k]:
            raise ProfileError(
                "invalid_limits", f"Limit {k} must be an integer from 1 to {ceilings[k]}."
            )
    return RuleLimits(**{**ceilings, **raw})


def _sigma_rule(ordinal: int, raw: Any, seen: set[str]) -> LoadedRule:
    rule_id, title, declared = rule_header_fields(raw)
    sha = _canonical_sha256(raw)
    try:
        compiled = sigma.compile_rule(raw)
    except sigma.SigmaRefused as e:
        return LoadedRule(
            RuleInfo(
                ordinal=ordinal,
                rule_id=rule_id,
                title=title,
                declared_status=declared,
                rule_sha256=sha,
                load_status="refused",
                refusal=e.code,
            )
        )
    if compiled.rule_id in seen:
        return LoadedRule(
            RuleInfo(
                ordinal=ordinal,
                rule_id=rule_id,
                title=title,
                declared_status=declared,
                rule_sha256=sha,
                load_status="refused",
                refusal="duplicate_id",
            )
        )
    seen.add(compiled.rule_id)
    info = RuleInfo(
        ordinal=ordinal,
        rule_id=compiled.rule_id,
        title=title,
        declared_status=declared,
        rule_sha256=sha,
        load_status="loaded",
    )
    return LoadedRule(info, sigma_rule=compiled)


def rule_header_fields(raw: Any) -> tuple[str | None, str | None, DeclaredStatus | None]:
    rule_id, title, status = sigma.rule_header(raw)
    return rule_id, title, cast(DeclaredStatus | None, status)


def _yara_rule(ordinal: int, raw: Any, seen: set[str]) -> LoadedRule:
    text = raw if isinstance(raw, str) else ""
    sha = hashlib.sha256(text.encode()).hexdigest()

    def refused(code: Any, rule_id: str | None = None) -> LoadedRule:
        return LoadedRule(
            RuleInfo(
                ordinal=ordinal,
                rule_id=rule_id,
                rule_sha256=sha,
                load_status="refused",
                refusal=code,
            )
        )

    try:
        header = yara_scan.check_rule(raw)
    except yara_scan.YaraRefused as e:
        return refused(e.code)
    if header.rule_id in seen:
        return refused("duplicate_id", header.rule_id)
    seen.add(header.rule_id)
    info = RuleInfo(
        ordinal=ordinal,
        rule_id=header.rule_id,
        title=header.title,
        declared_status=cast(DeclaredStatus | None, header.declared_status),
        rule_sha256=sha,
        load_status="loaded",
    )
    return LoadedRule(info, yara_source=text)


def parse_profile(data: bytes) -> ParsedProfile:
    """A profile file, compiled with the installed engine (`ProfileError` if refused)."""
    if len(data) > PROFILE_BYTES_MAX:
        raise ProfileError("profile_too_large", f"A profile is at most {PROFILE_BYTES_MAX} bytes.")
    try:
        doc = yaml.load(data.decode("utf-8"), Loader=_NoAliasLoader)
    except (UnicodeDecodeError, yaml.YAMLError, RecursionError):
        raise ProfileError(
            "invalid_profile", "The profile is not one UTF-8 YAML document."
        ) from None
    if not isinstance(doc, dict):
        raise ProfileError("invalid_profile", "The profile is not a YAML mapping.")
    if doc.get("format") != RULE_PROFILE_FORMAT:
        raise ProfileError(
            "unsupported_profile", f"The profile format must be {RULE_PROFILE_FORMAT}."
        )
    if not set(doc) <= _TOP_KEYS:
        raise ProfileError("invalid_profile", "The profile has a key this format does not know.")
    engine = doc.get("engine")
    if engine not in ("sigma", "yara"):
        raise ProfileError("unsupported_engine", "The engine must be sigma or yara.")
    log_schema = doc.get("log_schema")
    if engine == "sigma" and log_schema != SIGMA_LOG_SCHEMA:
        raise ProfileError(
            "unsupported_log_schema", f"A Sigma profile reads the {SIGMA_LOG_SCHEMA} schema only."
        )
    if engine == "yara" and log_schema is not None:
        raise ProfileError("invalid_profile", "A YARA profile has no log schema.")
    name = _text(doc, "name", PROFILE_NAME_MAX)
    version = _text(doc, "version", PROFILE_VERSION_MAX)
    limits = _limits(doc.get("limits"))
    rules = doc.get("rules")
    if not isinstance(rules, list) or not rules or len(rules) > RULES_PER_PROFILE_MAX:
        raise ProfileError(
            "invalid_profile", f"A profile lists 1 to {RULES_PER_PROFILE_MAX} rules."
        )
    try:
        info = current_engine(engine)
    except yara_scan.YaraUnavailable:
        raise ProfileError(
            "engine_unavailable",
            f"The pinned YARA engine ({yara_scan.YARA_ENGINE} {yara_scan.YARA_PINNED_VERSION}) "
            "is not installed.",
        ) from None
    seen: set[str] = set()
    make = _sigma_rule if engine == "sigma" else _yara_rule
    loaded = tuple(make(i, r, seen) for i, r in enumerate(rules))
    return ParsedProfile(
        name=name,
        version=version,
        engine=info,
        log_schema=SIGMA_LOG_SCHEMA if engine == "sigma" else None,
        limits=limits,
        rules=loaded,
    )
