"""W1-I integration tests against LocalStack: the outline 14.6 failure-injection list.

Skipped unless LOCALSTACK_URL is set, e.g.
    docker run -d --name ls -p 127.0.0.1:4566:4566 -e SERVICES=s3,sqs,dynamodb \
        localstack/localstack:4.4
    LOCALSTACK_URL=http://127.0.0.1:4566 uv run pytest -m slow tests/w1_i_workers
Credentials are dummies and the endpoint must be local: no real AWS call is possible.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import boto3
import pytest
from botocore.exceptions import ClientError, ReadTimeoutError
from textstyle_core.schemas import ComponentScore, Corpus
from textstyle_workers.consumer import SqsConsumer, encode_message
from textstyle_workers.errors import StaleLeaseError, TransientError
from textstyle_workers.jobs import Job, JobStore
from textstyle_workers.mock_scorer import SleepingMockScorer
from textstyle_workers.processor import Action, DeliveryContext, JobProcessor
from textstyle_workers.states import JobStatus
from textstyle_workers.storage import BlobStore, report_key
from textstyle_workers.submit import submit_job

LOCALSTACK_URL = os.environ.get("LOCALSTACK_URL", "")

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(not LOCALSTACK_URL, reason="set LOCALSTACK_URL to run LocalStack tests"),
]

MAX_RECEIVE = 3
VISIBILITY_S = 2
LEASE_S = 60


class SimulatedKillError(BaseException):
    """BaseException so no handler catches it: models the process dying at a checkpoint."""


class FakeClock:
    def __init__(self) -> None:
        self.t = time.time()

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


def _corpus(slot: str, n: int) -> Corpus:
    return Corpus.model_validate(
        {
            "corpus_id": f"c-{slot}",
            "author_slot": slot,
            "source_dataset": "synthetic",
            "messages": [
                {
                    "message_id": f"{slot}{i}",
                    "author_id": f"persona-{slot}",
                    "platform": "synthetic",
                    "text": f"synthetic message number {i}",
                }
                for i in range(n)
            ],
        }
    )


@dataclass
class Env:
    s3: Any
    sqs: Any
    ddb: Any
    bucket: str
    table: str
    queue_url: str
    dlq_url: str
    clock: FakeClock
    jobs: JobStore
    blobs: BlobStore

    def submit(
        self, n_a: int = 3, n_b: int = 3, ttl: int = 3600, raw_b: bytes | None = None
    ) -> str:
        upload = uuid.uuid4().hex
        key_a, key_b = f"incoming/anon/{upload}/A", f"incoming/anon/{upload}/B"
        self.blobs.put_corpus(key_a, _corpus("A", n_a))
        if raw_b is None:
            self.blobs.put_corpus(key_b, _corpus("B", n_b))
        else:
            self.s3.put_object(Bucket=self.bucket, Key=key_b, Body=raw_b)
        return submit_job(
            self.jobs,
            self.sqs,
            self.queue_url,
            owner_id="anon",
            idempotency_key=upload,
            upload_a_key=key_a,
            upload_b_key=key_b,
            ttl_seconds=ttl,
        )

    def processor(
        self,
        scorer: Any = None,
        *,
        worker_id: str = "w1",
        checkpoint: Callable[[str], None] | None = None,
        blobs: BlobStore | None = None,
    ) -> JobProcessor:
        return JobProcessor(
            self.jobs,
            blobs or self.blobs,
            scorer or SleepingMockScorer(0.05),
            worker_id=worker_id,
            max_receive_count=MAX_RECEIVE,
            backoff_base_s=0,
            min_retry_delay_s=1,
            checkpoint=checkpoint,
        )

    def consumer(self, processor: JobProcessor, **kw: Any) -> SqsConsumer:
        params: dict[str, Any] = {
            "max_inflight": 4,
            "visibility_timeout_s": VISIBILITY_S,
            "drain_s": 5.0,
            "abort_grace_s": 5.0,
            "poll_wait_s": 2,
            "dlq_url": self.dlq_url,
        }
        params.update(kw)
        return SqsConsumer(self.sqs, self.queue_url, processor.handle, **params)

    def job(self, job_id: str) -> Job:
        job = self.jobs.get(job_id)
        assert job is not None
        return job

    def exists(self, key: str) -> bool:
        try:
            self.s3.head_object(Bucket=self.bucket, Key=key)
        except ClientError:
            return False
        return True

    def queue_depth(self, url: str) -> int:
        attrs = self.sqs.get_queue_attributes(
            QueueUrl=url,
            AttributeNames=[
                "ApproximateNumberOfMessages",
                "ApproximateNumberOfMessagesNotVisible",
            ],
        )["Attributes"]
        return int(attrs["ApproximateNumberOfMessages"]) + int(
            attrs["ApproximateNumberOfMessagesNotVisible"]
        )

    def wait_visible(self) -> None:
        time.sleep(VISIBILITY_S + 0.5)


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> Iterator[Env]:
    host = urlparse(LOCALSTACK_URL).hostname
    assert host in {"localhost", "127.0.0.1"}, "LocalStack tests only run against a local endpoint"
    for var, value in {
        "AWS_ACCESS_KEY_ID": "test",
        "AWS_SECRET_ACCESS_KEY": "test",
        "AWS_DEFAULT_REGION": "us-east-1",
    }.items():
        monkeypatch.setenv(var, value)
    monkeypatch.delenv("AWS_PROFILE", raising=False)

    def client(name: str) -> Any:
        factory: Any = boto3.client
        return factory(name, endpoint_url=LOCALSTACK_URL, region_name="us-east-1")

    s3, sqs, ddb = client("s3"), client("sqs"), client("dynamodb")
    suffix = uuid.uuid4().hex[:10]
    bucket, table = f"w1i-{suffix}", f"w1i-jobs-{suffix}"
    s3.create_bucket(Bucket=bucket)
    ddb.create_table(
        TableName=table,
        KeySchema=[{"AttributeName": "job_id", "KeyType": "HASH"}],
        AttributeDefinitions=[{"AttributeName": "job_id", "AttributeType": "S"}],
        BillingMode="PAY_PER_REQUEST",
    )
    ddb.get_waiter("table_exists").wait(TableName=table)
    dlq_url = sqs.create_queue(QueueName=f"w1i-dlq-{suffix}")["QueueUrl"]
    dlq_arn = sqs.get_queue_attributes(QueueUrl=dlq_url, AttributeNames=["QueueArn"])["Attributes"][
        "QueueArn"
    ]
    queue_url = sqs.create_queue(
        QueueName=f"w1i-q-{suffix}",
        Attributes={
            "VisibilityTimeout": str(VISIBILITY_S),
            "RedrivePolicy": json.dumps(
                {"deadLetterTargetArn": dlq_arn, "maxReceiveCount": str(MAX_RECEIVE)}
            ),
        },
    )["QueueUrl"]
    clock = FakeClock()
    yield Env(
        s3=s3,
        sqs=sqs,
        ddb=ddb,
        bucket=bucket,
        table=table,
        queue_url=queue_url,
        dlq_url=dlq_url,
        clock=clock,
        jobs=JobStore(ddb, table, lease_seconds=LEASE_S, clock=clock),
        blobs=BlobStore(s3, bucket),
    )
    sqs.delete_queue(QueueUrl=queue_url)
    sqs.delete_queue(QueueUrl=dlq_url)
    ddb.delete_table(TableName=table)
    for obj in s3.list_objects_v2(Bucket=bucket).get("Contents", []):
        s3.delete_object(Bucket=bucket, Key=obj["Key"])
    s3.delete_bucket(Bucket=bucket)


def _kill_at(stage: str) -> Callable[[str], None]:
    def hook(name: str) -> None:
        if name == stage:
            raise SimulatedKillError(name)

    return hook


def _assert_completed_once(env: Env, job_id: str) -> Job:
    job = env.job(job_id)
    assert job.status is JobStatus.COMPLETED
    assert job.result_key == report_key("anon", job_id)
    assert env.exists(job.result_key)
    assert not env.exists(job.upload_a_key) and not env.exists(job.upload_b_key)
    assert env.queue_depth(env.queue_url) == 0
    return job


# ---- happy path and bounded concurrency ----------------------------------------------


def test_jobs_complete_with_bounded_concurrency(env: Env) -> None:
    ids = [env.submit() for _ in range(6)]
    consumer = env.consumer(env.processor(SleepingMockScorer(0.2)), max_inflight=2)
    consumer.run(until_idle=True)
    for job_id in ids:
        _assert_completed_once(env, job_id)
    assert consumer.stats.peak_inflight <= 2
    report = env.blobs.load_report(report_key("anon", ids[0]))
    assert report.decision == "INCONCLUSIVE"  # no decision policy wired yet
    assert report.abstention_reason == "decision_policy_unavailable"


def test_resubmitting_same_idempotency_key_returns_same_job(env: Env) -> None:
    env.blobs.put_corpus("incoming/anon/k/A", _corpus("A", 2))
    env.blobs.put_corpus("incoming/anon/k/B", _corpus("B", 2))
    args: dict[str, Any] = {
        "owner_id": "anon",
        "idempotency_key": "client-key",
        "upload_a_key": "incoming/anon/k/A",
        "upload_b_key": "incoming/anon/k/B",
        "ttl_seconds": 3600,
    }
    first = submit_job(env.jobs, env.sqs, env.queue_url, **args)
    second = submit_job(env.jobs, env.sqs, env.queue_url, **args)
    assert first == second
    env.consumer(env.processor()).run(until_idle=True)
    job = _assert_completed_once(env, first)
    assert job.attempt == 1  # the duplicate message did not cause a second analysis


# ---- 14.6: kill worker at each critical point ------------------------------------------


def test_kill_after_encoding_before_report_write(env: Env) -> None:
    job_id = env.submit()
    crashed = env.consumer(env.processor(checkpoint=_kill_at("after_encoding")))
    crashed.run(until_idle=True)
    assert crashed.stats.crashed == 1
    job = env.job(job_id)
    assert job.status is JobStatus.ENCODING and job.attempt == 1
    assert not env.exists(report_key("anon", job_id))

    env.clock.advance(LEASE_S + 1)  # lease expires
    env.wait_visible()  # message reappears
    env.consumer(env.processor(worker_id="w2")).run(until_idle=True)
    job = _assert_completed_once(env, job_id)
    assert job.attempt == 2 and job.lease_owner == "w2"


def test_kill_after_report_write_before_ack(env: Env) -> None:
    job_id = env.submit()
    env.consumer(env.processor(checkpoint=_kill_at("after_report_write"))).run(until_idle=True)
    assert env.job(job_id).status is JobStatus.REPORTING
    key = report_key("anon", job_id)
    etag = env.s3.head_object(Bucket=env.bucket, Key=key)["ETag"]

    env.clock.advance(LEASE_S + 1)
    env.wait_visible()
    env.consumer(env.processor(worker_id="w2")).run(until_idle=True)
    _assert_completed_once(env, job_id)
    assert env.s3.head_object(Bucket=env.bucket, Key=key)["ETag"] == etag  # not rewritten


def test_kill_after_terminal_write_before_ack(env: Env) -> None:
    job_id = env.submit()
    env.consumer(env.processor(checkpoint=_kill_at("before_ack"))).run(until_idle=True)
    before = env.job(job_id)
    assert before.status is JobStatus.COMPLETED
    assert env.queue_depth(env.queue_url) == 1  # never acked

    env.wait_visible()
    env.consumer(env.processor(worker_id="w2")).run(until_idle=True)
    assert env.job(job_id) == before  # redelivery only acks; no re-processing
    assert env.queue_depth(env.queue_url) == 0


# ---- 14.6: S3 timeout, model 503/429, mid-request cancellation ---------------------------


class FlakyBlobStore(BlobStore):
    def __init__(self, base: BlobStore, failures: int) -> None:
        super().__init__(base._s3, base.bucket)
        self.failures = failures

    def load_corpus(self, key: str) -> Corpus:
        if self.failures > 0:
            self.failures -= 1
            raise ReadTimeoutError(endpoint_url="s3")
        return super().load_corpus(key)


class FlakyScorer(SleepingMockScorer):
    def __init__(self, code: str, failures: int) -> None:
        super().__init__(0.01)
        self.code, self.failures = code, failures

    def score(self, corpus_a: Corpus, corpus_b: Corpus) -> ComponentScore:
        if self.failures > 0:
            self.failures -= 1
            raise TransientError(self.code)
        return super().score(corpus_a, corpus_b)


def test_s3_timeout_is_retried(env: Env) -> None:
    job_id = env.submit()
    consumer = env.consumer(env.processor(blobs=FlakyBlobStore(env.blobs, failures=1)))
    consumer.run(until_idle=True)
    job = _assert_completed_once(env, job_id)
    assert job.attempt == 2 and consumer.stats.retried == 1


def test_model_503_is_retried(env: Env) -> None:
    job_id = env.submit()
    env.consumer(env.processor(FlakyScorer("model_503", failures=1))).run(until_idle=True)
    assert _assert_completed_once(env, job_id).attempt == 2


def test_model_429_exhausts_retries_to_dlq(env: Env) -> None:
    job_id = env.submit()
    consumer = env.consumer(env.processor(FlakyScorer("model_429", failures=99)))
    consumer.run(until_idle=True)
    job = env.job(job_id)
    assert job.status is JobStatus.FAILED_RETRY_EXHAUSTED
    assert (job.failure_class, job.error_code) == ("TRANSIENT", "model_429")
    assert job.attempt == MAX_RECEIVE
    assert not env.exists(job.upload_a_key) and not env.exists(job.upload_b_key)
    # One more receive lets SQS apply the redrive policy.
    env.sqs.receive_message(QueueUrl=env.queue_url, WaitTimeSeconds=1)
    assert env.queue_depth(env.queue_url) == 0
    assert env.queue_depth(env.dlq_url) == 1


def test_mid_request_cancellation(env: Env) -> None:
    job_id = env.submit()

    class CancellingScorer(SleepingMockScorer):
        def score(self, corpus_a: Corpus, corpus_b: Corpus) -> ComponentScore:
            assert env.jobs.request_cancel(job_id)  # the API cancels while the model runs
            return super().score(corpus_a, corpus_b)

    env.consumer(env.processor(CancellingScorer(0.01))).run(until_idle=True)
    job = env.job(job_id)
    assert job.status is JobStatus.CANCELLED
    assert not env.exists(report_key("anon", job_id))
    assert not env.exists(job.upload_a_key) and not env.exists(job.upload_b_key)
    assert env.queue_depth(env.queue_url) == 0
    assert not env.jobs.request_cancel(job_id)  # terminal: cancel is a no-op


# ---- 14.6: duplicates and out-of-order retries -------------------------------------------


def test_duplicate_messages_process_once(env: Env) -> None:
    job_id = env.submit()
    env.sqs.send_message(QueueUrl=env.queue_url, MessageBody=encode_message(job_id))
    consumer = env.consumer(env.processor(SleepingMockScorer(0.5)), max_inflight=2)
    consumer.run(until_idle=True)
    job = _assert_completed_once(env, job_id)
    assert job.attempt == 1
    assert consumer.stats.acked == 2


def test_out_of_order_retry_after_completion_is_noop(env: Env) -> None:
    job_id = env.submit()
    env.consumer(env.processor()).run(until_idle=True)
    done = _assert_completed_once(env, job_id)
    env.sqs.send_message(QueueUrl=env.queue_url, MessageBody=encode_message(job_id))
    env.consumer(env.processor(worker_id="late")).run(until_idle=True)
    assert env.job(job_id) == done
    assert env.queue_depth(env.queue_url) == 0


# ---- 14.6: input deleted while queued -------------------------------------------------------


def test_input_deleted_while_queued_fails_permanently(env: Env) -> None:
    job_id = env.submit()
    job = env.job(job_id)
    env.s3.delete_object(Bucket=env.bucket, Key=job.upload_b_key)
    env.consumer(env.processor()).run(until_idle=True)
    job = env.job(job_id)
    assert job.status is JobStatus.FAILED_PERMANENT
    assert (job.failure_class, job.error_code) == ("PERMANENT", "input_missing")
    assert not env.exists(job.upload_a_key)  # cleanup still ran
    assert env.queue_depth(env.queue_url) == 0 and env.queue_depth(env.dlq_url) == 0


# ---- 14.6: mixed batch -------------------------------------------------------------------------


def test_mixed_batch_of_valid_invalid_expired_and_garbage(env: Env) -> None:
    valid = env.submit()
    invalid = env.submit(raw_b=b'{"not": "a corpus", "text": "PRIVATE"}')
    not_utf8 = env.submit(raw_b=b"\xff\xfe\x00bad")
    expired = env.submit(ttl=-10)
    insufficient = env.submit(n_b=0)
    env.sqs.send_message(QueueUrl=env.queue_url, MessageBody="garbage")

    consumer = env.consumer(env.processor(), max_inflight=6)
    consumer.run(until_idle=True)

    _assert_completed_once(env, valid)
    for bad in (invalid, not_utf8):
        job = env.job(bad)
        assert (job.status, job.error_code) == (JobStatus.FAILED_PERMANENT, "invalid_input")
    assert env.job(expired).status is JobStatus.EXPIRED
    inconclusive = env.job(insufficient)
    assert inconclusive.status is JobStatus.INCONCLUSIVE
    report = env.blobs.load_report(report_key("anon", insufficient))
    assert report.abstention_reason == "insufficient_input"
    for job_id in (valid, invalid, not_utf8, expired, insufficient):
        job = env.job(job_id)
        assert not env.exists(job.upload_a_key) and not env.exists(job.upload_b_key)
    assert consumer.stats.malformed == 1
    assert env.queue_depth(env.queue_url) == 0
    assert env.queue_depth(env.dlq_url) == 1  # only the garbage message


# ---- 14.6: expired lease + fencing ------------------------------------------------------------


def test_fencing_token_blocks_stale_worker(env: Env) -> None:
    job_id = env.submit()
    successor = env.processor(worker_id="w2")
    takeover_result: list[Action] = []

    def lease_expires_mid_job(stage: str) -> None:
        if stage == "after_encoding" and not takeover_result:
            env.clock.advance(LEASE_S + 1)  # w1 stalls past its lease...
            # ...and w2 takes over and finishes the job.
            disposition = successor.handle(job_id, DeliveryContext(receive_count=2))
            takeover_result.append(disposition.action)

    stale = env.processor(worker_id="w1", checkpoint=lease_expires_mid_job)
    disposition = stale.handle(job_id, DeliveryContext(receive_count=1))

    assert takeover_result == [Action.ACK]
    assert disposition.action is Action.ABANDON  # w1's next fenced write was rejected
    job = env.job(job_id)
    assert job.status is JobStatus.COMPLETED and job.attempt == 2 and job.lease_owner == "w2"
    assert env.exists(report_key("anon", job_id))


def test_stale_token_cannot_write_failure_over_completion(env: Env) -> None:
    job_id = env.submit()
    _, stale_lease = env.jobs.acquire_lease(job_id, "w1")
    env.clock.advance(LEASE_S + 1)
    assert env.processor(worker_id="w2").handle(job_id, DeliveryContext(1)).action is Action.ACK
    with pytest.raises(StaleLeaseError):
        env.jobs.finish_failed(stale_lease, JobStatus.FAILED_PERMANENT, error_code="x")
    with pytest.raises(StaleLeaseError):
        env.jobs.release(stale_lease)
    assert env.job(job_id).status is JobStatus.COMPLETED


# ---- graceful shutdown ------------------------------------------------------------------------


def test_sigterm_drain_releases_unfinished_job_for_redelivery(env: Env) -> None:
    job_id = env.submit()
    consumer = env.consumer(env.processor(SleepingMockScorer(1.0)), drain_s=0.1)
    runner = threading.Thread(target=consumer.run)
    runner.start()
    deadline = time.time() + 10
    while env.job(job_id).status is not JobStatus.ENCODING and time.time() < deadline:
        time.sleep(0.05)
    consumer.request_stop()
    runner.join(15)
    assert not runner.is_alive()
    released = env.job(job_id)
    assert released.status is JobStatus.QUEUED and released.lease_expires_at == 0

    env.consumer(env.processor(worker_id="w2")).run(until_idle=True)
    assert _assert_completed_once(env, job_id).attempt == 2
