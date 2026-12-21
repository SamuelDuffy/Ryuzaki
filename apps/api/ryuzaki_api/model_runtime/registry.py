"""The model registry and the local models folder.

The registry (`registry.json` next to this file, or `RYUZAKI_MODEL_REGISTRY`) lists every model
the service may run, pinned by Hugging Face revision and file SHA-256. The models folder
(`RYUZAKI_MODELS_DIR`, default data/models, gitignored) holds installed files at

    <models_dir>/<org>--<name>/<revision>/<file path>

so the path itself names the revision. A model is installed only after every file's SHA-256
was verified at install (`install.py`), which writes `ryuzaki-verified.json` beside the files;
availability checks that stamp and each file's size, not the multi-gigabyte hash again.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from ryuzaki_core.schemas.local_model import ModelRegistry, ModelRegistryEntry

REGISTRY_ENV = "RYUZAKI_MODEL_REGISTRY"
MODELS_DIR_ENV = "RYUZAKI_MODELS_DIR"
STAMP = "ryuzaki-verified.json"
BUNDLED_REGISTRY = Path(__file__).resolve().parent / "registry.json"
_REPO_ROOT = Path(__file__).resolve().parents[4]


def default_registry_path() -> Path:
    env = os.environ.get(REGISTRY_ENV)
    return Path(env) if env else BUNDLED_REGISTRY


def default_models_dir() -> Path:
    env = os.environ.get(MODELS_DIR_ENV)
    return Path(env) if env else _REPO_ROOT / "data" / "models"


def load_registry(path: Path) -> ModelRegistry:
    return ModelRegistry.model_validate_json(path.read_text(encoding="utf-8"))


def model_dir(models_dir: Path, entry: ModelRegistryEntry) -> Path:
    return models_dir / entry.model_id.replace("/", "--") / entry.revision


def weights_path(models_dir: Path, entry: ModelRegistryEntry) -> Path:
    return model_dir(models_dir, entry) / entry.weights_file


Installed = Literal["installed", "missing", "incomplete", "unverified"]


@dataclass(frozen=True)
class InstallState:
    state: Installed
    """`missing`: no folder; `incomplete`: a file is absent or has the wrong size;
    `unverified`: files present but no matching verification stamp (copied in by hand)."""
    n_files_present: int


def stamp_payload(entry: ModelRegistryEntry) -> dict[str, object]:
    return {
        "model_id": entry.model_id,
        "revision": entry.revision,
        "files": {f.path: f.sha256 for f in entry.files},
    }


def install_state(models_dir: Path, entry: ModelRegistryEntry) -> InstallState:
    root = model_dir(models_dir, entry)
    if not root.is_dir():
        return InstallState("missing", 0)
    present = 0
    complete = True
    for f in entry.files:
        p = root / f.path
        try:
            ok = p.is_file() and p.stat().st_size == f.size_bytes
        except OSError:
            ok = False
        present += ok
        complete &= ok
    if not complete:
        return InstallState("incomplete", present)
    try:
        stamp = json.loads((root / STAMP).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return InstallState("unverified", present)
    if stamp != stamp_payload(entry):
        return InstallState("unverified", present)
    return InstallState("installed", present)
