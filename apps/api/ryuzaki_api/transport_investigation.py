"""Wire types of the investigation job routes (AI-1). The shared contracts (`InvestigationJob`,
`InvestigationRun`, `LeadDraft`) live in ryuzaki_core.schemas.investigation; these are the
request and response envelopes."""

from __future__ import annotations

from typing import Literal

from pydantic import Field
from ryuzaki_core.schemas.investigation import (
    EXHIBITS_MAX,
    QUERIES_MAX,
    QUESTION_MAX_CHARS,
    AgentKind,
    InvestigationBudget,
    InvestigationJob,
    InvestigationRun,
)
from ryuzaki_core.schemas.investigation_model import ModelAgentManifest, ModelRunSummary
from ryuzaki_core.schemas.investigation_safety import InvestigationSafetyCounts
from ryuzaki_core.schemas.investigation_v2 import AnyLeadDraft

from .transport import _In, _Out

JOBS_MAX = 50
"""Most investigation jobs kept with one case."""

DEFAULT_BUDGET = InvestigationBudget(
    max_tool_calls=60,
    max_records_returned=2000,
    max_bytes_returned=4 * 1024 * 1024,
    max_wall_ms=60_000,
)

VERIFICATION_LABEL: Literal["Draft, not verified"] = "Draft, not verified"


class InvestigationCreateRequest(_In):
    question: str = Field(min_length=1, max_length=QUESTION_MAX_CHARS)
    queries: list[str] = Field(default_factory=list, max_length=QUERIES_MAX)
    """Case search queries (RP04 grammar, each at most `QUERY_MAX_CHARS`); none: the baseline
    searches the question's long words."""
    exhibits: list[str] = Field(default_factory=list, max_length=EXHIBITS_MAX)
    """The authorized exhibit set; empty: every exhibit of the current snapshot."""
    agent_kind: AgentKind = "deterministic_baseline"
    budget: InvestigationBudget | None = None


class InvestigationOut(_Out):
    job: InvestigationJob
    run: InvestigationRun | None
    current: bool
    """Whether the case still has the job's pinned snapshot."""
    agent_manifest: ModelAgentManifest | None = None
    """Local model jobs: the prompt and tool schema hashes and model revision pinned at
    creation."""
    model_run: ModelRunSummary | None = None
    """Local model jobs, once run: turns, tokens, rejected calls and dropped citations."""
    safety: InvestigationSafetyCounts | None = None
    """The run's safety counts (None before it runs, and for runs stored before they were
    recorded)."""
    verification: Literal["Draft, not verified"] = VERIFICATION_LABEL


class ModelAgentAvailability(_Out):
    """The local model agent as Settings configures it (the endpoint is never returned)."""

    enabled: bool
    model_revision: str | None = None
    manifest: ModelAgentManifest | None = None
    """What a new job would pin: agent version, prompt and tool schema hashes."""


class InvestigationsResponse(_Out):
    jobs: list[InvestigationOut]
    model_agent_enabled: bool
    """Whether a local model endpoint is configured (off by default)."""
    model_agent: ModelAgentAvailability | None = None


class InvestigationLeadsResponse(_Out):
    job_id: str
    verification: Literal["Draft, not verified"] = VERIFICATION_LABEL
    """Every lead is an agent draft: never a finding until a reviewer verifies it."""
    leads: list[AnyLeadDraft]
    """`investigation-lead-v2` from the current baseline; jobs run before it keep v1."""
