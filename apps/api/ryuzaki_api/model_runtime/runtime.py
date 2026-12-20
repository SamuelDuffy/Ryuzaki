"""Loopback runtime adapter: detect, health-check and pin-verify a local OpenAI-compatible
server (llama.cpp `llama-server` or Ollama), then chat through it.

Boundary (docs/notes/AI-RT.md):

- The endpoint is a loopback http(s) URL with no credentials and no path; anything else is
  refused before a socket opens. Requests ignore proxy environment variables.
- Every `chat` call re-detects the runtime and re-verifies the pin, then sends the pinned
  `served_name` (and the model id and revision as `X-Ryuzaki-Model-*` headers). The reply's
  `model` must be that name. llama.cpp must report the installed, stamp-verified weights path
  for the pinned revision; Ollama must report a weights blob whose SHA-256 is the registry's.
  Otherwise `PinMismatch`, never an answer.
- `workstation` (one examiner) lets llama.cpp reuse its prompt cache; `agency_server`
  (shared by several examiners and cases) sends `cache_prompt: false`, so no case's prompt
  prefix is reused by another.
- The per-case request log (`<case dir>/model_runtime/requests.jsonl`, deleted with the case)
  records metadata only: model, revision, runtime and version, message and tool counts, input
  characters, token counts, latency, finish reason and outcome. Never prompt or response text.
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from ryuzaki_core.schemas.local_model import (
    AnsweredBy,
    ChatBudget,
    ChatMessage,
    ChatResponse,
    ModelRegistryEntry,
    RuntimeKind,
    TokenUsage,
    ToolCall,
    ToolSpec,
)

from .client import (
    InputOverBudget,
    MalformedResponse,
    ModelRuntimeError,
    PinMismatch,
    RuntimeUnavailable,
)
from .registry import install_state, weights_path

Deployment = Literal["workstation", "agency_server"]
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
PROBE_TIMEOUT_S = 3.0
_FROM_BLOB = re.compile(r"^FROM\s+\S*sha256[-:]([0-9a-f]{64})\s*$", re.MULTILINE)
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def check_endpoint(endpoint: str) -> str:
    """The endpoint without a trailing slash, if it is a bare loopback http(s) URL."""
    parts = urlsplit(endpoint)
    if (
        parts.scheme not in ("http", "https")
        or parts.hostname not in LOOPBACK_HOSTS
        or parts.username is not None
        or parts.password is not None
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
    ):
        raise ValueError("the model endpoint must be a bare loopback http(s) URL")
    return endpoint.rstrip("/")


def _request(
    base: str, path: str, body: dict[str, Any] | None, timeout: float, headers: dict[str, str]
) -> Any:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        base + path,
        data=data,
        method="GET" if body is None else "POST",
        headers={"Content-Type": "application/json", **headers},
    )
    with _OPENER.open(req, timeout=timeout) as resp:
        return json.loads(resp.read())


def _get(base: str, path: str, timeout: float = PROBE_TIMEOUT_S) -> Any:
    return _request(base, path, None, timeout, {})


@dataclass(frozen=True)
class RuntimeInfo:
    kind: RuntimeKind
    version: str
    healthy: bool


def detect(endpoint: str) -> RuntimeInfo:
    """Which runtime answers at the endpoint; RuntimeUnavailable when none does."""
    base = check_endpoint(endpoint)
    try:
        v = _get(base, "/api/version")
        if isinstance(v, dict) and isinstance(v.get("version"), str):
            return RuntimeInfo("ollama", v["version"], healthy=True)
    except urllib.error.HTTPError:
        pass
    except (OSError, ValueError) as exc:
        raise RuntimeUnavailable("the local runtime is not reachable") from exc
    try:
        props = _get(base, "/props")
        if not (isinstance(props, dict) and "build_info" in props):
            raise RuntimeUnavailable("unsupported runtime (neither llama.cpp nor Ollama)")
        health = _get(base, "/health")
        healthy = isinstance(health, dict) and health.get("status") == "ok"
        return RuntimeInfo("llama_cpp", str(props["build_info"]), healthy=healthy)
    except urllib.error.HTTPError as exc:
        if exc.code == 503:  # llama.cpp answers 503 while the model loads
            return RuntimeInfo("llama_cpp", "unknown", healthy=False)
        raise RuntimeUnavailable("unsupported runtime (neither llama.cpp nor Ollama)") from exc
    except (OSError, ValueError) as exc:
        raise RuntimeUnavailable("the local runtime is not reachable") from exc


def _ollama_name_matches(reported: str, served: str) -> bool:
    return reported == served or (":" not in served and reported == f"{served}:latest")


def verify_pin(
    endpoint: str, info: RuntimeInfo, entry: ModelRegistryEntry, models_dir: Path
) -> None:
    """PinMismatch unless the runtime serves exactly the pinned weights under `served_name`."""
    base = check_endpoint(endpoint)
    pin = f"{entry.model_id}@{entry.revision}"
    try:
        if info.kind == "llama_cpp":
            props = _get(base, "/props")
            loaded = Path(str(props.get("model_path", "")))
            if loaded.resolve() != weights_path(models_dir, entry).resolve():
                raise PinMismatch(f"llama.cpp has not loaded the installed weights of {pin}")
            if install_state(models_dir, entry).state != "installed":
                raise PinMismatch(f"the weights of {pin} are not hash-verified")
            listed = _get(base, "/v1/models")
            ids = {m.get("id") for m in listed.get("data", []) if isinstance(m, dict)}
            if entry.served_name not in ids:
                raise PinMismatch(f"llama.cpp does not serve {pin} as its registered name")
            return
        show = _request(base, "/api/show", {"model": entry.served_name}, PROBE_TIMEOUT_S, {})
        m = _FROM_BLOB.search(str(show.get("modelfile", ""))) if isinstance(show, dict) else None
        if m is None or m.group(1) != entry.weights.sha256:
            raise PinMismatch(f"Ollama's {entry.served_name} is not the weights of {pin}")
    except urllib.error.HTTPError as exc:
        raise PinMismatch(f"the runtime does not have {pin}") from exc
    except (OSError, ValueError, AttributeError) as exc:
        raise RuntimeUnavailable("the local runtime did not answer the pin check") from exc


# -- the chat client ------------------------------------------------------------------------------


def _wire_message(m: ChatMessage) -> dict[str, Any]:
    out: dict[str, Any] = {"role": m.role, "content": m.content}
    if m.tool_calls:
        out["tool_calls"] = [
            {
                "id": c.call_id,
                "type": "function",
                "function": {"name": c.name, "arguments": json.dumps(c.arguments)},
            }
            for c in m.tool_calls
        ]
    if m.tool_call_id is not None:
        out["tool_call_id"] = m.tool_call_id
    return out


def _wire_tool(t: ToolSpec) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {"name": t.name, "description": t.description, "parameters": t.parameters},
    }


def input_chars(messages: Sequence[ChatMessage], tools: Sequence[ToolSpec]) -> int:
    n = sum(
        len(m.content) + sum(len(json.dumps(c.arguments)) for c in m.tool_calls) for m in messages
    )
    return n + sum(len(json.dumps(_wire_tool(t))) for t in tools)


_FINISH: dict[str, Literal["stop", "length", "tool_calls", "other"]] = {
    "stop": "stop",
    "length": "length",
    "tool_calls": "tool_calls",
}


def _parse_calls(raw: Any) -> tuple[tuple[ToolCall, ...], int]:
    calls: list[ToolCall] = []
    bad = 0
    for i, c in enumerate(raw or []):
        try:
            fn = c["function"]
            args = fn.get("arguments", "{}")
            parsed = json.loads(args) if isinstance(args, str) else args
            if not isinstance(parsed, dict) or not isinstance(fn.get("name"), str):
                raise ValueError
            calls.append(
                ToolCall(call_id=str(c.get("id") or f"call{i}"), name=fn["name"], arguments=parsed)
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            bad += 1
    return tuple(calls), bad


class RequestLog:
    """Append-only metadata log of one case's model requests (JSON lines, no text)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def write(self, record: dict[str, Any]) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, sort_keys=True) + "\n")


class LoopbackChatClient:
    """`ChatClient` over a local llama.cpp or Ollama server, pinned to one registry entry."""

    def __init__(
        self,
        endpoint: str,
        entry: ModelRegistryEntry,
        models_dir: Path,
        deployment: Deployment = "workstation",
        log: RequestLog | None = None,
    ) -> None:
        self.endpoint = check_endpoint(endpoint)
        self.entry = entry
        self.models_dir = models_dir
        self.deployment = deployment
        self.log = log

    def chat(
        self, messages: Sequence[ChatMessage], tools: Sequence[ToolSpec], budget: ChatBudget
    ) -> ChatResponse:
        record: dict[str, Any] = {
            "time_utc": datetime.now(UTC).isoformat(),
            "model_id": self.entry.model_id,
            "revision": self.entry.revision,
            "n_messages": len(messages),
            "n_tools": len(tools),
            "input_chars": input_chars(messages, tools),
        }
        try:
            resp = self._chat(messages, tools, budget, record)
        except ModelRuntimeError as exc:
            record["outcome"] = exc.code
            self._log(record)
            raise
        record.update(
            outcome="ok",
            finish_reason=resp.finish_reason,
            n_tool_calls=len(resp.tool_calls),
            malformed_tool_calls=resp.malformed_tool_calls,
            prompt_tokens=resp.usage.prompt_tokens,
            completion_tokens=resp.usage.completion_tokens,
            latency_ms=resp.latency_ms,
        )
        self._log(record)
        return resp

    def _log(self, record: dict[str, Any]) -> None:
        if self.log is not None:
            self.log.write(record)

    def _chat(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec],
        budget: ChatBudget,
        record: dict[str, Any],
    ) -> ChatResponse:
        if record["input_chars"] > budget.max_input_chars:
            raise InputOverBudget(
                f"{record['input_chars']} input characters over the budget of "
                f"{budget.max_input_chars}"
            )
        info = detect(self.endpoint)
        record.update(runtime=info.kind, runtime_version=info.version)
        if not info.healthy:
            raise RuntimeUnavailable("the local runtime is not ready")
        verify_pin(self.endpoint, info, self.entry, self.models_dir)
        body: dict[str, Any] = {
            "model": self.entry.served_name,
            "messages": [_wire_message(m) for m in messages],
            "max_tokens": budget.max_output_tokens,
            "temperature": 0,
            "seed": 0,
            "stream": False,
        }
        if tools:
            body["tools"] = [_wire_tool(t) for t in tools]
        if info.kind == "llama_cpp":
            body["cache_prompt"] = self.deployment == "workstation"
        headers = {
            "X-Ryuzaki-Model-Id": self.entry.model_id,
            "X-Ryuzaki-Model-Revision": self.entry.revision,
        }
        t0 = time.monotonic()
        try:
            raw = _request(self.endpoint, "/v1/chat/completions", body, budget.timeout_s, headers)
        except urllib.error.HTTPError as exc:
            raise RuntimeUnavailable(f"the local runtime refused the request ({exc.code})") from exc
        except (OSError, ValueError) as exc:
            raise RuntimeUnavailable("the local runtime did not answer in time") from exc
        latency_ms = round((time.monotonic() - t0) * 1000)
        return self._response(raw, info, latency_ms)

    def _response(self, raw: Any, info: RuntimeInfo, latency_ms: int) -> ChatResponse:
        try:
            reported = raw["model"]
            choice = raw["choices"][0]
            msg = choice["message"]
            content = msg.get("content") or ""
            if not isinstance(reported, str) or not isinstance(content, str):
                raise TypeError
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise MalformedResponse("not an OpenAI-compatible chat completion") from exc
        served = self.entry.served_name
        same = (
            _ollama_name_matches(reported, served) if info.kind == "ollama" else reported == served
        )
        if not same:
            raise PinMismatch(f"the runtime answered as a model other than {served}")
        calls, bad = _parse_calls(msg.get("tool_calls"))
        usage = raw.get("usage") if isinstance(raw.get("usage"), dict) else {}
        return ChatResponse(
            content=content,
            tool_calls=calls,
            malformed_tool_calls=bad,
            finish_reason=_FINISH.get(str(choice.get("finish_reason")), "other"),
            answered_by=AnsweredBy(
                runtime=info.kind,
                runtime_version=info.version,
                reported_model=reported,
                model_id=self.entry.model_id,
                revision=self.entry.revision,
                weights_sha256=self.entry.weights.sha256,
            ),
            usage=TokenUsage(
                prompt_tokens=_int(usage.get("prompt_tokens")),
                completion_tokens=_int(usage.get("completion_tokens")),
            ),
            latency_ms=latency_ms,
        )


def _int(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None
