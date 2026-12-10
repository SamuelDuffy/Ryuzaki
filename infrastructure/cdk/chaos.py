"""W4-C chaos run: failure scenarios against the deployed pipeline (or LocalStack).

    uv run python infrastructure/cdk/chaos.py --stack Ryuzaki            # real AWS, after deploy.sh
    uv run python infrastructure/cdk/chaos.py --local http://127.0.0.1:4566   # LocalStack rehearsal

AWS mode drives the real worker service: it scales ECS to 1 or 0 and stops tasks (ECS sends
SIGTERM, then SIGKILL after the 120 s stop timeout). Local mode runs the same worker entry
point (`python -m textstyle_workers`) as a subprocess, so it can also SIGKILL it.
Every corpus is synthetic. Results record only statuses and codes, never text, and go to
artifacts/aws_trial/<mode>-<utc>/results.json. The worker service is left at 0 tasks.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlparse

import boto3
from botocore.exceptions import ClientError
from textstyle_core.schemas import Corpus
from textstyle_workers.consumer import encode_message
from textstyle_workers.jobs import Job, JobStore
from textstyle_workers.states import IN_PROGRESS, TERMINAL, JobStatus
from textstyle_workers.storage import BlobStore, report_key
from textstyle_workers.submit import submit_job

ROOT = Path(__file__).resolve().parents[2]
OWNER = "chaos"
DONE_OK = {JobStatus.COMPLETED, JobStatus.INCONCLUSIVE}


def synthetic_corpus(slot: str, n: int = 12) -> Corpus:
    return Corpus.model_validate(
        {
            "corpus_id": f"chaos-{slot}",
            "author_slot": slot,
            "source_dataset": "synthetic",
            "messages": [
                {
                    "message_id": f"{slot}{i}",
                    "author_id": f"persona-{slot}",
                    "platform": "synthetic",
                    "text": f"synthetic chaos message {i}",
                }
                for i in range(n)
            ],
        }
    )


class Workers(Protocol):
    can_hard_kill: bool

    def start(self) -> None: ...
    def stop(self) -> None: ...  # graceful: SIGTERM, wait for exit
    def kill(self) -> None: ...  # hard: SIGKILL (local only)


@dataclass
class Resources:
    bucket: str
    table: str
    queue_url: str
    dlq_url: str
    alarm: str | None = None


class LocalWorkers:
    """The real worker entry point as a subprocess, with short timings for a quick rehearsal."""

    can_hard_kill = True

    def __init__(self, endpoint: str, res: Resources, delay_s: float) -> None:
        self.env = {
            **os.environ,
            "AWS_ENDPOINT_URL": endpoint,
            "QUEUE_URL": res.queue_url,
            "DLQ_URL": res.dlq_url,
            "TABLE_NAME": res.table,
            "BUCKET_NAME": res.bucket,
            "MAX_RECEIVE_COUNT": "3",
            "VISIBILITY_TIMEOUT_S": "15",
            "LEASE_SECONDS": "10",
            "DRAIN_S": "30",
            "ABORT_GRACE_S": "5",
            "MOCK_SCORER_DELAY_S": str(delay_s),
        }
        self.proc: subprocess.Popen[bytes] | None = None

    def start(self) -> None:
        if self.proc is None or self.proc.poll() is not None:
            self.proc = subprocess.Popen(
                [sys.executable, "-m", "textstyle_workers"],
                env=self.env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            self.proc.wait(timeout=60)

    def kill(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=10)


class EcsWorkers:
    can_hard_kill = False  # ECS only offers stop (SIGTERM, then SIGKILL after stopTimeout)

    def __init__(self, ecs: Any, cluster: str, service: str) -> None:
        self.ecs, self.cluster, self.service = ecs, cluster, service

    def _tasks(self, status: str) -> list[str]:
        arns: list[str] = self.ecs.list_tasks(
            cluster=self.cluster, serviceName=self.service, desiredStatus=status
        )["taskArns"]
        return arns

    def start(self) -> None:
        self.ecs.update_service(cluster=self.cluster, service=self.service, desiredCount=1)
        wait_for(lambda: self._running(), timeout_s=600, what="worker task RUNNING")

    def _running(self) -> bool:
        arns = self._tasks("RUNNING")
        if not arns:
            return False
        tasks = self.ecs.describe_tasks(cluster=self.cluster, tasks=arns)["tasks"]
        return any(t.get("lastStatus") == "RUNNING" for t in tasks)

    def stop(self) -> None:
        self.ecs.update_service(cluster=self.cluster, service=self.service, desiredCount=0)
        for arn in self._tasks("RUNNING"):
            self.ecs.stop_task(cluster=self.cluster, task=arn, reason="chaos: graceful stop")
        wait_for(lambda: not self._tasks("RUNNING"), timeout_s=300, what="worker tasks stopped")

    def kill(self) -> None:
        raise NotImplementedError


def wait_for(cond: Callable[[], bool], *, timeout_s: float, what: str, every_s: float = 2) -> None:
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if cond():
            return
        time.sleep(every_s)
    raise TimeoutError(f"timed out waiting for {what}")


@dataclass
class Outcome:
    scenario: str
    passed: bool
    duration_s: float
    detail: dict[str, Any] = field(default_factory=dict)


class Chaos:
    def __init__(self, clients: dict[str, Any], res: Resources, workers: Workers) -> None:
        self.s3, self.sqs, self.cw = clients["s3"], clients["sqs"], clients.get("cloudwatch")
        self.res, self.workers = res, workers
        self.jobs = JobStore(clients["dynamodb"], res.table)
        self.blobs = BlobStore(self.s3, res.bucket)

    # ---- helpers -------------------------------------------------------------------
    def submit(self) -> tuple[str, str, str]:
        upload = uuid.uuid4().hex
        a, b = f"incoming/{OWNER}/{upload}/A", f"incoming/{OWNER}/{upload}/B"
        self.blobs.put_corpus(a, synthetic_corpus("A"))
        self.blobs.put_corpus(b, synthetic_corpus("B"))
        job_id = submit_job(
            self.jobs,
            self.sqs,
            self.res.queue_url,
            owner_id=OWNER,
            idempotency_key=upload,
            upload_a_key=a,
            upload_b_key=b,
            ttl_seconds=3600,
        )
        return job_id, a, b

    def job(self, job_id: str) -> Job:
        job = self.jobs.get(job_id)
        assert job is not None
        return job

    def wait_terminal(self, job_id: str, timeout_s: float = 600) -> Job:
        wait_for(lambda: self.job(job_id).status in TERMINAL, timeout_s=timeout_s, what="terminal")
        return self.job(job_id)

    def exists(self, key: str) -> bool:
        try:
            self.s3.head_object(Bucket=self.res.bucket, Key=key)
        except ClientError:
            return False
        return True

    def report_count(self, job_id: str) -> int:
        prefix = report_key(OWNER, job_id).rsplit("/", 1)[0] + "/"
        resp = self.s3.list_objects_v2(Bucket=self.res.bucket, Prefix=prefix)
        return int(resp.get("KeyCount", 0))

    def depth(self, url: str) -> int:
        attrs = self.sqs.get_queue_attributes(
            QueueUrl=url,
            AttributeNames=["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"],
        )["Attributes"]
        return int(attrs["ApproximateNumberOfMessages"]) + int(
            attrs["ApproximateNumberOfMessagesNotVisible"]
        )

    def summary(self, job: Job, a: str, b: str) -> dict[str, Any]:
        return {
            "status": str(job.status),
            "attempt": job.attempt,
            "error_code": job.error_code,
            "reports": self.report_count(job.job_id),
            "inputs_left": int(self.exists(a)) + int(self.exists(b)),
        }

    # ---- scenarios -----------------------------------------------------------------
    def happy_path(self) -> tuple[bool, dict[str, Any]]:
        self.workers.start()
        job_id, a, b = self.submit()
        d = self.summary(self.wait_terminal(job_id), a, b)
        return d["status"] in DONE_OK and d["reports"] == 1 and d["inputs_left"] == 0, d

    def duplicate_messages(self) -> tuple[bool, dict[str, Any]]:
        self.workers.start()
        job_id, a, b = self.submit()
        for _ in range(2):
            self.sqs.send_message(QueueUrl=self.res.queue_url, MessageBody=encode_message(job_id))
        first = self.wait_terminal(job_id)
        wait_for(lambda: self.depth(self.res.queue_url) == 0, timeout_s=300, what="queue drained")
        d = self.summary(self.job(job_id), a, b)
        d["status_unchanged"] = d["status"] == str(first.status)
        ok = d["status"] in DONE_OK and d["reports"] == 1 and d["status_unchanged"]
        return ok and d["inputs_left"] == 0, d

    def input_deleted_while_queued(self) -> tuple[bool, dict[str, Any]]:
        self.workers.stop()
        job_id, a, b = self.submit()
        self.s3.delete_object(Bucket=self.res.bucket, Key=b)
        self.workers.start()
        d = self.summary(self.wait_terminal(job_id), a, b)
        ok = d["status"] == JobStatus.FAILED_PERMANENT and d["error_code"] == "input_missing"
        return ok and d["reports"] == 0 and d["inputs_left"] == 0, d

    def sigterm_drain(self) -> tuple[bool, dict[str, Any]]:
        """A graceful stop mid-job: the job finishes inside the drain window, exactly once."""
        self.workers.start()
        job_id, a, b = self.submit()
        wait_for(lambda: self.job(job_id).status in IN_PROGRESS, timeout_s=300, what="in progress")
        self.workers.stop()
        self.workers.start()  # in case the drain released it instead: redelivery finishes it
        d = self.summary(self.wait_terminal(job_id), a, b)
        return d["status"] in DONE_OK and d["reports"] == 1 and d["inputs_left"] == 0, d

    def hard_kill_redelivery(self) -> tuple[bool, dict[str, Any]]:
        """SIGKILL mid-job: nothing acks, the lease expires, a new attempt takes over."""
        self.workers.start()
        job_id, a, b = self.submit()
        wait_for(lambda: self.job(job_id).status in IN_PROGRESS, timeout_s=300, what="in progress")
        self.workers.kill()
        self.workers.start()
        d = self.summary(self.wait_terminal(job_id), a, b)
        ok = d["status"] in DONE_OK and d["reports"] == 1 and d["attempt"] >= 2
        return ok and d["inputs_left"] == 0, d

    def garbage_to_dlq(self, wait_alarm: bool) -> tuple[bool, dict[str, Any]]:
        self.workers.start()
        before = self.depth(self.res.dlq_url)
        self.sqs.send_message(QueueUrl=self.res.queue_url, MessageBody="not a job message")
        wait_for(lambda: self.depth(self.res.dlq_url) > before, timeout_s=300, what="DLQ")
        d: dict[str, Any] = {"dlq_depth": self.depth(self.res.dlq_url)}
        ok = True
        cw, alarm = self.cw, self.res.alarm
        if wait_alarm and cw is not None and alarm:

            def alarm_state() -> str:
                alarms = cw.describe_alarms(AlarmNames=[alarm])["MetricAlarms"]
                return str(alarms[0]["StateValue"])

            try:
                wait_for(lambda: alarm_state() == "ALARM", timeout_s=900, what="alarm", every_s=15)
            except TimeoutError:
                ok = False
            d["alarm_state"] = alarm_state()
        return ok, d

    def run(self, names: list[str], wait_alarm: bool) -> list[Outcome]:
        table: dict[str, Callable[[], tuple[bool, dict[str, Any]]]] = {
            "happy_path": self.happy_path,
            "duplicate_messages": self.duplicate_messages,
            "input_deleted_while_queued": self.input_deleted_while_queued,
            "sigterm_drain": self.sigterm_drain,
            "hard_kill_redelivery": self.hard_kill_redelivery,
            "garbage_to_dlq": lambda: self.garbage_to_dlq(wait_alarm),
        }
        out: list[Outcome] = []
        try:
            for name in names:
                if name == "hard_kill_redelivery" and not self.workers.can_hard_kill:
                    continue
                t0 = time.monotonic()
                try:
                    passed, detail = table[name]()
                except Exception as exc:  # record the type only and keep going
                    passed, detail = False, {"error": type(exc).__name__}
                out.append(Outcome(name, passed, round(time.monotonic() - t0, 1), detail))
                print(f"{'PASS' if passed else 'FAIL'}  {name}  {detail}", flush=True)
        finally:
            self.workers.stop()
        return out


SCENARIOS = [
    "happy_path",
    "duplicate_messages",
    "input_deleted_while_queued",
    "sigterm_drain",
    "hard_kill_redelivery",
    "garbage_to_dlq",
]


def local_setup(endpoint: str) -> tuple[dict[str, Any], Resources]:
    host = urlparse(endpoint).hostname
    if host not in {"localhost", "127.0.0.1"}:
        raise SystemExit("--local must point at a local endpoint")
    os.environ.update(
        AWS_ACCESS_KEY_ID="test", AWS_SECRET_ACCESS_KEY="test", AWS_DEFAULT_REGION="us-east-1"
    )
    os.environ.pop("AWS_PROFILE", None)
    factory: Any = boto3.client
    clients: dict[str, Any] = {
        n: factory(n, endpoint_url=endpoint, region_name="us-east-1")
        for n in ("s3", "sqs", "dynamodb")
    }
    tag = uuid.uuid4().hex[:8]
    bucket, table = f"chaos-{tag}", f"chaos-{tag}"
    clients["s3"].create_bucket(Bucket=bucket)
    clients["dynamodb"].create_table(
        TableName=table,
        KeySchema=[{"AttributeName": "job_id", "KeyType": "HASH"}],
        AttributeDefinitions=[{"AttributeName": "job_id", "AttributeType": "S"}],
        BillingMode="PAY_PER_REQUEST",
    )
    clients["dynamodb"].get_waiter("table_exists").wait(TableName=table)
    dlq_url = clients["sqs"].create_queue(QueueName=f"chaos-dlq-{tag}")["QueueUrl"]
    dlq_arn = clients["sqs"].get_queue_attributes(QueueUrl=dlq_url, AttributeNames=["QueueArn"])[
        "Attributes"
    ]["QueueArn"]
    queue_url = clients["sqs"].create_queue(
        QueueName=f"chaos-q-{tag}",
        Attributes={
            "VisibilityTimeout": "15",
            "RedrivePolicy": json.dumps({"deadLetterTargetArn": dlq_arn, "maxReceiveCount": "3"}),
        },
    )["QueueUrl"]
    return clients, Resources(bucket, table, queue_url, dlq_url)


def stack_setup(stack: str) -> tuple[dict[str, Any], Resources, EcsWorkers]:
    cfn: Any = boto3.client("cloudformation")
    outputs = {
        o["OutputKey"]: o["OutputValue"]
        for o in cfn.describe_stacks(StackName=stack)["Stacks"][0].get("Outputs", [])
    }
    factory: Any = boto3.client
    clients: dict[str, Any] = {
        n: factory(n) for n in ("s3", "sqs", "dynamodb", "cloudwatch", "ecs")
    }
    res = Resources(
        outputs["BucketName"],
        outputs["TableName"],
        outputs["QueueUrl"],
        outputs["DlqUrl"],
        outputs.get("DlqAlarmName"),
    )
    workers = EcsWorkers(clients["ecs"], outputs["ClusterName"], outputs["WorkerServiceName"])
    return clients, res, workers


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--stack", help="deployed CloudFormation stack name (real AWS)")
    mode.add_argument(
        "--local", metavar="URL", help="LocalStack endpoint, e.g. http://127.0.0.1:4566"
    )
    ap.add_argument("--only", nargs="*", choices=SCENARIOS, help="run only these scenarios")
    ap.add_argument("--no-wait-alarm", action="store_true", help="skip waiting for the DLQ alarm")
    args = ap.parse_args()

    workers: Workers
    if args.local:
        clients, res = local_setup(args.local)
        workers = LocalWorkers(args.local, res, delay_s=5)
        label = "local"
    else:
        clients, res, workers = stack_setup(args.stack)
        label = f"aws-{boto3.session.Session().region_name}"

    started = datetime.now(UTC)
    outcomes = Chaos(clients, res, workers).run(
        args.only or SCENARIOS, wait_alarm=not args.no_wait_alarm and not args.local
    )
    out_dir = ROOT / "artifacts" / "aws_trial" / f"{label}-{started:%Y%m%dT%H%M%SZ}"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(
        json.dumps(
            {
                "mode": label,
                "stack": args.stack,
                "started_utc": started.isoformat(),
                "corpora": "synthetic only",
                "passed": sum(o.passed for o in outcomes),
                "total": len(outcomes),
                "scenarios": [asdict(o) for o in outcomes],
            },
            indent=2,
        )
        + "\n"
    )
    print(f"{sum(o.passed for o in outcomes)}/{len(outcomes)} passed -> {out_dir}")
    sys.exit(0 if all(o.passed for o in outcomes) else 1)


if __name__ == "__main__":
    main()
