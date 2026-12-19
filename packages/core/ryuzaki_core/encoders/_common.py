"""Helpers shared by encoder adapters. No raw text ever leaves these functions."""

from __future__ import annotations

import importlib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ..schemas import Message, Window

# Default cache location for Hugging Face downloads (gitignored via data/).
DEFAULT_HF_CACHE = Path("data/hf_cache")


def window_texts(window: Window, messages: Mapping[str, Message]) -> list[str]:
    """Texts of a window's messages, in window order. Missing IDs raise KeyError (ID only)."""
    out: list[str] = []
    for mid in window.message_ids:
        msg = messages.get(mid)
        if msg is None:
            raise KeyError(f"window {window.window_id!r} references unknown message_id {mid!r}")
        out.append(msg.text)
    return out


def optional_import(name: str) -> Any:
    """Import an optional heavy dependency (torch, transformers, ...) lazily.

    Returned as Any so the default install (without the `models` extra) type-checks.
    """
    try:
        return importlib.import_module(name)
    except ImportError as exc:  # pragma: no cover - depends on the environment
        raise ImportError(
            f"{name} is required for real-model encoders; install with `uv sync --all-extras`"
        ) from exc


def resolve_snapshot(
    repo_id: str,
    revision: str,
    cache_dir: Path,
    allow_patterns: Sequence[str],
    local_files_only: bool,
) -> Path:
    """Download (or locate) a pinned snapshot. Never enables remote code."""
    hub = optional_import("huggingface_hub")
    path = hub.snapshot_download(
        repo_id=repo_id,
        revision=revision,
        cache_dir=str(cache_dir),
        allow_patterns=list(allow_patterns),
        local_files_only=local_files_only,
    )
    return Path(str(path))
