"""DynamoDB job store: conditional transitions, fencing token leases and idempotency keys.

Table layout (outline 13.1): partition key `job_id` (string). Idempotency records share
the table under `job_id = "idem#<sha256(owner, key)>"` so no extra table is needed.

Fencing: every lease acquisition increments `attempt`. All worker writes are conditional
on `attempt = <token> AND lease_owner = <worker>`, so a worker whose lease expired and was
taken over can never overwrite the newer attempt's state.
"""

from __future__ import annotations

import hashlib
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from botocore.exceptions import ClientError

from .errors import (
    IdempotencyConflictError,
    JobNotFoundError,
    JobTerminalError,
    LeaseHeldError,
    StaleLeaseError,
)
from .states import LEASABLE, TERMINAL, JobStatus, can_transition

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.client import DynamoDBClient

Item = Mapping[str, Any]

IDEMPOTENCY_PREFIX = "idem#"


@dataclass(frozen=True)
class Job:
    job_id: str
    owner_id: str
    status: JobStatus
    attempt: int
    lease_owner: str | None
    lease_expires_at: float
    upload_a_key: str
    upload_b_key: str
    result_key: str | None
    expires_at: int
    cancel_requested: bool
    failure_class: str | None
    error_code: str | None


@dataclass(frozen=True)
class Lease:
    """Proof of ownership for one processing attempt. `token` is the fencing token."""

    job_id: str
    token: int
    worker_id: str


def idempotency_record_id(owner_id: str, idempotency_key: str) -> str:
    """Hash so raw client keys (which may be arbitrary strings) are never stored as keys."""
    digest = hashlib.sha256(f"{owner_id}\x00{idempotency_key}".encode()).hexdigest()
    return IDEMPOTENCY_PREFIX + digest


def request_fingerprint(upload_a_key: str, upload_b_key: str) -> str:
    return hashlib.sha256(f"{upload_a_key}\x00{upload_b_key}".encode()).hexdigest()


def _s(value: str) -> dict[str, Any]:
    return {"S": value}


def _n(value: float) -> dict[str, Any]:
    return {"N": str(int(value)) if float(value).is_integer() else f"{value:.3f}"}


def _str(item: Item, key: str) -> str | None:
    attr = item.get(key)
    return None if attr is None or "NULL" in attr else str(attr["S"])


def _num(item: Item, key: str, default: float = 0.0) -> float:
    attr = item.get(key)
    return default if attr is None else float(attr["N"])


def _job_from_item(item: Item) -> Job:
    return Job(
        job_id=str(item["job_id"]["S"]),
        owner_id=str(item["owner_id"]["S"]),
        status=JobStatus(item["status"]["S"]),
        attempt=int(_num(item, "attempt")),
        lease_owner=_str(item, "lease_owner"),
        lease_expires_at=_num(item, "lease_expires_at"),
        upload_a_key=str(item["upload_a_key"]["S"]),
        upload_b_key=str(item["upload_b_key"]["S"]),
        result_key=_str(item, "result_key"),
        expires_at=int(_num(item, "expires_at")),
        cancel_requested=bool(item.get("cancel_requested", {}).get("BOOL", False)),
        failure_class=_str(item, "failure_class"),
        error_code=_str(item, "error_code"),
    )


def _is_condition_failure(exc: ClientError) -> bool:
    return exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException"


def _in_clause(name: str, statuses: frozenset[JobStatus], values: dict[str, Any]) -> str:
    keys = []
    for i, status in enumerate(sorted(statuses)):
        key = f":{name}{i}"
        values[key] = _s(status.value)
        keys.append(key)
    return f"#status IN ({', '.join(keys)})"


class JobStore:
    def __init__(
        self,
        client: DynamoDBClient,
        table_name: str,
        *,
        lease_seconds: float = 240.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._db = client
        self._table = table_name
        self.lease_seconds = lease_seconds
        self.now = clock

    # ---- reads -------------------------------------------------------------------

    def get(self, job_id: str) -> Job | None:
        resp = self._db.get_item(
            TableName=self._table, Key={"job_id": _s(job_id)}, ConsistentRead=True
        )
        item = resp.get("Item")
        return None if item is None else _job_from_item(item)

    # ---- API-side operations (no lease) -------------------------------------------

    def create_job(
        self,
        owner_id: str,
        idempotency_key: str,
        upload_a_key: str,
        upload_b_key: str,
        ttl_seconds: int,
    ) -> tuple[str, bool]:
        """Create a job, or return the existing one for a repeated idempotency key.

        Returns (job_id, created). Crash-safe without transactions: the idempotency
        record is written first and the job put is itself conditional and repeatable.
        """
        now = self.now()
        expires_at = int(now) + ttl_seconds
        record_id = idempotency_record_id(owner_id, idempotency_key)
        fingerprint = request_fingerprint(upload_a_key, upload_b_key)
        job_id = str(uuid.uuid4())
        created = True
        try:
            self._db.put_item(
                TableName=self._table,
                Item={
                    "job_id": _s(record_id),
                    "target_job_id": _s(job_id),
                    "fingerprint": _s(fingerprint),
                    "expires_at": _n(expires_at),
                },
                ConditionExpression="attribute_not_exists(job_id)",
            )
        except ClientError as exc:
            if not _is_condition_failure(exc):
                raise
            existing = self._db.get_item(
                TableName=self._table, Key={"job_id": _s(record_id)}, ConsistentRead=True
            )["Item"]
            if existing["fingerprint"]["S"] != fingerprint:
                raise IdempotencyConflictError("idempotency_key_reused") from None
            job_id = str(existing["target_job_id"]["S"])
            created = False
        try:
            self._db.put_item(
                TableName=self._table,
                Item={
                    "job_id": _s(job_id),
                    "owner_id": _s(owner_id),
                    "status": _s(JobStatus.CREATED.value),
                    "attempt": _n(0),
                    "lease_expires_at": _n(0),
                    "upload_a_key": _s(upload_a_key),
                    "upload_b_key": _s(upload_b_key),
                    "created_at": _n(now),
                    "updated_at": _n(now),
                    "expires_at": _n(expires_at),
                    "cancel_requested": {"BOOL": False},
                },
                ConditionExpression="attribute_not_exists(job_id)",
            )
        except ClientError as exc:
            if not _is_condition_failure(exc):
                raise
        return job_id, created

    def advance(self, job_id: str, expected: JobStatus, target: JobStatus) -> bool:
        """Unleased conditional transition (API side: CREATED->UPLOADED->QUEUED).

        Returns False if the job was not in `expected` (already advanced or terminal).
        """
        if not can_transition(expected, target):
            raise ValueError(f"illegal transition {expected} -> {target}")
        try:
            self._db.update_item(
                TableName=self._table,
                Key={"job_id": _s(job_id)},
                UpdateExpression="SET #status = :to, updated_at = :now",
                ConditionExpression="#status = :from",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={
                    ":to": _s(target.value),
                    ":from": _s(expected.value),
                    ":now": _n(self.now()),
                },
            )
        except ClientError as exc:
            if _is_condition_failure(exc):
                return False
            raise
        return True

    def request_cancel(self, job_id: str) -> bool:
        """Best effort (outline 12.5): workers honour the flag at their next stage boundary."""
        values: dict[str, Any] = {":t": {"BOOL": True}, ":now": _n(self.now())}
        condition = "attribute_exists(job_id) AND NOT " + _in_clause("term", TERMINAL, values)
        try:
            self._db.update_item(
                TableName=self._table,
                Key={"job_id": _s(job_id)},
                UpdateExpression="SET cancel_requested = :t, updated_at = :now",
                ConditionExpression=condition,
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues=values,
            )
        except ClientError as exc:
            if _is_condition_failure(exc):
                return False
            raise
        return True

    # ---- worker operations (lease + fencing token) --------------------------------

    def acquire_lease(self, job_id: str, worker_id: str) -> tuple[Job, Lease]:
        now = self.now()
        values: dict[str, Any] = {
            ":validating": _s(JobStatus.VALIDATING.value),
            ":one": _n(1),
            ":worker": _s(worker_id),
            ":exp": _n(now + self.lease_seconds),
            ":now": _n(now),
        }
        condition = (
            "attribute_exists(job_id) AND "
            + _in_clause("ok", LEASABLE, values)
            + " AND lease_expires_at < :now"
        )
        try:
            resp = self._db.update_item(
                TableName=self._table,
                Key={"job_id": _s(job_id)},
                UpdateExpression=(
                    "SET #status = :validating, attempt = attempt + :one, "
                    "lease_owner = :worker, lease_expires_at = :exp, "
                    "updated_at = :now, last_heartbeat_at = :now"
                ),
                ConditionExpression=condition,
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues=values,
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if not _is_condition_failure(exc):
                raise
            current = self.get(job_id)
            if current is None:
                raise JobNotFoundError(job_id) from None
            if current.status in TERMINAL:
                raise JobTerminalError(current.status.value) from None
            if current.status in LEASABLE:
                raise LeaseHeldError("lease_held") from None
            raise LeaseHeldError(f"not_queued_{current.status.value}") from None
        job = _job_from_item(resp["Attributes"])
        return job, Lease(job_id=job_id, token=job.attempt, worker_id=worker_id)

    def _fenced_update(
        self,
        lease: Lease,
        target: JobStatus,
        *,
        expected: JobStatus | None,
        extra_set: Mapping[str, dict[str, Any]] | None = None,
        lease_expires_at: float,
    ) -> Job:
        now = self.now()
        values: dict[str, Any] = {
            ":to": _s(target.value),
            ":token": _n(lease.token),
            ":worker": _s(lease.worker_id),
            ":now": _n(now),
            ":lexp": _n(lease_expires_at),
        }
        sets = [
            "#status = :to",
            "updated_at = :now",
            "last_heartbeat_at = :now",
            "lease_expires_at = :lexp",
        ]
        names = {"#status": "status"}
        for i, (field, value) in enumerate((extra_set or {}).items()):
            names[f"#f{i}"] = field
            values[f":v{i}"] = value
            sets.append(f"#f{i} = :v{i}")
        condition = "attempt = :token AND lease_owner = :worker"
        if expected is not None:
            values[":from"] = _s(expected.value)
            condition += " AND #status = :from"
        else:
            condition += " AND NOT " + _in_clause("term", TERMINAL, values)
        try:
            resp = self._db.update_item(
                TableName=self._table,
                Key={"job_id": _s(lease.job_id)},
                UpdateExpression="SET " + ", ".join(sets),
                ConditionExpression=condition,
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=values,
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if not _is_condition_failure(exc):
                raise
            current = self.get(lease.job_id)
            if current is None:
                raise JobNotFoundError(lease.job_id) from None
            if current.attempt != lease.token or current.lease_owner != lease.worker_id:
                raise StaleLeaseError(lease.job_id) from None
            if current.status in TERMINAL:
                raise JobTerminalError(current.status.value) from None
            raise StaleLeaseError(lease.job_id) from None
        return _job_from_item(resp["Attributes"])

    def transition(
        self, lease: Lease, expected: JobStatus, target: JobStatus, *, result_key: str | None = None
    ) -> Job:
        """Fenced forward transition. Extends the lease; finishing a job ends it."""
        if not can_transition(expected, target):
            raise ValueError(f"illegal transition {expected} -> {target}")
        extra = {"result_key": _s(result_key)} if result_key is not None else None
        lease_end = 0.0 if target in TERMINAL else self.now() + self.lease_seconds
        return self._fenced_update(
            lease, target, expected=expected, extra_set=extra, lease_expires_at=lease_end
        )

    def finish_failed(
        self,
        lease: Lease,
        target: JobStatus,
        *,
        failure_class: str | None = None,
        error_code: str | None = None,
    ) -> Job:
        """Fenced move from any non-terminal state to a failure/cancel/expiry terminal."""
        if target not in TERMINAL or target in {JobStatus.COMPLETED, JobStatus.INCONCLUSIVE}:
            raise ValueError(f"{target} is not a failure terminal")
        extra: dict[str, dict[str, Any]] = {}
        if failure_class is not None:
            extra["failure_class"] = _s(failure_class)
        if error_code is not None:
            extra["error_code"] = _s(error_code)
        return self._fenced_update(
            lease, target, expected=None, extra_set=extra, lease_expires_at=0.0
        )

    def release(self, lease: Lease) -> Job:
        """Give the job back (drain or transient retry): QUEUED, lease cleared."""
        return self._fenced_update(lease, JobStatus.QUEUED, expected=None, lease_expires_at=0.0)
