"""Local model runtime contracts (`local-model-v1`): the model registry entry and the typed chat
exchange between the investigation agent and a local OpenAI-compatible loopback runtime.

Registry. A `ModelRegistryEntry` pins one model: its Hugging Face id and 40-hex revision, every
file it needs with SHA-256 and size, its licence, purpose, context size, the name the runtime
serves it under, and its evaluation status. The status is `unevaluated` until a run under
artifacts/runs/<run_id>/ says otherwise (`evaluation_run_id` names that run); the registry never
carries a metric.

Chat. `chat(messages, tools, budget) -> ChatResponse` is the one call an agent makes. Messages
and tool results are text the agent built from scoped tool results; they are never logged. The
response records what actually answered (`AnsweredBy`): the runtime kind and version, the model
name the runtime reported and the pinned id and revision that name was verified against. A
client refuses (raises) rather than return an answer from anything other than the pin.

Score semantics: nothing here is a probability or a score. A response is a draft proposal for
the agent's deterministic checks, never a finding.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

SCHEMA_VERSION: Literal["local-model-v1"] = "local-model-v1"

HfRevision = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]
"""A full Hugging Face commit hash; a branch or tag name is not a pin."""
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]

EvaluationStatus = Literal["unevaluated", "dev_only", "passed_release_gate", "failed_release_gate"]
"""`unevaluated` by default. `dev_only`: run on development families only, so it says nothing
about held-out performance. `passed_release_gate` / `failed_release_gate`: a frozen-gate run
under artifacts/runs/<evaluation_run_id>/ decided it."""

RuntimeKind = Literal["llama_cpp", "ollama"]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# -- registry ---------------------------------------------------------------------------------


class ModelFile(_Frozen):
    path: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9._\-][A-Za-z0-9._\-/]*$")]
    """Path inside the Hugging Face repo at the pinned revision (no leading slash, no `..`)."""
    sha256: Sha256
    size_bytes: Annotated[int, Field(gt=0)]

    @model_validator(mode="after")
    def _no_parent(self) -> ModelFile:
        if ".." in self.path.split("/"):
            raise ValueError("a model file path may not contain '..'")
        return self


class ModelRegistryEntry(_Frozen):
    model_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9._\-]+/[A-Za-z0-9._\-]+$")]
    """Hugging Face repo id, `org/name`."""
    revision: HfRevision
    files: Annotated[tuple[ModelFile, ...], Field(min_length=1)]
    weights_file: str
    """The file (one of `files`) a runtime loads: a GGUF for llama.cpp or Ollama."""
    licence: str
    purpose: str
    context_tokens: Annotated[int, Field(gt=0)]
    """The context the runtime is configured with for this model (not the model's maximum)."""
    served_name: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9._:\-/]+$")]
    """The name requests carry and the runtime must answer with (llama.cpp `--alias`, Ollama
    model name)."""
    trust_remote_code: Literal[False] = False
    """GGUF runtimes run no repo code; an entry that needs remote code is not accepted here."""
    evaluation_status: EvaluationStatus = "unevaluated"
    evaluation_run_id: str | None = None

    @model_validator(mode="after")
    def _consistent(self) -> ModelRegistryEntry:
        if self.weights_file not in {f.path for f in self.files}:
            raise ValueError("weights_file must be one of the entry's files")
        if len({f.path for f in self.files}) != len(self.files):
            raise ValueError("duplicate file path")
        evaluated = self.evaluation_status in ("passed_release_gate", "failed_release_gate")
        if evaluated != (self.evaluation_run_id is not None):
            raise ValueError("a release-gate status needs its run id, and only then")
        return self

    @property
    def weights(self) -> ModelFile:
        return next(f for f in self.files if f.path == self.weights_file)


class ModelRegistry(_Frozen):
    schema_version: Literal["local-model-v1"] = SCHEMA_VERSION
    models: tuple[ModelRegistryEntry, ...] = ()

    @model_validator(mode="after")
    def _unique(self) -> ModelRegistry:
        keys = [(m.model_id, m.revision) for m in self.models]
        names = [m.served_name for m in self.models]
        if len(set(keys)) != len(keys) or len(set(names)) != len(names):
            raise ValueError("each (model_id, revision) and served_name appears once")
        return self

    def get(self, model_id: str, revision: str) -> ModelRegistryEntry | None:
        return next(
            (m for m in self.models if (m.model_id, m.revision) == (model_id, revision)), None
        )

    def by_revision(self, revision: str) -> ModelRegistryEntry | None:
        hits = [m for m in self.models if m.revision == revision]
        return hits[0] if len(hits) == 1 else None


# -- chat exchange ------------------------------------------------------------------------------


class ModelPin(_Frozen):
    model_id: str
    revision: HfRevision


class ToolSpec(_Frozen):
    """One tool the model may call (OpenAI `function` tool). The agent executes calls itself,
    through its scoped tools; the model only proposes them."""

    name: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_\-]{1,64}$")]
    description: str
    parameters: dict[str, Any]
    """JSON Schema of the arguments object."""


class ToolCall(_Frozen):
    call_id: str
    name: str
    arguments: dict[str, Any]
    """Parsed from the model's JSON. A call whose arguments are not a JSON object is dropped and
    counted in `ChatResponse.malformed_tool_calls`."""


class ChatMessage(_Frozen):
    role: Literal["system", "user", "assistant", "tool"]
    content: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    """Assistant turns only: the calls the model proposed on that turn."""
    tool_call_id: str | None = None
    """Tool turns only: the call this message answers."""

    @model_validator(mode="after")
    def _shape(self) -> ChatMessage:
        if self.tool_calls and self.role != "assistant":
            raise ValueError("only an assistant message carries tool calls")
        if (self.role == "tool") != (self.tool_call_id is not None):
            raise ValueError("a tool message, and only a tool message, names its tool_call_id")
        return self


class ChatBudget(_Frozen):
    max_output_tokens: Annotated[int, Field(gt=0, le=8192)] = 512
    timeout_s: Annotated[float, Field(gt=0, le=600)] = 60.0
    max_input_chars: Annotated[int, Field(gt=0)] = 32_000
    """Total characters across messages and tool schemas; over it, the client refuses before
    sending (the agent must summarize or stop)."""


class AnsweredBy(_Frozen):
    runtime: RuntimeKind
    runtime_version: str
    """llama.cpp `build_info` or Ollama `version`, as the runtime reported it at detection."""
    reported_model: str
    """The `model` field of the runtime's response."""
    model_id: str
    revision: HfRevision
    weights_sha256: Sha256
    """The registry hash of the weights the runtime was verified to have loaded."""


class TokenUsage(_Frozen):
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class ChatResponse(_Frozen):
    schema_version: Literal["local-model-v1"] = SCHEMA_VERSION
    content: str
    """The assistant text ("" when the model only called tools). Never logged."""
    tool_calls: tuple[ToolCall, ...] = ()
    malformed_tool_calls: int = 0
    finish_reason: Literal["stop", "length", "tool_calls", "other"]
    answered_by: AnsweredBy
    usage: TokenUsage = TokenUsage()
    latency_ms: int
