"""SQS consumer with bounded concurrency, per-message acks and graceful SIGTERM drain.

Partial batch handling (outline 14.3): each message of a received batch is acked,
retried or left on its own, so one bad job never poisons the others in its batch.
"""

from __future__ import annotations

import json
import logging
import signal
import threading
import time
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from types import FrameType
from typing import TYPE_CHECKING

from .errors import classify
from .processor import Action, DeliveryContext, Disposition

if TYPE_CHECKING:
    from mypy_boto3_sqs.client import SQSClient
    from mypy_boto3_sqs.type_defs import MessageTypeDef

log = logging.getLogger(__name__)

MESSAGE_VERSION = 1
Handler = Callable[[str, DeliveryContext], Disposition]


def encode_message(job_id: str) -> str:
    """Queue messages carry the job id and a version only, never content (outline 13.3)."""
    return json.dumps({"job_id": job_id, "v": MESSAGE_VERSION})


def decode_message(body: str) -> str | None:
    try:
        data = json.loads(body)
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("v") != MESSAGE_VERSION:
        return None
    job_id = data.get("job_id")
    return job_id if isinstance(job_id, str) and job_id else None


@dataclass
class ConsumerStats:
    received: int = 0
    acked: int = 0
    retried: int = 0
    abandoned: int = 0
    crashed: int = 0
    malformed: int = 0
    released_on_stop: int = 0
    inflight: int = 0
    peak_inflight: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)


class SqsConsumer:
    def __init__(
        self,
        sqs: SQSClient,
        queue_url: str,
        handler: Handler,
        *,
        max_inflight: int,
        visibility_timeout_s: int,
        drain_s: float,
        abort_grace_s: float = 15.0,
        poll_wait_s: int = 10,
        dlq_url: str | None = None,
    ) -> None:
        if max_inflight < 1:
            raise ValueError("max_inflight must be >= 1")
        self._sqs = sqs
        self.queue_url = queue_url
        self._handler = handler
        self.max_inflight = max_inflight
        self.visibility_timeout_s = visibility_timeout_s
        self.drain_s = drain_s
        self.abort_grace_s = abort_grace_s
        self.poll_wait_s = poll_wait_s
        self.dlq_url = dlq_url
        self.stats = ConsumerStats()
        self._stopping = threading.Event()
        self._stop_requested_at: float | None = None
        self._abort = threading.Event()
        self._pool = ThreadPoolExecutor(max_workers=max_inflight, thread_name_prefix="job")
        self._inflight: set[Future[None]] = set()
        self._inflight_lock = threading.Lock()

    # ---- lifecycle -----------------------------------------------------------------

    def request_stop(self) -> None:
        """Stop polling and taking new leases; in-flight jobs get the drain window."""
        if self._stop_requested_at is None:
            self._stop_requested_at = time.monotonic()
            # The drain window starts now, even if the poll loop is inside a long poll.
            timer = threading.Timer(self.drain_s, self._abort.set)
            timer.daemon = True
            timer.start()
        self._stopping.set()

    @property
    def stopping(self) -> bool:
        return self._stopping.is_set()

    def install_signal_handlers(self) -> None:
        def _on_signal(signum: int, _frame: FrameType | None) -> None:
            log.info("signal=%d received; draining", signum)
            self.request_stop()

        signal.signal(signal.SIGTERM, _on_signal)
        signal.signal(signal.SIGINT, _on_signal)

    def run(self, *, until_idle: bool = False) -> None:
        """Poll until stopped. `until_idle` returns once a poll is empty and nothing runs."""
        try:
            while not self._stopping.is_set():
                running = self._running()
                free = self.max_inflight - len(running)
                if free <= 0:
                    wait(running, timeout=1.0, return_when=FIRST_COMPLETED)
                    continue
                messages = self._receive(free)
                if self._stopping.is_set():
                    self._release_unstarted(messages)
                    break
                for message in messages:
                    self._submit(message)
                if until_idle and not messages and not self._running():
                    break
        finally:
            self._drain()

    # ---- internals -----------------------------------------------------------------

    def _running(self) -> set[Future[None]]:
        with self._inflight_lock:
            return set(self._inflight)

    def _receive(self, n: int) -> list[MessageTypeDef]:
        try:
            resp = self._sqs.receive_message(
                QueueUrl=self.queue_url,
                MaxNumberOfMessages=min(10, n),
                WaitTimeSeconds=self.poll_wait_s,
                VisibilityTimeout=self.visibility_timeout_s,
                MessageSystemAttributeNames=["ApproximateReceiveCount"],
            )
        except Exception as exc:
            log.warning("receive failed code=%s", classify(exc)[1])
            self._stopping.wait(1.0)
            return []
        messages = resp.get("Messages", [])
        with self.stats.lock:
            self.stats.received += len(messages)
        return messages

    def _submit(self, message: MessageTypeDef) -> None:
        future = self._pool.submit(self._process, message)
        with self._inflight_lock:
            self._inflight.add(future)
        future.add_done_callback(self._on_done)

    def _on_done(self, future: Future[None]) -> None:
        with self._inflight_lock:
            self._inflight.discard(future)
        exc = future.exception()
        if exc is not None:
            # A crash (or a simulated kill) leaves the message unacked and the lease to expire.
            with self.stats.lock:
                self.stats.crashed += 1
            log.error("handler crashed code=%s", classify(exc)[1])

    def _release_unstarted(self, messages: list[MessageTypeDef]) -> None:
        for message in messages:
            self._change_visibility(message, 0)
            with self.stats.lock:
                self.stats.released_on_stop += 1

    def _process(self, message: MessageTypeDef) -> None:
        with self.stats.lock:
            self.stats.inflight += 1
            self.stats.peak_inflight = max(self.stats.peak_inflight, self.stats.inflight)
        try:
            self._dispatch(message)
        finally:
            with self.stats.lock:
                self.stats.inflight -= 1

    def _dispatch(self, message: MessageTypeDef) -> None:
        job_id = decode_message(message.get("Body", ""))
        if job_id is None:
            self._route_malformed(message)
            return
        attributes = message.get("Attributes", {})
        ctx = DeliveryContext(
            receive_count=int(attributes.get("ApproximateReceiveCount", "1")),
            abort=self._abort,
            heartbeat=lambda: self._change_visibility(message, self.visibility_timeout_s),
        )
        try:
            disposition = self._handler(job_id, ctx)
        except Exception as exc:
            log.error("job=%s handler error code=%s", job_id, classify(exc)[1])
            disposition = Disposition(Action.ABANDON)
        self._apply(message, disposition)

    def _apply(self, message: MessageTypeDef, disposition: Disposition) -> None:
        if disposition.action is Action.ACK:
            try:
                self._sqs.delete_message(
                    QueueUrl=self.queue_url, ReceiptHandle=message["ReceiptHandle"]
                )
            except Exception as exc:
                # Job is terminal, so the redelivered copy will be acked then.
                log.warning("ack failed code=%s", classify(exc)[1])
            counter = "acked"
        elif disposition.action is Action.RETRY:
            self._change_visibility(message, disposition.delay_s)
            counter = "retried"
        else:
            counter = "abandoned"
        with self.stats.lock:
            setattr(self.stats, counter, getattr(self.stats, counter) + 1)

    def _route_malformed(self, message: MessageTypeDef) -> None:
        """No job to fail, so park it in the DLQ directly instead of cycling it."""
        with self.stats.lock:
            self.stats.malformed += 1
        log.warning("malformed message; routing to DLQ")
        if self.dlq_url is None:
            return  # SQS redrive moves it after maxReceiveCount.
        try:
            self._sqs.send_message(QueueUrl=self.dlq_url, MessageBody=message.get("Body", ""))
            self._sqs.delete_message(
                QueueUrl=self.queue_url, ReceiptHandle=message["ReceiptHandle"]
            )
        except Exception as exc:
            log.warning("DLQ routing failed code=%s", classify(exc)[1])

    def _change_visibility(self, message: MessageTypeDef, seconds: int) -> None:
        try:
            self._sqs.change_message_visibility(
                QueueUrl=self.queue_url,
                ReceiptHandle=message["ReceiptHandle"],
                VisibilityTimeout=seconds,
            )
        except Exception as exc:
            log.warning("visibility change failed code=%s", classify(exc)[1])

    def _drain(self) -> None:
        started = self._stop_requested_at or time.monotonic()
        remaining = max(0.0, self.drain_s - (time.monotonic() - started))
        pending = self._running()
        if pending:
            log.info("draining %d in-flight jobs for up to %.0fs", len(pending), remaining)
            _, pending = wait(pending, timeout=remaining)
        if pending:
            # Jobs release their lease at the next checkpoint and become visible again.
            self._abort.set()
            _, pending = wait(pending, timeout=self.abort_grace_s)
        self._pool.shutdown(wait=not pending, cancel_futures=True)
