"""Effective settings of this service, read-only (Settings > Storage, Models and tools,
Deployment).

`GET /v1/settings/effective` reports what the running service actually uses: where saved cases
are kept and how much they occupy, the retention default and limit, the intake and upload limits,
whether the audit trail is persistent, the build id, and which optional local tools are
configured. Nothing here is configurable through the API: each value names the setting or
environment variable that controls it, so the examiner can see what applies and why. No case
content, file name or free text is read or returned; secrets are not returned (a configured
endpoint is reported as configured, never by its URL).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict

from .audit import AUDIT_ENV
from .failures import CORPUS_DIR_ENV
from .investigations import model_agent_enabled
from .lambdag_view import REFERENCE_ENV, _reference_path
from .precedents import PRECEDENTS_DIR_ENV
from .research import ARTIFACTS_DIR_ENV
from .routes import Services, services
from .scoring_wiring import PROFILE_ENV
from .settings import API_VERSION, CASES_DIR_ENV, build_is_pinned, default_cases_dir


class _Out(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class StorageOut(_Out):
    cases_dir: str
    """Where saved cases (metadata and exhibit bytes) are kept on this computer."""
    cases_dir_source: Literal["environment", "default", "service"]
    """`environment` = RYUZAKI_CASES_DIR; `default` = data/cases in the checkout (gitignored);
    `service` = set by the program that started the service (a test or demo harness)."""
    n_cases: int
    stored_bytes: int
    """Bytes under the cases folder now (every case, its exhibits, review and lab files)."""


class RetentionDefaultsOut(_Out):
    default_days: int
    """A new case is kept this many days unless its retention is changed."""
    max_days: int
    purge: str
    """When expired cases are deleted."""


class LimitsOut(_Out):
    max_file_bytes: int
    """A chat or text exhibit."""
    max_artifact_bytes: int
    """An image, PDF, media or unsupported exhibit."""
    max_case_files: int
    intake_max_items: int
    intake_max_open_batches: int
    intake_max_batch_bytes: int
    intake_idle_abandon_hours: float


class ToolOut(_Out):
    tool_id: str
    label: str
    available: bool
    controlled_by: str
    """The setting or environment variable that turns it on."""
    when_absent: str
    """What still works, or what is unavailable, without it."""


class DeploymentOut(_Out):
    api_version: str
    build_id: str
    build_pinned: bool
    """False when RYUZAKI_BUILD_COMMIT is unset: the build id names a release, not the code."""
    audit_persistent: bool
    """False = the audit trail is held in memory only (RYUZAKI_AUDIT_LOG unset)."""
    audit_controlled_by: str
    intake_worker: bool
    n_model_profiles: int
    validated_profile_loaded: bool


class EffectiveSettings(_Out):
    schema_version: Literal["effective-settings-v1"] = "effective-settings-v1"
    storage: StorageOut
    retention: RetentionDefaultsOut
    limits: LimitsOut
    tools: list[ToolOut]
    deployment: DeploymentOut


settings_router = APIRouter(prefix="/v1/settings", tags=["settings"])


def _dir_bytes(root: Path) -> tuple[int, int]:
    """(number of case folders, total bytes under root); (0, 0) when it does not exist."""
    if not root.is_dir():
        return 0, 0
    n_cases = sum(1 for p in root.iterdir() if p.is_dir())
    total = 0
    for dirpath, _dirs, files in os.walk(root):
        for f in files:
            try:
                total += (Path(dirpath) / f).stat().st_size
            except OSError:
                continue
    return n_cases, total


def _cases_dir_source(d: Path) -> Literal["environment", "default", "service"]:
    env = os.environ.get(CASES_DIR_ENV)
    if env and Path(env) == d:
        return "environment"
    return "default" if d == default_cases_dir() else "service"


def _is_dir(p: object) -> bool:
    return isinstance(p, Path | str) and Path(p).is_dir()


@settings_router.get("/effective", response_model=EffectiveSettings)
def effective_settings(
    request: Request, svc: Annotated[Services, Depends(services)]
) -> EffectiveSettings:
    st = svc.settings
    state = request.app.state
    n_cases, stored = _dir_bytes(st.cases_dir)
    failure_dir = getattr(state, "failure_corpus_dir", None) or os.environ.get(CORPUS_DIR_ENV)
    assistant = any(
        getattr(state, k, None) is not None
        for k in ("extractor", "describer", "review_phraser", "alternatives_phraser", "mapper")
    )
    validated = any(not p.is_mock for p in svc.profiles.values())
    tools = [
        ToolOut(
            tool_id="scoring_profile",
            label="Validated comparison profile",
            available=validated,
            controlled_by=PROFILE_ENV,
            when_absent="Only the mock profile is loaded: comparisons give uncalibrated test "
            "output; descriptive case measurements still work.",
        ),
        ToolOut(
            tool_id="local_assistant",
            label="Local assistant (plan, describe, mapping proposals)",
            available=assistant,
            controlled_by="RYUZAKI_AGENT_URL",
            when_absent="Proposals are unavailable; every step can be done by hand.",
        ),
        ToolOut(
            tool_id="investigation_model",
            label="Investigation model agent",
            available=model_agent_enabled(st),
            controlled_by="RYUZAKI_MODEL_ENDPOINT and RYUZAKI_MODEL_REVISION (see Models)",
            when_absent="Investigation jobs use the deterministic baseline only.",
        ),
        ToolOut(
            tool_id="grammar_reference",
            label="Grammar view reference (LambdaG)",
            available=(p := _reference_path()) is not None and p.is_file(),
            controlled_by=REFERENCE_ENV,
            when_absent="The grammar view is unavailable.",
        ),
        ToolOut(
            tool_id="research_artifacts",
            label="Validation run records",
            available=_is_dir(getattr(state, "artifacts_dir", None)),
            controlled_by=ARTIFACTS_DIR_ENV,
            when_absent="Methods and validation shows no runs.",
        ),
        ToolOut(
            tool_id="precedents",
            label="Precedent collection",
            available=_is_dir(getattr(state, "precedents_dir", None)),
            controlled_by=PRECEDENTS_DIR_ENV,
            when_absent="Precedents are unavailable.",
        ),
        ToolOut(
            tool_id="failure_corpus",
            label="Method failure records",
            available=_is_dir(failure_dir),
            controlled_by=CORPUS_DIR_ENV,
            when_absent="Method failures are unavailable.",
        ),
    ]
    return EffectiveSettings(
        storage=StorageOut(
            cases_dir=str(st.cases_dir),
            cases_dir_source=_cases_dir_source(st.cases_dir),
            n_cases=n_cases,
            stored_bytes=stored,
        ),
        retention=RetentionDefaultsOut(
            default_days=st.case_retention_days,
            max_days=st.max_case_retention_days,
            purge="When the service starts and on every case request after the deadline.",
        ),
        limits=LimitsOut(
            max_file_bytes=st.max_file_bytes,
            max_artifact_bytes=st.max_artifact_bytes,
            max_case_files=st.max_case_files,
            intake_max_items=st.intake_max_items,
            intake_max_open_batches=st.intake_max_open_batches,
            intake_max_batch_bytes=st.intake_max_batch_bytes,
            intake_idle_abandon_hours=st.intake_idle_abandon.total_seconds() / 3600,
        ),
        tools=tools,
        deployment=DeploymentOut(
            api_version=API_VERSION,
            build_id=svc.code_version,
            build_pinned=build_is_pinned(svc.code_version),
            audit_persistent=svc.audit.persistent,
            audit_controlled_by=AUDIT_ENV,
            intake_worker=st.intake_worker,
            n_model_profiles=len(svc.profiles),
            validated_profile_loaded=validated,
        ),
    )
