"""Error classes and classification (outline 14.2).

Exception messages can carry input text (e.g. pydantic errors echo the bad value), so
callers log only the sanitized `code` returned by `classify`, never `str(exc)`.
"""

from __future__ import annotations

import json
from enum import StrEnum

from botocore.exceptions import (
    ClientError,
    ConnectionClosedError,
    ConnectTimeoutError,
    EndpointConnectionError,
    ReadTimeoutError,
)
from pydantic import ValidationError


class FailureClass(StrEnum):
    TRANSIENT = "TRANSIENT"
    PERMANENT = "PERMANENT"
    UNKNOWN = "UNKNOWN"


class WorkerError(Exception):
    """Base for errors raised on purpose. `code` must be safe to log and persist."""

    failure_class: FailureClass = FailureClass.UNKNOWN

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class TransientError(WorkerError):
    """Retry with bounded backoff (throttling, timeouts, model 429/503)."""

    failure_class = FailureClass.TRANSIENT


class PermanentError(WorkerError):
    """Mark the job terminal without queue cycling (bad input, missing object)."""

    failure_class = FailureClass.PERMANENT


class LeaseHeldError(TransientError):
    """Another worker holds an unexpired lease on the job."""


class StaleLeaseError(Exception):
    """Our fencing token is no longer current: a newer attempt owns the job."""


class JobTerminalError(Exception):
    """The job already reached a terminal state."""


class JobNotFoundError(Exception):
    """No job item exists for the id (deleted or never created)."""


class IdempotencyConflictError(Exception):
    """Same idempotency key reused with different request content (HTTP 409)."""


class DrainInterruptError(Exception):
    """Shutdown drain window elapsed; release the lease and let another worker retry."""


TRANSIENT_AWS_CODES = frozenset(
    {
        "Throttling",
        "ThrottlingException",
        "ThrottledException",
        "RequestLimitExceeded",
        "ProvisionedThroughputExceededException",
        "TransactionConflictException",
        "SlowDown",
        "RequestTimeout",
        "RequestTimeoutException",
        "ServiceUnavailable",
        "InternalError",
        "InternalServerError",
        "InternalFailure",
    }
)
PERMANENT_AWS_CODES = {
    "NoSuchKey": "input_missing",
    "NotFound": "input_missing",
    "404": "input_missing",
    "AccessDenied": "access_denied",
    "NoSuchBucket": "storage_missing",
}
TRANSIENT_HTTP_STATUS = frozenset({429, 500, 502, 503, 504})


def classify(exc: BaseException) -> tuple[FailureClass, str]:
    """Return (class, sanitized code). Never includes the exception message."""
    if isinstance(exc, WorkerError):
        return exc.failure_class, exc.code
    if isinstance(exc, ClientError):
        code = str(exc.response.get("Error", {}).get("Code", "unknown"))
        status = int(exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0))
        if code in PERMANENT_AWS_CODES:
            return FailureClass.PERMANENT, PERMANENT_AWS_CODES[code]
        if code in TRANSIENT_AWS_CODES or status in TRANSIENT_HTTP_STATUS:
            return FailureClass.TRANSIENT, f"aws_{code}"
        return FailureClass.UNKNOWN, f"aws_{code}"
    if isinstance(
        exc,
        ReadTimeoutError | ConnectTimeoutError | EndpointConnectionError | ConnectionClosedError,
    ):
        return FailureClass.TRANSIENT, f"network_{type(exc).__name__}"
    if isinstance(exc, ValidationError | UnicodeDecodeError | json.JSONDecodeError):
        return FailureClass.PERMANENT, "invalid_input"
    return FailureClass.UNKNOWN, f"unhandled_{type(exc).__name__}"
