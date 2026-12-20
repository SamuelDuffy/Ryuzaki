"""Local model runtime (AI-RT): registry, pinned offline install, loopback runtime adapter and
the typed chat client. See docs/notes/AI-RT.md."""

from .client import (
    ChatClient,
    InputOverBudget,
    MalformedResponse,
    ModelRuntimeError,
    PinMismatch,
    RuntimeUnavailable,
)

__all__ = [
    "ChatClient",
    "InputOverBudget",
    "MalformedResponse",
    "ModelRuntimeError",
    "PinMismatch",
    "RuntimeUnavailable",
]
