"""Worker entry point: `python -m textstyle_workers` (ECS worker container command).

Uses the sleeping mock scorer until a real Scorer is wired in. boto3 honours
AWS_ENDPOINT_URL, so the same entry point runs against LocalStack.
"""

from __future__ import annotations

import logging
import socket
import uuid

import boto3

from .config import WorkerConfig
from .consumer import SqsConsumer
from .jobs import JobStore
from .mock_scorer import SleepingMockScorer
from .processor import JobProcessor
from .storage import BlobStore


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    cfg = WorkerConfig.from_env()
    worker_id = f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}"
    processor = JobProcessor(
        JobStore(boto3.client("dynamodb"), cfg.table_name, lease_seconds=cfg.lease_seconds),
        BlobStore(boto3.client("s3"), cfg.bucket_name),
        SleepingMockScorer(cfg.mock_scorer_delay_s),
        worker_id=worker_id,
        max_receive_count=cfg.max_receive_count,
    )
    consumer = SqsConsumer(
        boto3.client("sqs"),
        cfg.queue_url,
        processor.handle,
        max_inflight=cfg.max_inflight,
        visibility_timeout_s=cfg.visibility_timeout_s,
        drain_s=cfg.drain_s,
        abort_grace_s=cfg.abort_grace_s,
        dlq_url=cfg.dlq_url,
    )
    consumer.install_signal_handlers()
    consumer.run()


if __name__ == "__main__":
    main()
