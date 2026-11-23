"""Worker settings from environment variables (set by the ECS task definition)."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class WorkerConfig:
    queue_url: str
    dlq_url: str | None
    table_name: str
    bucket_name: str
    max_inflight: int = 2
    max_receive_count: int = 5
    visibility_timeout_s: int = 300
    lease_seconds: int = 240
    drain_s: float = 90.0
    abort_grace_s: float = 15.0
    mock_scorer_delay_s: float = 0.5

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> WorkerConfig:
        cfg = cls(
            queue_url=env["QUEUE_URL"],
            dlq_url=env.get("DLQ_URL") or None,
            table_name=env["TABLE_NAME"],
            bucket_name=env["BUCKET_NAME"],
            max_inflight=int(env.get("MAX_INFLIGHT", cls.max_inflight)),
            max_receive_count=int(env.get("MAX_RECEIVE_COUNT", cls.max_receive_count)),
            visibility_timeout_s=int(env.get("VISIBILITY_TIMEOUT_S", cls.visibility_timeout_s)),
            lease_seconds=int(env.get("LEASE_SECONDS", cls.lease_seconds)),
            drain_s=float(env.get("DRAIN_S", cls.drain_s)),
            abort_grace_s=float(env.get("ABORT_GRACE_S", cls.abort_grace_s)),
            mock_scorer_delay_s=float(env.get("MOCK_SCORER_DELAY_S", cls.mock_scorer_delay_s)),
        )
        if cfg.lease_seconds >= cfg.visibility_timeout_s:
            raise ValueError("LEASE_SECONDS must be < VISIBILITY_TIMEOUT_S")
        if cfg.max_inflight < 1:
            raise ValueError("MAX_INFLIGHT must be >= 1")
        return cfg
