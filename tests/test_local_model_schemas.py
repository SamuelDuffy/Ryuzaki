"""Local model runtime contracts (AI-RT): registry entries and the chat exchange."""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from ryuzaki_core.schemas.local_model import (
    ChatMessage,
    ModelFile,
    ModelRegistry,
    ModelRegistryEntry,
    ToolCall,
)

REV = "a" * 40
SHA = "b" * 64


def _entry(**kw: object) -> ModelRegistryEntry:
    base: dict[str, object] = {
        "model_id": "org/model-GGUF",
        "revision": REV,
        "files": [{"path": "model-Q4.gguf", "sha256": SHA, "size_bytes": 10}],
        "weights_file": "model-Q4.gguf",
        "licence": "apache-2.0",
        "purpose": "investigation agent (synthetic tests)",
        "context_tokens": 4096,
        "served_name": "model-q4",
    }
    base.update(kw)
    return ModelRegistryEntry.model_validate(base)


def test_entry_defaults_to_unevaluated() -> None:
    e = _entry()
    assert e.evaluation_status == "unevaluated"
    assert e.evaluation_run_id is None
    assert e.weights.sha256 == SHA


@pytest.mark.parametrize("rev", ["main", "a" * 39, "A" * 40, "v1.0"])
def test_revision_must_be_a_full_commit_hash(rev: str) -> None:
    with pytest.raises(ValidationError):
        _entry(revision=rev)


def test_weights_file_must_be_listed() -> None:
    with pytest.raises(ValidationError):
        _entry(weights_file="other.gguf")


def test_release_gate_status_needs_run_id() -> None:
    with pytest.raises(ValidationError):
        _entry(evaluation_status="passed_release_gate")
    with pytest.raises(ValidationError):
        _entry(evaluation_run_id="run-1")
    assert _entry(evaluation_status="dev_only").evaluation_status == "dev_only"


def test_trust_remote_code_refused() -> None:
    with pytest.raises(ValidationError):
        _entry(trust_remote_code=True)


@pytest.mark.parametrize("path", ["../x.gguf", "a/../../x", "/abs.gguf"])
def test_file_paths_stay_inside_the_repo(path: str) -> None:
    with pytest.raises(ValidationError):
        ModelFile(path=path, sha256=SHA, size_bytes=1)


def test_registry_rejects_duplicates() -> None:
    e = _entry()
    with pytest.raises(ValidationError):
        ModelRegistry(models=(e, e))
    reg = ModelRegistry(models=(e,))
    assert reg.get("org/model-GGUF", REV) == e
    assert reg.by_revision(REV) == e
    assert reg.get("org/model-GGUF", "c" * 40) is None


def test_message_shapes() -> None:
    call = ToolCall(call_id="c1", name="search", arguments={"q": "x"})
    ChatMessage(role="assistant", tool_calls=(call,))
    ChatMessage(role="tool", content="{}", tool_call_id="c1")
    with pytest.raises(ValidationError):
        ChatMessage(role="user", tool_calls=(call,))
    with pytest.raises(ValidationError):
        ChatMessage(role="tool", content="{}")
    with pytest.raises(ValidationError):
        ChatMessage(role="user", content="x", tool_call_id="c1")
