"""Tamper-evident audit trail (forensic chain of custody for comparisons).

Every comparison created, report exported and comparison deleted appends one JSON line. Each
entry carries the SHA-256 of the previous entry, so editing, removing or reordering any line
breaks the chain; `verify` (and scripts/verify_audit_log.py) detects it.

What is recorded: event, time, job id, SHA-256 of each uploaded evidence file and its size,
speaker names as SHA-256 only (subjects of the case are not written in clear), model profile
and version, declared genre, decision, log10 LR, SHA-256 of the report, case reference and
examiner (entered by the examiner). Never message text (CLAUDE.md rule 4).

Entries outlive the jobs, which auto-delete: the log proves what was analysed and concluded
without keeping the evidence itself. Destination: RYUZAKI_AUDIT_LOG (a JSONL file);
without it the trail is kept in memory for the life of the process.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from pathlib import Path
from typing import Any

from .settings import Clock

AUDIT_ENV = "RYUZAKI_AUDIT_LOG"
AUDIT_VERSION = "audit-v1"
GENESIS = "0" * 64


def sha256_hex(data: bytes | str) -> str:
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _entry_hash(entry: dict[str, Any]) -> str:
    return sha256_hex(canonical({k: v for k, v in entry.items() if k != "entry_sha256"}))


class AuditLog:
    def __init__(self, clock: Clock, path: Path | None = None) -> None:
        self._clock = clock
        self._path = path
        self._lock = threading.Lock()
        self._memory: list[dict[str, Any]] = []
        self._seq, self._prev = 0, GENESIS
        if path is not None and path.exists():
            problems, last = verify(path)
            if problems:
                # Refuse to extend a broken chain: that would hide the break.
                raise RuntimeError(f"audit log {path} fails verification: {problems[0]}")
            if last is not None:
                self._seq, self._prev = last["seq"] + 1, last["entry_sha256"]

    @classmethod
    def from_env(cls, clock: Clock) -> AuditLog:
        p = os.environ.get(AUDIT_ENV)
        return cls(clock, Path(p) if p else None)

    @property
    def persistent(self) -> bool:
        return self._path is not None

    @property
    def path(self) -> Path | None:
        return self._path

    def head(self) -> tuple[int | None, str | None]:
        """(seq, entry_sha256) of the last entry this service wrote or read at start, or
        (None, None) for an empty trail: what the file must still end with (FF13)."""
        with self._lock:
            return (self._seq - 1, self._prev) if self._seq else (None, None)

    def raw(self) -> bytes:
        """The trail as stored (JSON lines); an in-memory trail as the same lines."""
        if self._path is None:
            with self._lock:
                return "".join(canonical(e) + "\n" for e in self._memory).encode()
        try:
            return self._path.read_bytes()
        except FileNotFoundError:
            return b""

    def append(self, event: str, **fields: Any) -> dict[str, Any]:
        with self._lock:
            entry: dict[str, Any] = {
                "version": AUDIT_VERSION,
                "seq": self._seq,
                "time": self._clock().isoformat(),
                "event": event,
                **fields,
                "prev_sha256": self._prev,
            }
            entry["entry_sha256"] = _entry_hash(entry)
            if self._path is not None:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                with self._path.open("a", encoding="utf-8") as f:
                    f.write(canonical(entry) + "\n")
                    f.flush()
                    os.fsync(f.fileno())
            else:
                self._memory.append(entry)
            self._seq, self._prev = self._seq + 1, entry["entry_sha256"]
            return entry

    def entries(self) -> list[dict[str, Any]]:
        if self._path is None:
            return list(self._memory)
        return [json.loads(x) for x in self._path.read_text(encoding="utf-8").splitlines() if x]


def verify_entries(entries: list[dict[str, Any]]) -> list[str]:
    problems: list[str] = []
    prev = GENESIS
    for i, e in enumerate(entries):
        if e.get("seq") != i:
            problems.append(f"line {i + 1}: sequence {e.get('seq')} (expected {i})")
        if e.get("prev_sha256") != prev:
            problems.append(f"line {i + 1}: does not follow the previous entry (chain broken)")
        if e.get("entry_sha256") != _entry_hash(e):
            problems.append(f"line {i + 1}: content does not match its hash (edited)")
        prev = e.get("entry_sha256", "")
    return problems


def verify(path: Path) -> tuple[list[str], dict[str, Any] | None]:
    """(problems, last entry). An empty problem list means the chain is intact."""
    lines = [x for x in path.read_text(encoding="utf-8").splitlines() if x]
    try:
        entries = [json.loads(x) for x in lines]
    except json.JSONDecodeError as e:
        return [f"unreadable line: {e.msg}"], None
    return verify_entries(entries), entries[-1] if entries else None
