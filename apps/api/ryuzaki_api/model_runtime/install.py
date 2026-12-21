"""Pinned, offline install of registered models (run by an administrator, never at runtime).

- `fetch`: download each file of a registry entry from Hugging Face **at the pinned revision**
  into a staging folder, verify size and SHA-256, then move it into the models folder and write
  the verification stamp. This is the only step that touches the network, and only when an
  administrator runs `scripts/models.py fetch`.
- `import_bundle`: install from an offline bundle (a folder laid out like the models folder,
  `<org>--<name>/<revision>/<file>`, e.g. carried in on approved media). Every file is copied to
  staging and its copy is hashed against the registry **before** it is moved into place; one
  mismatch rejects that model and nothing of it is installed. Folders the registry does not
  list are reported and ignored.
- `verify`: re-hash an installed model in full.

Nothing in the service downloads: the runtime adapter only checks what is installed.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from ryuzaki_core.schemas.local_model import ModelFile, ModelRegistry, ModelRegistryEntry

from .registry import STAMP, model_dir, stamp_payload

Downloader = Callable[[str, str, str, Path], Path]
"""(repo id, revision, file path in repo, destination folder) -> the downloaded file."""

_CHUNK = 8 * 1024 * 1024


class IntegrityError(ValueError):
    """A file's size or SHA-256 differs from the registry (message: model, file, never data)."""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(_CHUNK):
            h.update(chunk)
    return h.hexdigest()


def _check(path: Path, f: ModelFile, entry: ModelRegistryEntry) -> None:
    if not path.is_file() or path.stat().st_size != f.size_bytes:
        raise IntegrityError(f"{entry.model_id}@{entry.revision}: {f.path} has the wrong size")
    if sha256_file(path) != f.sha256:
        raise IntegrityError(f"{entry.model_id}@{entry.revision}: {f.path} SHA-256 mismatch")


@contextmanager
def _staging(models_dir: Path) -> Iterator[Path]:
    stage = models_dir / ".staging" / uuid.uuid4().hex
    stage.mkdir(parents=True)
    try:
        yield stage
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def _commit(stage: Path, models_dir: Path, entry: ModelRegistryEntry) -> Path:
    """Move verified staged files into place and write the stamp last."""
    dest = model_dir(models_dir, entry)
    dest.mkdir(parents=True, exist_ok=True)
    (dest / STAMP).unlink(missing_ok=True)
    for f in entry.files:
        target = dest / f.path
        target.parent.mkdir(parents=True, exist_ok=True)
        (stage / f.path).replace(target)
    (dest / STAMP).write_text(json.dumps(stamp_payload(entry), indent=2), encoding="utf-8")
    return dest


def hf_downloader(
    repo_id: str, revision: str, filename: str, dest: Path
) -> Path:  # pragma: no cover - network
    import importlib

    hub = importlib.import_module("huggingface_hub")
    path = hub.hf_hub_download(
        repo_id=repo_id, filename=filename, revision=revision, local_dir=str(dest)
    )
    return Path(str(path))


def fetch(entry: ModelRegistryEntry, models_dir: Path, download: Downloader) -> Path:
    with _staging(models_dir) as stage:
        for f in entry.files:
            got = download(entry.model_id, entry.revision, f.path, stage)
            staged = stage / f.path
            if got.resolve() != staged.resolve():
                staged.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(got), staged)
            _check(staged, f, entry)
        return _commit(stage, models_dir, entry)


@dataclass
class ImportResult:
    installed: list[ModelRegistryEntry] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)
    """Bundle folders (`<org>--<name>/<revision>`) the registry does not list."""


def import_bundle(bundle: Path, registry: ModelRegistry, models_dir: Path) -> ImportResult:
    """Install every registered model present in `bundle`; IntegrityError on the first bad
    file (models verified before it stay installed; the bad one installs nothing)."""
    known = {f"{m.model_id.replace('/', '--')}/{m.revision}": m for m in registry.models}
    result = ImportResult()
    for org_dir in sorted(p for p in bundle.iterdir() if p.is_dir()):
        for rev_dir in sorted(p for p in org_dir.iterdir() if p.is_dir()):
            key = f"{org_dir.name}/{rev_dir.name}"
            entry = known.get(key)
            if entry is None:
                result.ignored.append(key)
                continue
            with _staging(models_dir) as stage:
                for f in entry.files:
                    src = rev_dir / f.path
                    if not src.is_file():
                        raise IntegrityError(f"{entry.model_id}@{entry.revision}: {f.path} absent")
                    staged = stage / f.path
                    staged.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(src, staged)
                    _check(staged, f, entry)
                _commit(stage, models_dir, entry)
            result.installed.append(entry)
    return result


def verify(entry: ModelRegistryEntry, models_dir: Path) -> None:
    """Full re-hash of an installed model; IntegrityError when any file differs."""
    root = model_dir(models_dir, entry)
    for f in entry.files:
        _check(root / f.path, f, entry)
