"""W1-I: SQS consumer concurrency, partial batch acks and drain, against an in-memory queue."""

from __future__ import annotations

import os
import signal
import threading
import time
from typing import Any, cast

from textstyle_workers.consumer import SqsConsumer, decode_message, encode_message
from textstyle_workers.processor import Action, DeliveryContext, Disposition


class FakeSqs:
    """Just enough of the SQS client surface the consumer uses."""

    def __init__(self, bodies: list[str]) -> None:
        self._lock = threading.Lock()
        self.pending = [
            {"MessageId": str(i), "ReceiptHandle": f"rh-{i}", "Body": body}
            for i, body in enumerate(bodies)
        ]
        self.deleted: list[str] = []
        self.visibility: dict[str, int] = {}
        self.sent: list[tuple[str, str]] = []

    def receive_message(self, **kw: Any) -> dict[str, Any]:
        with self._lock:
            batch = self.pending[: kw["MaxNumberOfMessages"]]
            self.pending = self.pending[len(batch) :]
        out = [{**m, "Attributes": {"ApproximateReceiveCount": "1"}} for m in batch]
        return {"Messages": out}

    def delete_message(self, QueueUrl: str, ReceiptHandle: str) -> None:
        with self._lock:
            self.deleted.append(ReceiptHandle)

    def change_message_visibility(self, **kw: Any) -> None:
        with self._lock:
            self.visibility[kw["ReceiptHandle"]] = kw["VisibilityTimeout"]

    def send_message(self, QueueUrl: str, MessageBody: str) -> None:
        with self._lock:
            self.sent.append((QueueUrl, MessageBody))


def _consumer(sqs: FakeSqs, handler: Any, **kw: Any) -> SqsConsumer:
    params: dict[str, Any] = {
        "max_inflight": 2,
        "visibility_timeout_s": 30,
        "drain_s": 5.0,
        "abort_grace_s": 5.0,
        "poll_wait_s": 0,
    }
    params.update(kw)
    return SqsConsumer(cast(Any, sqs), "q", handler, **params)


def test_message_roundtrip_and_rejects_garbage() -> None:
    assert decode_message(encode_message("job-1")) == "job-1"
    assert decode_message("not json") is None
    assert decode_message('{"job_id": "x", "v": 99}') is None


def test_concurrency_is_bounded() -> None:
    sqs = FakeSqs([encode_message(f"j{i}") for i in range(9)])

    def handler(job_id: str, ctx: DeliveryContext) -> Disposition:
        time.sleep(0.05)
        return Disposition(Action.ACK)

    consumer = _consumer(sqs, handler, max_inflight=3)
    consumer.run(until_idle=True)
    assert consumer.stats.acked == 9
    assert 1 <= consumer.stats.peak_inflight <= 3


def test_partial_batch_acks_only_successes() -> None:
    sqs = FakeSqs([encode_message(j) for j in ("ok", "retry", "bad", "crash")] + ["garbage"])

    def handler(job_id: str, ctx: DeliveryContext) -> Disposition:
        if job_id == "ok":
            return Disposition(Action.ACK)
        if job_id == "retry":
            return Disposition(Action.RETRY, 7)
        if job_id == "crash":
            raise RuntimeError("PRIVATE")
        return Disposition(Action.ABANDON)

    consumer = _consumer(sqs, handler, max_inflight=5, dlq_url="dlq")
    consumer.run(until_idle=True)
    assert sorted(sqs.deleted) == ["rh-0", "rh-4"]  # the ok job + malformed moved to DLQ
    assert sqs.visibility == {"rh-1": 7}
    assert sqs.sent == [("dlq", "garbage")]
    assert consumer.stats.abandoned == 2 and consumer.stats.malformed == 1


def test_drain_lets_inflight_jobs_finish() -> None:
    sqs = FakeSqs([encode_message("slow")])
    started = threading.Event()

    def handler(job_id: str, ctx: DeliveryContext) -> Disposition:
        started.set()
        time.sleep(0.3)
        return Disposition(Action.ACK)

    consumer = _consumer(sqs, handler)
    runner = threading.Thread(target=consumer.run)
    runner.start()
    assert started.wait(2)
    consumer.request_stop()
    runner.join(5)
    assert not runner.is_alive()
    assert sqs.deleted == ["rh-0"]


def test_drain_timeout_aborts_and_releases() -> None:
    sqs = FakeSqs([encode_message("stuck")])
    started = threading.Event()

    def handler(job_id: str, ctx: DeliveryContext) -> Disposition:
        started.set()
        while not ctx.abort.is_set():  # a job that checkpoints until told to stop
            time.sleep(0.01)
        return Disposition(Action.RETRY, 0)

    consumer = _consumer(sqs, handler, drain_s=0.1)
    runner = threading.Thread(target=consumer.run)
    runner.start()
    assert started.wait(2)
    consumer.request_stop()
    runner.join(5)
    assert sqs.deleted == []
    assert sqs.visibility == {"rh-0": 0}


def test_sigterm_triggers_drain() -> None:
    sqs = FakeSqs([])
    consumer = _consumer(sqs, lambda j, c: Disposition(Action.ACK))
    previous = (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT))
    try:
        consumer.install_signal_handlers()
        os.kill(os.getpid(), signal.SIGTERM)
        assert consumer.stopping
        consumer.run()  # returns immediately: polling already stopped
    finally:
        signal.signal(signal.SIGTERM, previous[0])
        signal.signal(signal.SIGINT, previous[1])
