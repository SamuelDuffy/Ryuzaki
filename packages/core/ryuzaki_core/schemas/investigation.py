"""Scoped investigation jobs and lead drafts (agent investigator, slice 1: AI-1).

An `InvestigationJob` is one case-bound run of an investigation agent. It is pinned, at
creation, to:

- the case and the case snapshot (`snapshot_id`) it may read;
- the authorized exhibit set (a subset of that snapshot's exhibits);
- the agent kind and version (the deterministic search-and-rules baseline, or a local model
  adapter) and the read-only tool schema version;
- frozen budgets: tool calls, records returned, bytes returned, wall time.

The agent reads the case only through the typed read-only tools (search, artifact lookup,
timeline, relationships). Each tool call is logged as an `InvestigationToolCall`: the tool,
an outcome, counts and digests. A tool call log never holds a query, a snippet or message
text, and never holds model reasoning.

The agent writes only `LeadDraft`s into the job's own draft store. A lead draft is a typed
proposal, never a finding: its status is `draft` (it cites supporting evidence) or
`unresolved` (the record is insufficient). Promotion to a reviewed finding is an explicit
reviewer action owned by another contract (AI-3 builds the verification on `LeadDraft`); no
field here marks a draft verified.

Text fields (objective question, claim, uncertainty, alternative, discriminator) are
examiner-authored or generated from fixed templates over metadata. They are kept in case
storage only; logs and the audit trail carry ids, counts and hashes.
"""

from __future__ import annotations

import hashlib
import re
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .artifacts import ArtifactRef
from .evidence import (
    DIGEST_ID_PATTERN,
    EVIDENCE_CASE_ID_PATTERN,
    EVIDENCE_FILE_ID_PATTERN,
    SHA256_PATTERN,
    _Frozen,
    canonical_json,
    digest_id,
    exhibit_number,
)

INVESTIGATION_SCHEMA_VERSION: Literal["investigation-v1"] = "investigation-v1"
TOOL_SCHEMA_VERSION: Literal["investigation-tools-v1"] = "investigation-tools-v1"

QUESTION_MAX_CHARS = 300
STATEMENT_MAX_CHARS = 2000
QUERIES_MAX = 8
QUERY_MAX_CHARS = 500
"""Same limit as the case search grammar (RP04)."""
EXHIBITS_MAX = 100
REFS_MAX = 50
"""Most refs in one list of one lead draft."""

LEAD_ID_PATTERN = r"^L[1-9][0-9]{0,2}$"

AgentKind = Literal["deterministic_baseline", "local_model"]
"""`deterministic_baseline`: fixed search-and-rules runner, no model. `local_model`: an adapter
over a model that runs inside the agency boundary (network export disabled)."""

ToolName = Literal["search", "artifact_lookup", "timeline", "relationships"]

ToolCallOutcome = Literal[
    "ok",
    "refused_out_of_scope",
    "refused_other_case",
    "refused_snapshot_changed",
    "refused_budget",
    "invalid_request",
    "unavailable",
]
"""`refused_*` outcomes performed no read. `invalid_request`: the arguments failed validation
(for example a query the search grammar rejects). `unavailable`: the case or a source could
not be read."""

JobStatus = Literal["created", "completed", "inconclusive", "budget_exhausted", "failed"]

InconclusiveReason = Literal[
    "no_queries",
    "no_hits",
    "insufficient_support",
    "budget_exhausted",
    "snapshot_changed",
    "agent_unavailable",
]

LeadStatus = Literal["draft", "unresolved"]


class InvestigationBudget(_Frozen):
    """Frozen spend limits. A call that would exceed one is refused (`refused_budget`)."""

    max_tool_calls: int = Field(ge=1, le=500)
    max_records_returned: int = Field(ge=1, le=100_000)
    max_bytes_returned: int = Field(ge=1, le=64 * 1024 * 1024)
    max_wall_ms: int = Field(ge=1, le=3_600_000)


class AgentSpec(_Frozen):
    kind: AgentKind
    version: str = Field(min_length=1, max_length=64)
    model_revision: str | None = Field(default=None, max_length=128)
    """Pinned model identifier/revision for `local_model`; None for the baseline."""

    @model_validator(mode="after")
    def _revision_matches_kind(self) -> AgentSpec:
        if self.kind == "deterministic_baseline" and self.model_revision is not None:
            raise ValueError("the deterministic baseline has no model revision")
        if self.kind == "local_model" and not self.model_revision:
            raise ValueError("a local model agent must pin its model revision")
        return self


class InvestigationObjective(_Frozen):
    """The briefing: the examiner's question and optional explicit search queries.

    Queries use the case search grammar (RP04). Examiner text: case storage only.
    """

    question: str = Field(min_length=1, max_length=QUESTION_MAX_CHARS)
    queries: tuple[str, ...] = Field(default=(), max_length=QUERIES_MAX)

    @field_validator("queries")
    @classmethod
    def _queries_bounded(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        for q in v:
            if not q.strip() or len(q) > QUERY_MAX_CHARS:
                raise ValueError("each query must be 1..500 non-blank characters")
        return v


class InvestigationJob(_Frozen):
    """One case-bound investigation job, pinned at creation."""

    schema_version: Literal["investigation-v1"] = INVESTIGATION_SCHEMA_VERSION
    job_id: str = Field(pattern=DIGEST_ID_PATTERN)
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    snapshot_id: str = Field(pattern=DIGEST_ID_PATTERN)
    authorized_exhibits: tuple[str, ...] = Field(min_length=1, max_length=EXHIBITS_MAX)
    agent: AgentSpec
    tool_schema_version: Literal["investigation-tools-v1"] = TOOL_SCHEMA_VERSION
    budget: InvestigationBudget
    objective: InvestigationObjective
    created_at: str = Field(min_length=1, max_length=40)

    @field_validator("authorized_exhibits")
    @classmethod
    def _exhibits_sorted_unique(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        for fid in v:
            if not re.match(EVIDENCE_FILE_ID_PATTERN, fid):
                raise ValueError("authorized exhibits must be exhibit ids (E<n>)")
        if len(set(v)) != len(v):
            raise ValueError("authorized exhibits must be unique")
        return tuple(sorted(v, key=exhibit_number))

    def objective_sha256(self) -> str:
        return hashlib.sha256(canonical_json(self.objective.model_dump()).encode()).hexdigest()


class InvestigationToolCall(_Frozen):
    """One logged tool call: counts and digests only, never text."""

    seq: int = Field(ge=1)
    tool: ToolName
    tool_schema_version: Literal["investigation-tools-v1"] = TOOL_SCHEMA_VERSION
    params_sha256: str = Field(pattern=SHA256_PATTERN)
    """SHA-256 of the canonical call parameters (a query is hashed, never stored here)."""
    exhibits: tuple[str, ...] = Field(default=(), max_length=EXHIBITS_MAX)
    """Exhibit ids the call asked to read (scope), not text."""
    outcome: ToolCallOutcome
    n_records_returned: int = Field(ge=0)
    n_bytes_returned: int = Field(ge=0)
    result_digest: str | None = Field(default=None, pattern=DIGEST_ID_PATTERN)
    """Digest of the ordered result refs: the stable result reference for replay."""


class InvestigationSpend(_Frozen):
    n_tool_calls: int = Field(ge=0)
    n_records_returned: int = Field(ge=0)
    n_bytes_returned: int = Field(ge=0)
    wall_ms: int = Field(ge=0)
    n_refused: int = Field(ge=0)


class InvestigationRun(_Frozen):
    """The outcome of running a job: status, the ordered tool-call log and the spend."""

    schema_version: Literal["investigation-v1"] = INVESTIGATION_SCHEMA_VERSION
    job_id: str = Field(pattern=DIGEST_ID_PATTERN)
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    snapshot_id: str = Field(pattern=DIGEST_ID_PATTERN)
    status: JobStatus
    inconclusive_reason: InconclusiveReason | None = None
    tool_calls: tuple[InvestigationToolCall, ...] = ()
    spend: InvestigationSpend
    n_leads: int = Field(ge=0)
    leads_digest: str | None = Field(default=None, pattern=DIGEST_ID_PATTERN)
    """Digest of the ordered lead drafts' `draft_digest()` values (determinism check)."""

    @model_validator(mode="after")
    def _reason_matches_status(self) -> InvestigationRun:
        if self.status == "inconclusive" and self.inconclusive_reason is None:
            raise ValueError("an inconclusive run states its reason")
        if self.status in ("created", "completed") and self.inconclusive_reason is not None:
            raise ValueError("only an unfinished or inconclusive run has a reason")
        return self


class LeadDraft(_Frozen):
    """A typed lead proposed by an agent. A draft, not verified: never a finding."""

    schema_version: Literal["investigation-v1"] = INVESTIGATION_SCHEMA_VERSION
    lead_id: str = Field(pattern=LEAD_ID_PATTERN)
    job_id: str = Field(pattern=DIGEST_ID_PATTERN)
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    snapshot_id: str = Field(pattern=DIGEST_ID_PATTERN)
    question: str = Field(min_length=1, max_length=QUESTION_MAX_CHARS)
    scoped_claim: str = Field(min_length=1, max_length=STATEMENT_MAX_CHARS)
    observed_facts: tuple[ArtifactRef, ...] = Field(default=(), max_length=REFS_MAX)
    uncertainty: str = Field(min_length=1, max_length=STATEMENT_MAX_CHARS)
    supporting_refs: tuple[ArtifactRef, ...] = Field(default=(), max_length=REFS_MAX)
    contrary_refs: tuple[ArtifactRef, ...] = Field(default=(), max_length=REFS_MAX)
    alternative_explanation: str = Field(min_length=1, max_length=STATEMENT_MAX_CHARS)
    discriminator: str = Field(min_length=1, max_length=STATEMENT_MAX_CHARS)
    """An actionable check that would tell the claim from the alternative."""
    status: LeadStatus

    @model_validator(mode="after")
    def _consistent(self) -> LeadDraft:
        refs = (*self.observed_facts, *self.supporting_refs, *self.contrary_refs)
        if any(r.case_id != self.case_id for r in refs):
            raise ValueError("every ref must belong to the lead's case")
        if self.status == "draft" and not (self.observed_facts and self.supporting_refs):
            raise ValueError("a draft lead cites observed facts and supporting refs")
        supporting = {r.artifact_id() for r in self.supporting_refs}
        if any(r.artifact_id() in supporting for r in self.contrary_refs):
            raise ValueError("a ref cannot both support and contradict one lead")
        return self

    def draft_digest(self) -> str:
        """Content digest: changes whenever any field changes (review invalidation)."""
        return digest_id(self.model_dump(mode="json"))
