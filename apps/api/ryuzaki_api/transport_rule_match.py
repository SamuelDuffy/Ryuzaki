"""Wire types of the rule-matching routes (gap 13). The shared contract lives in
ryuzaki_core.schemas.rule_match; these are the response envelopes."""

from __future__ import annotations

from typing import Literal

from pydantic import Field
from ryuzaki_core.schemas.evidence import CaseSnapshot
from ryuzaki_core.schemas.rule_match import RuleEngine, RuleProfileInfo, RuleRunResult

from .transport import _Out


class RuleEngineStatus(_Out):
    """Whether an engine is installed as pinned on this machine."""

    engine: RuleEngine
    name: str
    pinned_version: str
    available: bool
    installed_version: str | None = None
    library_version: str | None = None
    reason: Literal["not_installed", "version_mismatch"] | None = None


class RuleProfilesResponse(_Out):
    """The case's imported rule profiles (read-only; a change is a new version)."""

    profiles: list[RuleProfileInfo]
    engines: list[RuleEngineStatus]
    log_schema_fields: list[str] = Field(description="The fields of ryuzaki-process-jsonl-v1.")


class RuleRunResponse(_Out):
    """One profile over the chosen exhibits: statuses, outcomes and review candidates."""

    snapshot: CaseSnapshot
    result: RuleRunResult
