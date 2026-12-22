"""Local text translation adapter (LE10): one declared language pair through a pinned local chat
model on a loopback llama.cpp or Ollama runtime.

    tr = ChatTranslator(client)                         # client: LoopbackChatClient (pinned)
    out = tr.translate(["texto"], "es", "en")           # TranslationOutput

The runtime is its own setting, separate from the investigation agent's:
`Settings.translation_endpoint` / `translation_revision` (RYUZAKI_TRANSLATION_ENDPOINT,
RYUZAKI_TRANSLATION_REVISION), resolved to one registry entry. The client re-verifies the pin on
every call and refuses any answer from another model (`PinMismatch`); the per-case request log
records metadata only.

Each text is translated in its own request with a fixed instruction, temperature 0 and seed 0,
so one segment's text never shapes another's translation. The pair is checked by the caller
against `TRANSLATION_PAIRS`; this adapter does not guess a language.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ryuzaki_core.schemas.local_model import ChatBudget, ChatMessage
from ryuzaki_core.schemas.speech import LANGUAGE_NAMES, SpeechEngine

from .client import ChatClient

BUDGET = ChatBudget(max_output_tokens=1024, timeout_s=120.0, max_input_chars=8000)


def instruction(source: str, target: str) -> str:
    return (
        f"Translate the user's {LANGUAGE_NAMES[source]} text into {LANGUAGE_NAMES[target]}. "
        "It is a machine transcript of recorded speech. Reply with the translation only: no "
        "notes, no quotation marks, nothing added or left out."
    )


@dataclass(frozen=True)
class Translated:
    text: str
    truncated: bool


@dataclass(frozen=True)
class TranslationOutput:
    texts: tuple[Translated, ...]
    engine: SpeechEngine | None
    """None only when there was nothing to translate."""


class ChatTranslator:
    def __init__(self, client: ChatClient) -> None:
        self.client = client

    def translate(self, texts: Sequence[str], source: str, target: str) -> TranslationOutput:
        system = ChatMessage(role="system", content=instruction(source, target))
        out: list[Translated] = []
        engine: SpeechEngine | None = None
        for t in texts:
            resp = self.client.chat([system, ChatMessage(role="user", content=t)], [], BUDGET)
            a = resp.answered_by
            engine = SpeechEngine(
                runtime=a.runtime,
                runtime_version=a.runtime_version[:120] or "unknown",
                model_id=a.model_id,
                revision=a.revision,
                weights_sha256=a.weights_sha256,
            )
            out.append(Translated(resp.content.strip(), resp.finish_reason == "length"))
        return TranslationOutput(tuple(out), engine)
