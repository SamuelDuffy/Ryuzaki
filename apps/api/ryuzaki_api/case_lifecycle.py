"""Files of the case lifecycle (LE03) that the case store itself must read: the lifecycle log
(`<case>/lab/lifecycle.json`) and the inventory of a case folder. Kept apart from lifecycle.py
(the routes) so cases.py can check holds before any deletion without importing the routes.

An unreadable lifecycle log counts as a hold: when in doubt, nothing is deleted.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from ryuzaki_core.custody import is_append, seal
from ryuzaki_core.lifecycle import active_holds
from ryuzaki_core.schemas.lifecycle import LifecycleEvent, ManifestFile

from .audit import sha256_hex

LIFECYCLE_FILE = Path("lab") / "lifecycle.json"


class LifecycleUnreadable(Exception):
    """The lifecycle log exists but cannot be read or fails validation."""


def read_lifecycle(case_dir: Path) -> list[LifecycleEvent]:
    path = case_dir / LIFECYCLE_FILE
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return []
    except OSError as e:
        raise LifecycleUnreadable from e
    try:
        rows = json.loads(raw)["events"]
        return [LifecycleEvent.model_validate(r) for r in rows]
    except (ValueError, KeyError, TypeError) as e:
        raise LifecycleUnreadable from e


def has_lifecycle(case_dir: Path) -> bool:
    return (case_dir / LIFECYCLE_FILE).exists()


def n_active_holds(case_dir: Path) -> int:
    """Active holds on the case; an unreadable log counts as one."""
    try:
        return len(active_holds(read_lifecycle(case_dir)))
    except LifecycleUnreadable:
        return 1


def append_lifecycle(case_dir: Path, fields: dict[str, object]) -> LifecycleEvent:
    """Append one event (sealed into the chain). Never rewrites an earlier event."""
    before = read_lifecycle(case_dir)
    event = seal(LifecycleEvent, dict(fields), before)
    after = [*before, event]
    if not is_append(before, after):  # pragma: no cover - seal only appends
        raise RuntimeError("lifecycle log is append-only")
    path = case_dir / LIFECYCLE_FILE
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    data = json.dumps({"events": [e.model_dump(mode="json") for e in after]}, ensure_ascii=False)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data.encode())
    os.replace(tmp, path)
    return event


def inventory(case_dir: Path) -> list[ManifestFile]:
    """Every regular file under the case folder: relative path, size and SHA-256."""
    out: list[ManifestFile] = []
    for p in sorted(case_dir.rglob("*")):
        if p.is_file() and not p.is_symlink():
            data = p.read_bytes()
            out.append(
                ManifestFile(
                    path=p.relative_to(case_dir).as_posix(), size=len(data), sha256=sha256_hex(data)
                )
            )
    return out


def area(path: str) -> str:
    """Which part of a case a file belongs to, for the purge scope review."""
    top = path.split("/", 1)[0]
    return {
        "files": "originals",
        "derivatives": "derivatives",
        "preview": "derivatives",
        "index": "indexes",
        "intake": "intake_staging",
        "lab": "lab_records",
    }.get(top, "case_records")
