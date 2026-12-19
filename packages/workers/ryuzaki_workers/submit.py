"""Enqueue side of the pipeline, used by the API: idempotent create -> QUEUED -> send."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .consumer import encode_message
from .jobs import JobStore
from .states import TERMINAL, JobStatus

if TYPE_CHECKING:
    from mypy_boto3_sqs.client import SQSClient


def submit_job(
    jobs: JobStore,
    sqs: SQSClient,
    queue_url: str,
    *,
    owner_id: str,
    idempotency_key: str,
    upload_a_key: str,
    upload_b_key: str,
    ttl_seconds: int,
) -> str:
    """Safe to retry: a repeated key returns the same job_id (outline 12.7).

    The message is (re)sent whenever the job is not terminal, so a crash between the
    state write and the send cannot strand a job; duplicates are absorbed by workers.
    """
    job_id, _ = jobs.create_job(owner_id, idempotency_key, upload_a_key, upload_b_key, ttl_seconds)
    jobs.advance(job_id, JobStatus.CREATED, JobStatus.UPLOADED)
    jobs.advance(job_id, JobStatus.UPLOADED, JobStatus.QUEUED)
    job = jobs.get(job_id)
    if job is not None and job.status not in TERMINAL:
        sqs.send_message(QueueUrl=queue_url, MessageBody=encode_message(job_id))
    return job_id
