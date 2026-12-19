"""Shared corpus tooling for ER01 (precedents) and ER05 (method failures).

Interface, kept minimal:
  load_corpus(dir, kind) -> LoadedCorpus   (manifest + raw record dicts + rejected records)
  check_rights(manifest, source_id)        -> reason when a source may not be served, else None

A record is served only when its source is in the manifest with verified rights. The records file
must match the manifest's sha256 or the whole corpus is refused. Raw record dicts are returned so
each feature validates them against its own record model.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from .schemas.reference_corpus import CorpusManifest

MANIFEST_NAME = "manifest.json"


class CorpusError(Exception):
    """The corpus cannot be used at all (missing, wrong kind, hash mismatch). No record content."""


@dataclass(frozen=True)
class LoadedCorpus:
    manifest: CorpusManifest
    records: list[dict[str, Any]]  # records whose source passed the rights check
    rejected: dict[str, str] = field(default_factory=dict)  # record_id -> reason


def check_rights(manifest: CorpusManifest, source_id: str) -> str | None:
    src = next((s for s in manifest.sources if s.source_id == source_id), None)
    if src is None:
        return "source not in manifest"
    if src.rights.status != "verified":
        return "source rights not verified"
    return None


def load_corpus(directory: Path, kind: str) -> LoadedCorpus:
    mpath = directory / MANIFEST_NAME
    if not mpath.is_file():
        raise CorpusError("corpus manifest not found")
    try:
        manifest = CorpusManifest.model_validate_json(mpath.read_text(encoding="utf-8"))
    except ValidationError as exc:
        raise CorpusError("corpus manifest is invalid") from exc
    if manifest.corpus_kind != kind:
        raise CorpusError(f"corpus is {manifest.corpus_kind}, expected {kind}")
    rpath = directory / manifest.records_file
    # The records file must sit inside the corpus directory.
    if rpath.resolve().parent != directory.resolve() or not rpath.is_file():
        raise CorpusError("records file not found in corpus directory")
    raw = rpath.read_bytes()
    if hashlib.sha256(raw).hexdigest() != manifest.records_sha256:
        raise CorpusError("records file does not match the manifest hash")
    try:
        items = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CorpusError("records file is not valid JSON") from exc
    if not isinstance(items, list):
        raise CorpusError("records file must be a JSON list")
    ok: list[dict[str, Any]] = []
    rejected: dict[str, str] = {}
    for item in items:
        if not isinstance(item, dict):
            rejected["?"] = "record is not an object"
            continue
        reason = check_rights(manifest, str(item.get("source_id")))
        if reason:
            rejected[str(item.get("record_id", "?"))] = reason
        else:
            ok.append(item)
    return LoadedCorpus(manifest=manifest, records=ok, rejected=rejected)
