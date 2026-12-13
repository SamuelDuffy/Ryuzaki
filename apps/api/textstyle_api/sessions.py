"""In-memory session and job store with TTL. Single process only.

Sessions are opaque server-issued tokens (cookie). A session's TTL slides on use.
A job lives until its own `expires_at` or until its owning session expires,
whichever comes first. Lookups by a session that does not own a job return None,
exactly as for a missing job, so routes answer 404 either way.
"""

from __future__ import annotations

import secrets
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta

from textstyle_core.schemas import ComparisonReport

from .settings import Clock
from .transport import Evidence, JobStatus, ReplayManifest, Stage


@dataclass
class Job:
    job_id: str
    owner: str
    status: JobStatus
    stages_completed: list[Stage]
    model_profile: str
    model_version: str
    created_at: datetime
    expires_at: datetime
    warnings: list[str]
    report: ComparisonReport
    evidence: Evidence | None = None
    case_reference: str | None = None
    examiner: str | None = None
    report_sha256: str | None = None
    audit_entry_sha256: str | None = None
    manifest: ReplayManifest | None = None
    """T05: the replay manifest, built when the comparison was recorded."""


class SessionStore:
    def __init__(self, clock: Clock, session_ttl: timedelta, job_ttl: timedelta) -> None:
        self._clock = clock
        self._session_ttl = session_ttl
        self._job_ttl = job_ttl
        self._sessions: dict[str, datetime] = {}  # session id -> expiry
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def now(self) -> datetime:
        return self._clock()

    def job_expiry(self) -> datetime:
        return self._clock() + self._job_ttl

    def _purge(self, now: datetime) -> None:
        for sid in [s for s, exp in self._sessions.items() if exp <= now]:
            del self._sessions[sid]
        for jid in [
            j
            for j, job in self._jobs.items()
            if job.expires_at <= now or job.owner not in self._sessions
        ]:
            del self._jobs[jid]

    def resolve_session(self, session_id: str | None) -> str:
        """Return the live session id, refreshing its TTL, or a new one."""
        with self._lock:
            now = self._clock()
            self._purge(now)
            if session_id is None or session_id not in self._sessions:
                session_id = secrets.token_urlsafe(32)
            self._sessions[session_id] = now + self._session_ttl
            return session_id

    def add_job(self, job: Job) -> None:
        with self._lock:
            self._jobs[job.job_id] = job

    def get_job(self, job_id: str, owner: str) -> Job | None:
        with self._lock:
            self._purge(self._clock())
            job = self._jobs.get(job_id)
            return job if job is not None and job.owner == owner else None

    def delete_job(self, job_id: str, owner: str) -> bool:
        with self._lock:
            self._purge(self._clock())
            job = self._jobs.get(job_id)
            if job is None or job.owner != owner:
                return False
            del self._jobs[job_id]
            return True
