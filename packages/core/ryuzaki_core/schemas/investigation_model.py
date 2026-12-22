"""The local model investigator's pins and run summary (`investigation-model-v1`).

`ModelAgentManifest` is recorded with a `local_model` investigation job when it is created: the
agent version, the versioned system prompt and tool schema files by name and SHA-256 of their
exact bytes, and the pinned model revision. A run checks that the installed files still have
those hashes; if not, the job cannot run as pinned and fails explicitly (no silent drift).

`ModelRunSummary` is what one run of the model loop spent and what the deterministic checks
removed: model turns, token counts as the runtime reported them (None when it reported none),
tool calls the model proposed that were refused before any read, and the citations,
observations and leads dropped or downgraded by validation. It holds counts and a stop reason,
never prompt text, model output or evidence.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .evidence import SHA256_PATTERN, _Frozen

MODEL_AGENT_SCHEMA_VERSION: Literal["investigation-model-v1"] = "investigation-model-v1"

StopReason = Literal[
    "submitted",
    "budget",
    "turn_limit",
    "no_submission",
    "context_limit",
]
"""`submitted`: the model called `submit_leads`. `budget`: a frozen job budget ran out (the
model was then asked once to submit what it had). `turn_limit`: the agent's turn cap.
`no_submission`: the model stopped without calling a tool twice in a row. `context_limit`: the
conversation reached the runtime's input limit."""


class ModelAgentManifest(_Frozen):
    schema_version: Literal["investigation-model-v1"] = MODEL_AGENT_SCHEMA_VERSION
    agent_version: str = Field(min_length=1, max_length=64)
    prompt_name: str = Field(min_length=1, max_length=120)
    prompt_sha256: str = Field(pattern=SHA256_PATTERN)
    tool_schema_name: str = Field(min_length=1, max_length=120)
    tool_schema_sha256: str = Field(pattern=SHA256_PATTERN)
    model_revision: str = Field(min_length=1, max_length=128)


class ModelRunSummary(_Frozen):
    schema_version: Literal["investigation-model-v1"] = MODEL_AGENT_SCHEMA_VERSION
    stop_reason: StopReason
    n_model_turns: int = Field(ge=0)
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    n_tool_calls_proposed: int = Field(ge=0)
    n_tool_calls_rejected: int = Field(ge=0)
    """Proposed calls refused by the agent before any read: an unknown tool, arguments that
    fail the schema, a ref or account the job has not seen, or too many calls in one turn."""
    n_malformed_tool_calls: int = Field(ge=0)
    """Calls the runtime could not parse as a JSON object."""
    n_leads_submitted: int = Field(ge=0)
    n_leads_dropped: int = Field(ge=0)
    """Submitted leads that could not be built (an invalid typed claim, or over the cap)."""
    n_leads_downgraded: int = Field(ge=0)
    """Leads submitted as `draft` and emitted as `unresolved` by the agent's checks."""
    n_citations_dropped: int = Field(ge=0)
    """Citations that did not resolve to an artifact this job read in its pinned snapshot, or
    whose observed field the artifact does not have."""
