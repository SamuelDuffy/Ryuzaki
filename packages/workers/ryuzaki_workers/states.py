"""Job state machine (outline 12.5). Pure data: storage enforces it with conditional writes."""

from __future__ import annotations

from enum import StrEnum


class JobStatus(StrEnum):
    CREATED = "CREATED"
    UPLOADED = "UPLOADED"
    QUEUED = "QUEUED"
    VALIDATING = "VALIDATING"
    PREPROCESSING = "PREPROCESSING"
    ENCODING = "ENCODING"
    SCORING = "SCORING"
    REPORTING = "REPORTING"
    COMPLETED = "COMPLETED"
    INCONCLUSIVE = "INCONCLUSIVE"
    FAILED_PERMANENT = "FAILED_PERMANENT"
    FAILED_RETRY_EXHAUSTED = "FAILED_RETRY_EXHAUSTED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


TERMINAL: frozenset[JobStatus] = frozenset(
    {
        JobStatus.COMPLETED,
        JobStatus.INCONCLUSIVE,
        JobStatus.FAILED_PERMANENT,
        JobStatus.FAILED_RETRY_EXHAUSTED,
        JobStatus.CANCELLED,
        JobStatus.EXPIRED,
    }
)

# States a worker holds a lease in.
IN_PROGRESS: frozenset[JobStatus] = frozenset(
    {
        JobStatus.VALIDATING,
        JobStatus.PREPROCESSING,
        JobStatus.ENCODING,
        JobStatus.SCORING,
        JobStatus.REPORTING,
    }
)

# A lease may be taken from QUEUED, or from an in-progress state whose lease expired
# (crashed worker). Taking a lease always restarts the pipeline at VALIDATING.
LEASABLE: frozenset[JobStatus] = IN_PROGRESS | {JobStatus.QUEUED}

_ABORT = frozenset(
    {
        JobStatus.FAILED_PERMANENT,
        JobStatus.FAILED_RETRY_EXHAUSTED,
        JobStatus.CANCELLED,
        JobStatus.EXPIRED,
    }
)

_FORWARD: dict[JobStatus, frozenset[JobStatus]] = {
    JobStatus.CREATED: frozenset({JobStatus.UPLOADED}),
    JobStatus.UPLOADED: frozenset({JobStatus.QUEUED}),
    JobStatus.QUEUED: frozenset({JobStatus.VALIDATING}),
    JobStatus.VALIDATING: frozenset({JobStatus.PREPROCESSING}),
    # PREPROCESSING -> REPORTING: insufficient input skips scoring and reports INCONCLUSIVE.
    JobStatus.PREPROCESSING: frozenset({JobStatus.ENCODING, JobStatus.REPORTING}),
    JobStatus.ENCODING: frozenset({JobStatus.SCORING}),
    JobStatus.SCORING: frozenset({JobStatus.REPORTING}),
    JobStatus.REPORTING: frozenset({JobStatus.COMPLETED, JobStatus.INCONCLUSIVE}),
}


def _build_allowed() -> dict[JobStatus, frozenset[JobStatus]]:
    allowed: dict[JobStatus, frozenset[JobStatus]] = {}
    for status in JobStatus:
        if status in TERMINAL:
            allowed[status] = frozenset()
            continue
        targets = set(_FORWARD.get(status, frozenset())) | _ABORT
        if status in IN_PROGRESS:
            # Release on drain / transient retry, or lease takeover restart.
            targets |= {JobStatus.QUEUED, JobStatus.VALIDATING}
        allowed[status] = frozenset(targets)
    return allowed


ALLOWED: dict[JobStatus, frozenset[JobStatus]] = _build_allowed()


def can_transition(current: JobStatus, target: JobStatus) -> bool:
    return target in ALLOWED[current]
