"""Deterministic fake speech and translation runtimes, for tests and e2e only (LE10).

    fake = FakeSpeech.install(root, glossary)   # registry + verified tiny "weights" under root
    settings = Settings(..., **fake.settings())  # asr_cli, asr_revision, translation_*
    ...
    fake.stop()

It writes a registry holding the bundled entries plus two fake ones (a speech model and a
translation model whose "weights" are a few bytes, hashed and stamped exactly as `install.py`
would), points the ASR CLI at `fake_whisper_cli.py`, and serves a `FakeRuntime` (llama.cpp
shape) that answers each translation request from the glossary (an unknown text gets an empty
reply). No model runs and nothing is downloaded.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ryuzaki_core.schemas.local_model import ModelFile, ModelRegistry, ModelRegistryEntry

from .fake_server import FakeReply, FakeRuntime
from .registry import BUNDLED_REGISTRY, STAMP, load_registry, model_dir, stamp_payload

FAKE_CLI = Path(__file__).resolve().parent / "fake_whisper_cli.py"
ASR_REV = "a5" * 20
TR_REV = "7e" * 20


def _entry(model_id: str, rev: str, name: str, data: bytes, served: str) -> ModelRegistryEntry:
    return ModelRegistryEntry(
        model_id=model_id,
        revision=rev,
        files=(
            ModelFile(path=name, sha256=hashlib.sha256(data).hexdigest(), size_bytes=len(data)),
        ),
        weights_file=name,
        licence="test-only",
        purpose="Deterministic fake for tests and e2e; runs no model.",
        context_tokens=448,
        served_name=served,
    )


def _install(models: Path, entry: ModelRegistryEntry, data: bytes) -> Path:
    d = model_dir(models, entry)
    d.mkdir(parents=True, exist_ok=True)
    (d / entry.weights_file).write_bytes(data)
    (d / STAMP).write_text(json.dumps(stamp_payload(entry)), encoding="utf-8")
    return d / entry.weights_file


@dataclass
class FakeSpeech:
    registry: Path
    models: Path
    runtime: FakeRuntime

    @classmethod
    def install(cls, root: Path, glossary: dict[str, str], port: int = 0) -> FakeSpeech:
        models = root / "models"
        asr_data, tr_data = b"fake whisper weights\n", b"fake translation weights\n"
        asr = _entry("fake-org/fake-whisper", ASR_REV, "ggml-fake.bin", asr_data, "fake-whisper")
        tr = _entry("fake-org/fake-translate", TR_REV, "fake.gguf", tr_data, "fake-translate")
        _install(models, asr, asr_data)
        weights = _install(models, tr, tr_data)
        bundled = load_registry(BUNDLED_REGISTRY).models
        reg = root / "registry.json"
        reg.write_text(ModelRegistry(models=(*bundled, asr, tr)).model_dump_json(), "utf-8")

        def respond(body: dict[str, Any]) -> FakeReply:
            user = [m for m in body.get("messages", []) if m.get("role") == "user"]
            return FakeReply(content=glossary.get(user[-1]["content"], "") if user else "")

        rt = FakeRuntime(
            kind="llama_cpp",
            served_name=tr.served_name,
            model_path=str(weights),
            respond=respond,
            port=port,
        ).start()
        return cls(reg, models, rt)

    def settings(self) -> dict[str, Any]:
        return {
            "model_registry_path": self.registry,
            "models_dir": self.models,
            "asr_cli": FAKE_CLI,
            "asr_revision": ASR_REV,
            "translation_endpoint": self.runtime.url,
            "translation_revision": TR_REV,
        }

    def stop(self) -> None:
        self.runtime.stop()
