"""Wiring the runtime to the service settings: the client factory an agent calls, and the
read-only model status that Settings > Models shows (`GET /v1/settings/models`).

    client = local_chat_client(settings, job.case_id)   # ChatClient, or raises
    resp = client.chat(messages, tools, ChatBudget(...))

The pin is `Settings.investigation_model_revision` (RYUZAKI_MODEL_REVISION), resolved to exactly
one registry entry; the endpoint is `Settings.investigation_model_endpoint`
(RYUZAKI_MODEL_ENDPOINT). No URL is ever returned by the status route.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from ryuzaki_core.schemas.local_model import (
    EvaluationStatus,
    ModelFile,
    ModelRegistry,
    ModelRegistryEntry,
)

from ..routes import Services, services
from ..settings import (
    ASR_CLI_ENV,
    ASR_REVISION_ENV,
    MODEL_ENDPOINT_ENV,
    MODEL_REVISION_ENV,
    Settings,
)
from .client import ModelRuntimeError, PinMismatch, RuntimeUnavailable
from .registry import (
    BUNDLED_REGISTRY,
    MODELS_DIR_ENV,
    REGISTRY_ENV,
    Installed,
    install_state,
    load_registry,
    model_dir,
)
from .runtime import (
    LoopbackChatClient,
    RequestLog,
    RuntimeInfo,
    check_endpoint,
    detect,
    verify_pin,
)

_CASE_ID = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")


def registry(settings: Settings) -> ModelRegistry:
    try:
        return load_registry(settings.model_registry_path)
    except (OSError, ValueError) as exc:
        raise RuntimeUnavailable("the model registry is missing or invalid") from exc


def pinned_entry(settings: Settings) -> ModelRegistryEntry:
    """The registry entry the configured revision pins; RuntimeUnavailable when no model is
    configured, PinMismatch when the revision is not (uniquely) registered."""
    rev = settings.investigation_model_revision
    if not settings.investigation_model_endpoint or not rev:
        raise RuntimeUnavailable("no local model is configured")
    entry = registry(settings).by_revision(rev)
    if entry is None:
        raise PinMismatch("the configured revision is not in the model registry")
    return entry


def local_chat_client(settings: Settings, case_id: str) -> LoopbackChatClient:
    """The pinned chat client for one case; its request log lives in that case's folder."""
    if not _CASE_ID.fullmatch(case_id):
        raise ValueError("invalid case id")
    entry = pinned_entry(settings)
    assert settings.investigation_model_endpoint
    try:
        return LoopbackChatClient(
            settings.investigation_model_endpoint,
            entry,
            settings.models_dir,
            settings.model_deployment,
            RequestLog(settings.cases_dir / case_id / "model_runtime" / "requests.jsonl"),
        )
    except ValueError as exc:
        raise RuntimeUnavailable("the model endpoint is not a loopback URL") from exc


# -- status (Settings > Models) ---------------------------------------------------------------


class _Out(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


Availability = Literal[
    "available", "not_selected", "no_runtime", "runtime_unavailable", "pin_mismatch"
]


class ModelStatusOut(_Out):
    model_id: str
    revision: str
    served_name: str
    licence: str
    purpose: str
    context_tokens: int
    files: list[ModelFile]
    weights_file: str
    evaluation_status: EvaluationStatus
    evaluation_run_id: str | None
    install_state: Installed
    """In the models folder: `installed` = every file present and hash-verified at install."""
    selected: bool
    """This revision is the configured pin (RYUZAKI_MODEL_REVISION)."""
    availability: Availability
    availability_detail: str
    turn_on: list[str]
    """What an administrator does to make it available, in order (no URLs, no secrets)."""


class RuntimeStatusOut(_Out):
    configured: bool
    """An endpoint is set (never returned)."""
    endpoint_loopback: bool | None
    """None when unset."""
    kind: Literal["llama_cpp", "ollama"] | None
    version: str | None
    healthy: bool | None
    deployment: Literal["workstation", "agency_server"]
    prompt_cache_shared: bool
    """llama.cpp may reuse a prompt prefix between requests (workstation only)."""


class ModelsStatusOut(_Out):
    schema_version: Literal["model-status-v1"] = "model-status-v1"
    registry_valid: bool
    registry_source: Literal["environment", "default", "service"]
    registry_controlled_by: str
    models_dir: str
    models_dir_controlled_by: str
    runtime: RuntimeStatusOut
    models: list[ModelStatusOut]
    request_log: str
    """Where per-case request metadata is kept (no prompt or response text)."""


def _turn_on(entry: ModelRegistryEntry) -> list[str]:
    rel = f"<models dir>/{model_dir_name(entry)}/{entry.weights_file}"
    if not entry.weights_file.endswith(".gguf"):
        # LE10: a whisper.cpp GGML speech model is run by its CLI, not served.
        return [
            "Install the pinned files with hash checks: uv run python scripts/models.py fetch "
            f"{entry.model_id} --revision {entry.revision}.",
            "Install the whisper.cpp CLI (whisper-cli) on this machine; the service runs it "
            f"with exactly {rel}.",
            f"Select it: {ASR_CLI_ENV}=<path to whisper-cli> and {ASR_REVISION_ENV}="
            f"{entry.revision}, then restart the service.",
        ]
    return [
        "Install the pinned files with hash checks: uv run python scripts/models.py fetch "
        f"{entry.model_id} --revision {entry.revision} (or scripts/models.py import <bundle> "
        "from an offline bundle).",
        f"Serve it on loopback: llama-server -m {rel} --alias {entry.served_name} --host "
        f"127.0.0.1 -c {entry.context_tokens} (or ollama create {entry.served_name} with FROM "
        f"{rel}).",
        f"Select it: {MODEL_ENDPOINT_ENV}=http://127.0.0.1:<port> and "
        f"{MODEL_REVISION_ENV}={entry.revision}, then restart the service.",
    ]


def model_dir_name(entry: ModelRegistryEntry) -> str:
    return f"{entry.model_id.replace('/', '--')}/{entry.revision}"


def _probe(settings: Settings) -> tuple[RuntimeInfo | None, str | None]:
    ep = settings.investigation_model_endpoint
    if not ep:
        return None, None
    try:
        return detect(ep), None
    except (ModelRuntimeError, ValueError) as exc:
        return None, str(exc) if isinstance(exc, ModelRuntimeError) else "not loopback"


def _availability(
    settings: Settings, entry: ModelRegistryEntry, info: RuntimeInfo | None, err: str | None
) -> tuple[Availability, str]:
    if entry.revision != settings.investigation_model_revision:
        return "not_selected", "Registered, but not the configured model."
    if not settings.investigation_model_endpoint:
        return "no_runtime", f"Selected, but no runtime endpoint is set ({MODEL_ENDPOINT_ENV})."
    if info is None:
        return "runtime_unavailable", f"The runtime did not answer: {err}."
    if not info.healthy:
        return "runtime_unavailable", "The runtime answered but is not ready."
    try:
        verify_pin(settings.investigation_model_endpoint, info, entry, settings.models_dir)
    except ModelRuntimeError as exc:
        code: Availability = (
            "pin_mismatch" if isinstance(exc, PinMismatch) else ("runtime_unavailable")
        )
        return code, f"{exc}."
    return "available", "The runtime serves exactly the pinned weights."


def _registry_source(path: Path) -> Literal["environment", "default", "service"]:
    env = os.environ.get(REGISTRY_ENV)
    if env and Path(env) == path:
        return "environment"
    return "default" if path == BUNDLED_REGISTRY else "service"


def models_status(settings: Settings) -> ModelsStatusOut:
    try:
        reg = load_registry(settings.model_registry_path)
        valid = True
    except (OSError, ValueError):
        reg, valid = ModelRegistry(), False
    info, err = _probe(settings)
    ep = settings.investigation_model_endpoint
    loopback: bool | None = None
    if ep:
        try:
            check_endpoint(ep)
            loopback = True
        except ValueError:
            loopback = False
    models = []
    for e in reg.models:
        avail, detail = _availability(settings, e, info, err)
        models.append(
            ModelStatusOut(
                model_id=e.model_id,
                revision=e.revision,
                served_name=e.served_name,
                licence=e.licence,
                purpose=e.purpose,
                context_tokens=e.context_tokens,
                files=list(e.files),
                weights_file=e.weights_file,
                evaluation_status=e.evaluation_status,
                evaluation_run_id=e.evaluation_run_id,
                install_state=install_state(settings.models_dir, e).state,
                selected=e.revision == settings.investigation_model_revision,
                availability=avail,
                availability_detail=detail,
                turn_on=_turn_on(e),
            )
        )
    return ModelsStatusOut(
        registry_valid=valid,
        registry_source=_registry_source(settings.model_registry_path),
        registry_controlled_by=REGISTRY_ENV,
        models_dir=str(settings.models_dir),
        models_dir_controlled_by=MODELS_DIR_ENV,
        runtime=RuntimeStatusOut(
            configured=bool(ep),
            endpoint_loopback=loopback,
            kind=info.kind if info else None,
            version=info.version if info else None,
            healthy=info.healthy if info else None,
            deployment=settings.model_deployment,
            prompt_cache_shared=settings.model_deployment == "workstation",
        ),
        models=models,
        request_log="<case folder>/model_runtime/requests.jsonl, deleted with the case.",
    )


models_router = APIRouter(prefix="/v1/settings", tags=["settings"])


@models_router.get("/models", response_model=ModelsStatusOut)
def get_models_status(svc: Annotated[Services, Depends(services)]) -> ModelsStatusOut:
    return models_status(svc.settings)


__all__ = ["local_chat_client", "model_dir", "models_router", "models_status", "pinned_entry"]
