"""The typed chat interface between the investigation agent and a local model runtime.

STAND-IN. Lane `ai-local-runtime` owns the runtime client and its contract
(`ryuzaki_core.schemas.local_model`: `ChatMessage`, `ToolSpec`, `ToolCall`, `ChatBudget`,
`ChatResponse`, and `chat(messages, tools, budget) -> ChatResponse`). Until that lands on main,
this module defines the same names with the same fields the agent uses, so switching is an
import change. `LoopbackChatClient` is a minimal OpenAI-compatible client for a loopback
endpoint; the runtime lane's client also verifies which pinned weights answered.

Nothing here logs a message, a tool argument or model output.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections.abc import Sequence
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ToolSpec(_Frozen):
    name: str = Field(pattern=r"^[A-Za-z0-9_\-]{1,64}$")
    description: str
    parameters: dict[str, Any]


class ToolCall(_Frozen):
    call_id: str
    name: str
    arguments: dict[str, Any]


class ChatMessage(_Frozen):
    role: Literal["system", "user", "assistant", "tool"]
    content: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None


class ChatBudget(_Frozen):
    max_output_tokens: int = Field(default=512, gt=0, le=8192)
    timeout_s: float = Field(default=60.0, gt=0, le=600)
    max_input_chars: int = Field(default=32_000, gt=0)


class TokenUsage(_Frozen):
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class ChatResponse(_Frozen):
    content: str
    tool_calls: tuple[ToolCall, ...] = ()
    malformed_tool_calls: int = 0
    finish_reason: Literal["stop", "length", "tool_calls", "other"]
    usage: TokenUsage = TokenUsage()
    latency_ms: int


class ModelUnavailable(Exception):
    """The runtime could not be reached or answered with something unusable."""


class InputTooLarge(Exception):
    """The conversation exceeds `ChatBudget.max_input_chars`: refused before sending."""


class ChatClient(Protocol):
    def chat(
        self, messages: Sequence[ChatMessage], tools: Sequence[ToolSpec], budget: ChatBudget
    ) -> ChatResponse: ...


def input_chars(messages: Sequence[ChatMessage], tools: Sequence[ToolSpec]) -> int:
    return sum(
        len(m.content) + sum(len(json.dumps(c.arguments)) for c in m.tool_calls) for m in messages
    ) + sum(len(t.model_dump_json()) for t in tools)


def _wire(m: ChatMessage) -> dict[str, Any]:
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


def _parse(body: dict[str, Any], latency_ms: int) -> ChatResponse:
    try:
        choice = body["choices"][0]
        msg = choice["message"]
    except (KeyError, IndexError, TypeError):
        raise ModelUnavailable from None
    calls: list[ToolCall] = []
    malformed = 0
    for i, c in enumerate(msg.get("tool_calls") or ()):
        try:
            fn = c["function"]
            args = fn.get("arguments") or "{}"
            parsed = json.loads(args) if isinstance(args, str) else args
            if not isinstance(parsed, dict) or not isinstance(fn["name"], str):
                raise ValueError
            calls.append(
                ToolCall(call_id=str(c.get("id") or f"call_{i}"), name=fn["name"], arguments=parsed)
            )
        except (KeyError, TypeError, ValueError):
            malformed += 1
    finish = choice.get("finish_reason")
    usage = body.get("usage") or {}
    return ChatResponse(
        content=msg.get("content") or "",
        tool_calls=tuple(calls),
        malformed_tool_calls=malformed,
        finish_reason=finish if finish in ("stop", "length", "tool_calls") else "other",
        usage=TokenUsage(
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
        ),
        latency_ms=latency_ms,
    )


class LoopbackChatClient:
    """POST `{endpoint}/v1/chat/completions` (OpenAI-compatible: llama.cpp server, Ollama).

    The endpoint is checked to be loopback by the caller; proxies are bypassed so a request
    can never leave the machine through an environment proxy. Greedy decoding (temperature 0,
    fixed seed) so a run is as repeatable as the runtime allows."""

    def __init__(self, endpoint: str, model: str) -> None:
        self._url = endpoint.rstrip("/") + "/v1/chat/completions"
        self._model = model
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def chat(
        self, messages: Sequence[ChatMessage], tools: Sequence[ToolSpec], budget: ChatBudget
    ) -> ChatResponse:
        if input_chars(messages, tools) > budget.max_input_chars:
            raise InputTooLarge
        payload = {
            "model": self._model,
            "messages": [_wire(m) for m in messages],
            "tools": [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.parameters,
                    },
                }
                for t in tools
            ],
            "temperature": 0,
            "seed": 0,
            "max_tokens": budget.max_output_tokens,
            "stream": False,
        }
        req = urllib.request.Request(
            self._url,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        t0 = time.monotonic()
        try:
            with self._opener.open(req, timeout=budget.timeout_s) as r:
                body = json.loads(r.read())
        except (urllib.error.URLError, OSError, ValueError):
            raise ModelUnavailable from None
        if not isinstance(body, dict):
            raise ModelUnavailable
        return _parse(body, int((time.monotonic() - t0) * 1000))
