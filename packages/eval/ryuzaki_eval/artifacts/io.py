"""Artifact files: canonical JSON, checksums (outline 22A.1 layout)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

CHECKSUMS = "checksums.sha256"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"


def write_json(path: Path, obj: Any) -> None:
    path.write_text(canonical_json(obj), encoding="utf-8")


def write_checksums(run_dir: Path) -> Path:
    lines = [
        f"{sha256_file(p)}  {p.relative_to(run_dir).as_posix()}"
        for p in sorted(run_dir.rglob("*"))
        if p.is_file() and p.name != CHECKSUMS
    ]
    out = run_dir / CHECKSUMS
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def check_checksums(run_dir: Path) -> list[str]:
    """Return problems (empty list = all files match)."""
    path = run_dir / CHECKSUMS
    if not path.exists():
        return [f"missing {CHECKSUMS}"]
    problems: list[str] = []
    listed = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        digest, rel = line.split("  ", 1)
        listed.add(rel)
        f = run_dir / rel
        if not f.exists():
            problems.append(f"missing file {rel}")
        elif sha256_file(f) != digest:
            problems.append(f"checksum mismatch {rel}")
    for p in run_dir.rglob("*"):
        rel = p.relative_to(run_dir).as_posix()
        if p.is_file() and p.name != CHECKSUMS and rel not in listed:
            problems.append(f"unlisted file {rel}")
    return problems
