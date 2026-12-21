"""The typed chat client an investigation agent uses (`ai-model-agent` codes against this).

    client: ChatClient = ...                       # from `local_chat_client(settings, case_id)`
    resp = client.chat(messages, tools, budget)    # -> ChatResponse (schemas/local_model.py)

`chat` either returns a `ChatResponse` whose `answered_by` names the pinned model and revision,
or raises a `ModelRuntimeError`. It never falls back to another model, runtime or network
service. Subclasses say why:

- `RuntimeUnavailable`: no runtime is configured, it is not reachable or not healthy, or it
  timed out (the agent reports `agent_unavailable`);
- `PinMismatch`: the runtime has, or answered with, a model or weights other than the pin;
- `InputOverBudget`: the messages and tool schemas exceed `budget.max_input_chars` (nothing was
  sent);
- `MalformedResponse`: the runtime's reply is not an OpenAI-compatible chat completion.

Exception messages carry ids, names and counts only, never prompt or response text.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from ryuzaki_core.schemas.local_model import ChatBudget, ChatMessage, ChatResponse, ToolSpec


class ModelRuntimeError(Exception):
    code = "model_runtime_error"


class RuntimeUnavailable(ModelRuntimeError):
    code = "runtime_unavailable"


class PinMismatch(ModelRuntimeError):
    code = "pin_mismatch"


class InputOverBudget(ModelRuntimeError):
    code = "input_over_budget"


class MalformedResponse(ModelRuntimeError):
    code = "malformed_response"


class ChatClient(Protocol):
    def chat(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec],
        budget: ChatBudget,
    ) -> ChatResponse: ...
