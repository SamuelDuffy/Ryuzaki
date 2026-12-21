"""Local speech-to-text adapter (LE10): a pinned Whisper-class model run by the whisper.cpp CLI.

    runtime = asr_runtime(settings)                  # WhisperCliRuntime, or raises
    out = runtime.transcribe(wav_path, work_dir)     # AsrOutput

The pin is `Settings.asr_revision` (RYUZAKI_ASR_REVISION), resolved to exactly one entry of the
model registry (`registry.json`, the same file the chat models use). The CLI is
`Settings.asr_cli` (RYUZAKI_ASR_CLI): a whisper.cpp `whisper-cli` executable on this machine.

- Every call checks the pin first: the registry entry's files must be installed and
  stamp-verified in the models folder (`install.py`), and the CLI is given that exact weights
  file (`-m <models dir>/<org>--<name>/<revision>/<file>`), so nothing else can be loaded.
- The CLI runs with `-l auto` (the model reports the language it hears; the caller compares it
  with the examiner's declaration), no temperature fallback (`-nf`), JSON output into a private
  work folder, and no console output. Its stdout and stderr are discarded, never logged: they
  can hold transcript text. Its environment is PATH only.
- The CLI reports no version, so the runtime version recorded is the SHA-256 of the executable.
- Segment times come back in milliseconds; the caller maps them onto native samples.

No network is used and nothing is downloaded. Tests and e2e use the deterministic fake CLI
(`fake_whisper_cli.py`), which runs no model.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from ryuzaki_core.schemas.local_model import ModelRegistryEntry
from ryuzaki_core.schemas.speech import SpeechEngine

from .client import MalformedResponse, PinMismatch, RuntimeUnavailable
from .registry import install_state, load_registry, weights_path


@dataclass(frozen=True)
class AsrSegment:
    from_ms: int
    to_ms: int
    text: str


@dataclass(frozen=True)
class AsrOutput:
    language: str | None
    """What the model reported hearing (ISO 639-1), or None when it reported nothing usable."""
    segments: tuple[AsrSegment, ...]
    engine: SpeechEngine


class AsrRuntime(Protocol):
    def transcribe(self, wav: Path, work_dir: Path) -> AsrOutput: ...


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def parse_whisper_json(doc: Any) -> tuple[str | None, tuple[AsrSegment, ...]]:
    """The language and segments of a whisper.cpp `-oj` document; MalformedResponse otherwise.
    No value from the document is put in an error message."""
    try:
        lang = doc["result"]["language"]
        items = doc["transcription"]
        if not isinstance(items, list):
            raise TypeError
        segs = []
        for it in items:
            a, b, text = it["offsets"]["from"], it["offsets"]["to"], it["text"]
            if not (isinstance(a, int) and isinstance(b, int) and isinstance(text, str)):
                raise TypeError
            segs.append(AsrSegment(a, b, text))
    except (KeyError, TypeError) as exc:
        raise MalformedResponse("the speech model's output is not whisper.cpp JSON") from exc
    language = lang if isinstance(lang, str) and len(lang) == 2 and lang.isalpha() else None
    return (language.lower() if language else None), tuple(segs)


class WhisperCliRuntime:
    def __init__(
        self, cli: Path, entry: ModelRegistryEntry, models_dir: Path, timeout_s: float
    ) -> None:
        self.cli, self.entry, self.models_dir, self.timeout_s = cli, entry, models_dir, timeout_s

    def check(self) -> None:
        """RuntimeUnavailable or PinMismatch unless the CLI exists and the pin is installed."""
        if not (self.cli.is_file() and os.access(self.cli, os.X_OK)):
            raise RuntimeUnavailable("the speech-to-text CLI is not an executable file")
        state = install_state(self.models_dir, self.entry).state
        if state != "installed":
            raise PinMismatch(f"the pinned speech model is not installed and verified ({state})")

    def transcribe(self, wav: Path, work_dir: Path) -> AsrOutput:
        self.check()
        engine = SpeechEngine(
            runtime="whisper_cpp",
            runtime_version=f"sha256:{_sha256_file(self.cli)}",
            model_id=self.entry.model_id,
            revision=self.entry.revision,
            weights_sha256=self.entry.weights.sha256,
        )
        out_prefix = work_dir / "out"
        args = [
            str(self.cli),
            "-m",
            str(weights_path(self.models_dir, self.entry)),
            "-f",
            str(wav),
            "-l",
            "auto",
            "-nf",
            "-np",
            "-oj",
            "-of",
            str(out_prefix),
        ]
        try:
            done = subprocess.run(  # noqa: S603 - fixed argv, no shell
                args,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env={"PATH": os.environ.get("PATH", os.defpath)},
                cwd=work_dir,
                timeout=self.timeout_s,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeUnavailable("the speech-to-text CLI timed out") from exc
        except OSError as exc:
            raise RuntimeUnavailable("the speech-to-text CLI could not be started") from exc
        if done.returncode != 0:
            raise RuntimeUnavailable(f"the speech-to-text CLI failed (exit {done.returncode})")
        try:
            doc = json.loads(out_prefix.with_suffix(".json").read_bytes())
        except (OSError, ValueError) as exc:
            raise MalformedResponse("the speech-to-text CLI wrote no readable JSON") from exc
        language, segments = parse_whisper_json(doc)
        return AsrOutput(language, segments, engine)


def asr_entry(registry_path: Path, revision: str | None) -> ModelRegistryEntry:
    if not revision:
        raise RuntimeUnavailable("no speech-to-text model is configured")
    try:
        reg = load_registry(registry_path)
    except (OSError, ValueError) as exc:
        raise RuntimeUnavailable("the model registry is missing or invalid") from exc
    entry = reg.by_revision(revision)
    if entry is None:
        raise PinMismatch("the configured speech model revision is not in the model registry")
    return entry
