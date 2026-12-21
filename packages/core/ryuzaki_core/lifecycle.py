"""Rules of the case lifecycle log (schemas/lifecycle.py, roadmap LE03): legal holds, expiry,
purge scope and manifest parity. Pure functions; the API stores, moves files and audits."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence

from .schemas.lifecycle import LegalHold, LifecycleEvent, ManifestFile


def holds(events: Sequence[LifecycleEvent]) -> list[LegalHold]:
    """Every hold ever placed on the case, in order, with its release if any."""
    out: dict[str, LegalHold] = {}
    for e in events:
        if e.kind == "hold_placed" and e.hold_id and e.basis and e.reference and e.actor_role:
            out[e.hold_id] = LegalHold(
                hold_id=e.hold_id,
                basis=e.basis,
                reference=e.reference,
                placed_at=e.at,
                placed_by_role=e.actor_role,
            )
        elif e.kind == "hold_released" and e.hold_id in out:
            out[e.hold_id] = out[e.hold_id].model_copy(
                update={
                    "released_at": e.at,
                    "released_by_role": e.actor_role,
                    "release_reason": e.release_reason,
                }
            )
    return list(out.values())


def active_holds(events: Sequence[LifecycleEvent]) -> list[LegalHold]:
    return [h for h in holds(events) if h.active]


def next_hold_id(events: Sequence[LifecycleEvent]) -> str:
    return f"H{len([e for e in events if e.kind == 'hold_placed']) + 1}"


def scope_digest(files: Sequence[ManifestFile]) -> str:
    """The purge scope's identity: every file's path, size and SHA-256, sorted. A purge must name
    the digest of the scope it was shown, so a case that changed since is not purged blind."""
    rows = sorted((f.path, f.size, f.sha256) for f in files)
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


def parity(manifest: Sequence[ManifestFile], found: Sequence[ManifestFile]) -> tuple[int, int, int]:
    """(missing, changed, unexpected) files of a purged case against its manifest."""
    want = {f.path: f for f in manifest}
    have = {f.path: f for f in found}
    missing = sum(1 for p in want if p not in have)
    changed = sum(
        1
        for p, f in want.items()
        if p in have and (have[p].sha256, have[p].size) != (f.sha256, f.size)
    )
    unexpected = sum(1 for p in have if p not in want)
    return missing, changed, unexpected
