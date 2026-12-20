"""A scripted local runtime for the investigator tests: the runtime lane's deterministic
`FakeRuntime` (llama.cpp detection and pin check), whose chat replies are steps computed from
the request, so a script can cite what earlier tool results returned. No real model runs.

`synthetic_model(tmp)` installs a few synthetic weight bytes as a registered, hash-verified
model and returns the settings that pin it, for a `ScriptedRuntime` serving those weights.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ryuzaki_api.model_runtime.fake_server import FakeRuntime
from ryuzaki_api.model_runtime.install import fetch
from ryuzaki_api.model_runtime.registry import weights_path
from ryuzaki_core.schemas.local_model import ModelRegistry, ModelRegistryEntry

Payload = dict[str, Any]
Step = Callable[[Payload], Payload]

REVISION = "0123456789abcdef0123456789abcdef01234567"
WEIGHTS = b"GGUF synthetic investigator weights for tests"
SERVED = "synthetic-investigator-q4"


def calls(*items: tuple[str, dict[str, Any]]) -> Step:
    """A step proposing these tool calls."""
    return lambda _p: tool_calls(*items)


def tool_calls(*items: tuple[str, dict[str, Any]]) -> Payload:
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {
                "id": f"c{i}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }
            for i, (name, args) in enumerate(items)
        ],
    }


def say(text: str) -> Step:
    return lambda _p: {"role": "assistant", "content": text}


def tool_results(payload: Payload) -> list[dict[str, Any]]:
    """The tool results in a request, parsed, in order."""
    return [json.loads(m["content"]) for m in payload["messages"] if m["role"] == "tool"]


def synthetic_entry() -> ModelRegistryEntry:
    return ModelRegistryEntry(
        model_id="synthetic-org/Investigator-GGUF",
        revision=REVISION,
        files=(
            {
                "path": "model.gguf",
                "sha256": hashlib.sha256(WEIGHTS).hexdigest(),
                "size_bytes": len(WEIGHTS),
            },
        ),
        weights_file="model.gguf",
        licence="synthetic",
        purpose="tests",
        context_tokens=4096,
        served_name=SERVED,
    )


def synthetic_model(tmp: Path) -> tuple[Path, Path, Path]:
    """Install the synthetic model; returns (registry path, models dir, weights path)."""
    entry = synthetic_entry()
    models = tmp / "models"

    def download(_repo: str, _rev: str, filename: str, dest: Path) -> Path:
        p = dest / filename
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(WEIGHTS)
        return p

    fetch(entry, models, download)
    registry = tmp / "registry.json"
    registry.write_text(ModelRegistry(models=(entry,)).model_dump_json(), encoding="utf-8")
    return registry, models, weights_path(models, entry)


@dataclass
class ScriptedRuntime(FakeRuntime):
    steps: list[Step] = field(default_factory=list)
    payloads: list[Payload] = field(default_factory=list)
    """Every chat request body received, in order (kept in memory for assertions)."""

    def post(self, path: str, body: dict[str, Any], headers: dict[str, str]) -> tuple[int, Any]:
        if path != "/v1/chat/completions":
            return super().post(path, body, headers)
        self.payloads.append(body)
        msg = self.steps.pop(0)(body) if self.steps else {"role": "assistant", "content": ""}
        return 200, {
            "id": f"fake-{len(self.payloads)}",
            "object": "chat.completion",
            "model": body.get("model"),
            "choices": [
                {
                    "index": 0,
                    "message": msg,
                    "finish_reason": "tool_calls" if msg.get("tool_calls") else "stop",
                }
            ],
            "usage": {"prompt_tokens": 100, "completion_tokens": 10},
        }
