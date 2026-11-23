"""W1-I: JobStore conditional-write semantics against a stubbed DynamoDB client.

botocore's Stubber intercepts every call, so nothing leaves the process.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import boto3
import pytest
from botocore.stub import ANY, Stubber
from textstyle_workers.errors import (
    IdempotencyConflictError,
    JobTerminalError,
    LeaseHeldError,
    StaleLeaseError,
)
from textstyle_workers.jobs import JobStore, Lease, idempotency_record_id, request_fingerprint
from textstyle_workers.states import JobStatus

NOW = 1_000_000.0


def _item(status: str, attempt: int, owner: str | None = "w1", lease_exp: float = 0) -> Any:
    item: dict[str, Any] = {
        "job_id": {"S": "job-1"},
        "owner_id": {"S": "anon"},
        "status": {"S": status},
        "attempt": {"N": str(attempt)},
        "lease_expires_at": {"N": str(int(lease_exp))},
        "upload_a_key": {"S": "incoming/anon/u/A"},
        "upload_b_key": {"S": "incoming/anon/u/B"},
        "expires_at": {"N": str(int(NOW) + 3600)},
        "cancel_requested": {"BOOL": False},
    }
    if owner is not None:
        item["lease_owner"] = {"S": owner}
    return item


@pytest.fixture
def stubbed() -> Iterator[tuple[JobStore, Stubber]]:
    client = boto3.client(
        "dynamodb",
        region_name="us-east-1",
        aws_access_key_id="test",
        aws_secret_access_key="test",
        endpoint_url="http://127.0.0.1:9",
    )
    with Stubber(client) as stub:
        yield JobStore(client, "jobs", lease_seconds=60, clock=lambda: NOW), stub
        stub.assert_no_pending_responses()


def _condition_failed(stub: Stubber, method: str) -> None:
    stub.add_client_error(method, service_error_code="ConditionalCheckFailedException")


def test_acquire_lease_returns_incremented_fencing_token(stubbed: tuple[JobStore, Stubber]) -> None:
    store, stub = stubbed
    stub.add_response(
        "update_item",
        {"Attributes": _item("VALIDATING", 3, lease_exp=NOW + 60)},
        {
            "TableName": "jobs",
            "Key": {"job_id": {"S": "job-1"}},
            "UpdateExpression": ANY,
            "ConditionExpression": ANY,
            "ExpressionAttributeNames": ANY,
            "ExpressionAttributeValues": ANY,
            "ReturnValues": "ALL_NEW",
        },
    )
    job, lease = store.acquire_lease("job-1", "w1")
    assert lease == Lease("job-1", 3, "w1")
    assert job.status is JobStatus.VALIDATING


def test_acquire_on_terminal_job_raises_terminal(stubbed: tuple[JobStore, Stubber]) -> None:
    store, stub = stubbed
    _condition_failed(stub, "update_item")
    stub.add_response("get_item", {"Item": _item("COMPLETED", 2)})
    with pytest.raises(JobTerminalError):
        store.acquire_lease("job-1", "w2")


def test_acquire_on_live_lease_raises_lease_held(stubbed: tuple[JobStore, Stubber]) -> None:
    store, stub = stubbed
    _condition_failed(stub, "update_item")
    stub.add_response("get_item", {"Item": _item("ENCODING", 2, lease_exp=NOW + 30)})
    with pytest.raises(LeaseHeldError):
        store.acquire_lease("job-1", "w2")


def test_stale_fencing_token_is_rejected(stubbed: tuple[JobStore, Stubber]) -> None:
    store, stub = stubbed
    _condition_failed(stub, "update_item")
    # A newer attempt (token 2, other worker) owns the job now.
    stub.add_response("get_item", {"Item": _item("SCORING", 2, owner="w2")})
    with pytest.raises(StaleLeaseError):
        store.transition(Lease("job-1", 1, "w1"), JobStatus.ENCODING, JobStatus.SCORING)


def test_stale_worker_cannot_overwrite_newer_terminal(stubbed: tuple[JobStore, Stubber]) -> None:
    store, stub = stubbed
    _condition_failed(stub, "update_item")
    stub.add_response("get_item", {"Item": _item("COMPLETED", 2, owner="w2")})
    with pytest.raises(StaleLeaseError):
        store.finish_failed(Lease("job-1", 1, "w1"), JobStatus.FAILED_PERMANENT)


def test_illegal_transition_never_reaches_dynamodb(stubbed: tuple[JobStore, Stubber]) -> None:
    store, _ = stubbed
    with pytest.raises(ValueError):
        store.transition(Lease("job-1", 1, "w1"), JobStatus.QUEUED, JobStatus.COMPLETED)
    with pytest.raises(ValueError):
        store.finish_failed(Lease("job-1", 1, "w1"), JobStatus.COMPLETED)


def test_repeated_idempotency_key_returns_same_job(stubbed: tuple[JobStore, Stubber]) -> None:
    store, stub = stubbed
    record = idempotency_record_id("anon", "k1")
    _condition_failed(stub, "put_item")
    stub.add_response(
        "get_item",
        {
            "Item": {
                "job_id": {"S": record},
                "target_job_id": {"S": "job-1"},
                "fingerprint": {"S": request_fingerprint("a", "b")},
            }
        },
    )
    _condition_failed(stub, "put_item")  # job item already exists too
    job_id, created = store.create_job("anon", "k1", "a", "b", ttl_seconds=3600)
    assert (job_id, created) == ("job-1", False)


def test_idempotency_key_reuse_with_other_content_conflicts(
    stubbed: tuple[JobStore, Stubber],
) -> None:
    store, stub = stubbed
    record = idempotency_record_id("anon", "k1")
    _condition_failed(stub, "put_item")
    stub.add_response(
        "get_item",
        {
            "Item": {
                "job_id": {"S": record},
                "target_job_id": {"S": "job-1"},
                "fingerprint": {"S": request_fingerprint("a", "b")},
            }
        },
    )
    with pytest.raises(IdempotencyConflictError):
        store.create_job("anon", "k1", "a", "OTHER", ttl_seconds=3600)
