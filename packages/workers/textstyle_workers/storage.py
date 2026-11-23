"""S3 blobs: uploaded corpora in, reports out (outline 13.2)."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import TYPE_CHECKING

from botocore.exceptions import ClientError
from textstyle_core.schemas import REPORT_SCHEMA_VERSION, ComparisonReport, Corpus

from .errors import PermanentError, classify

if TYPE_CHECKING:
    from mypy_boto3_s3.client import S3Client

log = logging.getLogger(__name__)

INCOMING_PREFIX = "incoming/"
REPORTS_PREFIX = "reports/"
# S3 returns 412 when If-None-Match: * finds an existing object; 409 on a concurrent write.
_ALREADY_EXISTS = frozenset({"PreconditionFailed", "ConditionalRequestConflict"})


def report_key(owner_id: str, job_id: str) -> str:
    """Deterministic per job and report schema version, never random per attempt (12.7)."""
    return f"{REPORTS_PREFIX}{owner_id}/{job_id}/report-v{REPORT_SCHEMA_VERSION}.json"


class BlobStore:
    def __init__(self, client: S3Client, bucket: str, *, max_input_bytes: int = 5_000_000) -> None:
        self._s3 = client
        self.bucket = bucket
        self.max_input_bytes = max_input_bytes

    def put_corpus(self, key: str, corpus: Corpus) -> None:
        self._s3.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=corpus.model_dump_json().encode(),
            ContentType="application/json",
        )

    def load_corpus(self, key: str) -> Corpus:
        resp = self._s3.get_object(Bucket=self.bucket, Key=key)
        if int(resp.get("ContentLength", 0)) > self.max_input_bytes:
            resp["Body"].close()
            raise PermanentError("input_too_large")
        body = resp["Body"].read(self.max_input_bytes + 1)
        if len(body) > self.max_input_bytes:
            raise PermanentError("input_too_large")
        return Corpus.model_validate_json(body)

    def put_report_once(self, key: str, report: ComparisonReport) -> bool:
        """Write the report only if absent. Returns False if an earlier attempt wrote it.

        First writer wins, so a retried or stale attempt can never replace a verdict.
        """
        try:
            self._s3.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=report.model_dump_json().encode(),
                ContentType="application/json",
                IfNoneMatch="*",
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in _ALREADY_EXISTS:
                return False
            raise
        return True

    def load_report(self, key: str) -> ComparisonReport:
        body = self._s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        return ComparisonReport.model_validate_json(body)

    def delete_inputs(self, keys: Iterable[str]) -> bool:
        """Best-effort cleanup; the bucket lifecycle rule is the backstop. True if all gone."""
        ok = True
        for key in keys:
            try:
                self._s3.delete_object(Bucket=self.bucket, Key=key)
            except ClientError as exc:
                ok = False
                log.warning("input cleanup failed code=%s", classify(exc)[1])
        return ok
