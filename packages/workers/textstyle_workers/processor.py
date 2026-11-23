"""One job attempt end to end (outline 14.1), returning what to do with the SQS message.

Order is: lease -> stages -> report write (first writer wins) -> fenced terminal
transition -> ack. The message is only acked after the durable terminal write.
"""

from __future__ import annotations

import logging
import random
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum

from textstyle_core.schemas import ComparisonReport, ComponentScore, Corpus, QualityReport, Scorer

from .errors import (
    DrainInterruptError,
    FailureClass,
    JobNotFoundError,
    JobTerminalError,
    LeaseHeldError,
    StaleLeaseError,
    classify,
)
from .jobs import Job, JobStore, Lease
from .states import JobStatus
from .storage import BlobStore, report_key

log = logging.getLogger(__name__)

PIPELINE_LIMITATION = "No decision policy is wired into the worker yet (task W3-A)."


class Action(StrEnum):
    ACK = "ACK"  # delete the message: the job is terminal (or gone)
    RETRY = "RETRY"  # set visibility to `delay_s` and let SQS redeliver
    ABANDON = "ABANDON"  # touch nothing: another attempt owns the job


@dataclass(frozen=True)
class Disposition:
    action: Action
    delay_s: int = 0


@dataclass
class DeliveryContext:
    receive_count: int
    abort: threading.Event = field(default_factory=threading.Event)
    heartbeat: Callable[[], None] = lambda: None


def backoff_seconds(
    receive_count: int, *, base_s: float, cap_s: float, rng: random.Random | None = None
) -> int:
    """Bounded exponential backoff with full jitter, as an SQS visibility delay."""
    ceiling = min(cap_s, base_s * 2 ** max(receive_count - 1, 0))
    return int((rng or random).uniform(0, ceiling))


def quality_of(corpus: Corpus, min_messages: int) -> QualityReport:
    eligible = [m for m in corpus.messages if m.text.strip()]
    return QualityReport(
        eligible_messages=len(eligible),
        total_tokens=sum(len(m.text.split()) for m in eligible),
        n_windows=0,
        sufficient=len(eligible) >= min_messages,
    )


def build_report(
    quality_a: QualityReport, quality_b: QualityReport, components: list[ComponentScore]
) -> ComparisonReport:
    sufficient = quality_a.sufficient and quality_b.sufficient
    return ComparisonReport(
        decision="INCONCLUSIVE",
        abstention_reason="decision_policy_unavailable" if sufficient else "insufficient_input",
        components=components,
        quality_a=quality_a,
        quality_b=quality_b,
        model_versions={c.name: c.version for c in components},
        limitations=[PIPELINE_LIMITATION],
    )


class JobProcessor:
    def __init__(
        self,
        jobs: JobStore,
        blobs: BlobStore,
        scorer: Scorer,
        *,
        worker_id: str,
        max_receive_count: int,
        min_messages: int = 1,
        backoff_base_s: float = 5.0,
        backoff_cap_s: float = 300.0,
        min_retry_delay_s: int = 1,
        checkpoint: Callable[[str], None] | None = None,
    ) -> None:
        self.jobs = jobs
        self.blobs = blobs
        self.scorer = scorer
        self.worker_id = worker_id
        self.max_receive_count = max_receive_count
        self.min_messages = min_messages
        self.backoff_base_s = backoff_base_s
        self.backoff_cap_s = backoff_cap_s
        # Floor so a redelivered duplicate does not spin through its receive budget.
        self.min_retry_delay_s = min_retry_delay_s
        # Fault-injection seam for tests (outline 14.6): called with a stage name.
        self._checkpoint_hook = checkpoint

    def handle(self, job_id: str, ctx: DeliveryContext) -> Disposition:
        try:
            job, lease = self.jobs.acquire_lease(job_id, self.worker_id)
        except (JobNotFoundError, JobTerminalError):
            log.info("job=%s already finished or gone; ack", job_id)
            return Disposition(Action.ACK)
        except LeaseHeldError as exc:
            log.info("job=%s not leasable code=%s", job_id, exc.code)
            return self._retry(ctx)
        except Exception as exc:
            log.warning("job=%s lease error code=%s", job_id, classify(exc)[1])
            return self._retry(ctx)

        try:
            return self._run(job, lease, ctx)
        except DrainInterruptError:
            log.info("job=%s drain interrupt; releasing attempt=%d", job_id, lease.token)
            return self._release(lease, Disposition(Action.RETRY, 0))
        except StaleLeaseError:
            log.warning("job=%s stale fencing token=%d; abandoning", job_id, lease.token)
            return Disposition(Action.ABANDON)
        except (JobTerminalError, JobNotFoundError):
            return Disposition(Action.ACK)
        except Exception as exc:
            failure, code = classify(exc)
            log.warning("job=%s stage failure class=%s code=%s", job_id, failure, code)
            if failure is FailureClass.PERMANENT:
                return self._fail(job, lease, JobStatus.FAILED_PERMANENT, failure, code)
            if ctx.receive_count >= self.max_receive_count:
                # Mark the job visibly failed, then let SQS move the message to the DLQ.
                self._fail(job, lease, JobStatus.FAILED_RETRY_EXHAUSTED, failure, code)
                return Disposition(Action.RETRY, 0)
            return self._release(lease, self._retry(ctx))

    # ---- helpers -------------------------------------------------------------------

    def _retry(self, ctx: DeliveryContext) -> Disposition:
        delay = backoff_seconds(
            ctx.receive_count, base_s=self.backoff_base_s, cap_s=self.backoff_cap_s
        )
        return Disposition(Action.RETRY, max(self.min_retry_delay_s, delay))

    def _release(self, lease: Lease, disposition: Disposition) -> Disposition:
        try:
            self.jobs.release(lease)
        except StaleLeaseError:
            return Disposition(Action.ABANDON)
        except JobTerminalError:
            return Disposition(Action.ACK)
        except Exception as exc:
            # Lease simply expires; redelivery takes it over.
            log.warning("job=%s release failed code=%s", lease.job_id, classify(exc)[1])
        return disposition

    def _fail(
        self,
        job: Job,
        lease: Lease,
        target: JobStatus,
        failure: FailureClass | None,
        code: str | None,
    ) -> Disposition:
        self.jobs.finish_failed(
            lease, target, failure_class=failure.value if failure else None, error_code=code
        )
        self._cleanup(job)
        log.info("job=%s terminal=%s", job.job_id, target)
        return Disposition(Action.ACK)

    def _cleanup(self, job: Job) -> None:
        self.blobs.delete_inputs([job.upload_a_key, job.upload_b_key])

    def _checkpoint(self, name: str, ctx: DeliveryContext) -> None:
        if self._checkpoint_hook is not None:
            self._checkpoint_hook(name)
        if ctx.abort.is_set():
            raise DrainInterruptError(name)
        ctx.heartbeat()

    def _step(self, job: Job, lease: Lease, target: JobStatus, ctx: DeliveryContext) -> Job:
        """Fenced transition, then honour cancellation / expiry at the stage boundary."""
        self._checkpoint(f"before_{target.value.lower()}", ctx)
        job = self.jobs.transition(lease, job.status, target)
        self._check_cancel_or_expiry(job, lease)
        return job

    def _check_cancel_or_expiry(self, job: Job, lease: Lease) -> None:
        if job.cancel_requested:
            self._fail(job, lease, JobStatus.CANCELLED, None, None)
            raise JobTerminalError(JobStatus.CANCELLED.value)
        if job.expires_at and job.expires_at <= self.jobs.now():
            self._fail(job, lease, JobStatus.EXPIRED, None, None)
            raise JobTerminalError(JobStatus.EXPIRED.value)

    def _run(self, job: Job, lease: Lease, ctx: DeliveryContext) -> Disposition:
        self._check_cancel_or_expiry(job, lease)

        # VALIDATING: load + schema-validate inputs.
        corpus_a = self.blobs.load_corpus(job.upload_a_key)
        corpus_b = self.blobs.load_corpus(job.upload_b_key)

        job = self._step(job, lease, JobStatus.PREPROCESSING, ctx)
        quality_a = quality_of(corpus_a, self.min_messages)
        quality_b = quality_of(corpus_b, self.min_messages)
        components: list[ComponentScore] = []

        if quality_a.sufficient and quality_b.sufficient:
            job = self._step(job, lease, JobStatus.ENCODING, ctx)
            components.append(self.scorer.score(corpus_a, corpus_b))
            self._checkpoint("after_encoding", ctx)
            job = self._step(job, lease, JobStatus.SCORING, ctx)
            final = JobStatus.COMPLETED
        else:
            final = JobStatus.INCONCLUSIVE

        report = build_report(quality_a, quality_b, components)
        job = self._step(job, lease, JobStatus.REPORTING, ctx)
        key = report_key(job.owner_id, job.job_id)
        if not self.blobs.put_report_once(key, report):
            log.info("job=%s report already written by an earlier attempt", job.job_id)
        self._checkpoint("after_report_write", ctx)

        self.jobs.transition(lease, JobStatus.REPORTING, final, result_key=key)
        self._cleanup(job)
        log.info("job=%s terminal=%s attempt=%d", job.job_id, final, lease.token)
        if self._checkpoint_hook is not None:
            self._checkpoint_hook("before_ack")
        return Disposition(Action.ACK)
