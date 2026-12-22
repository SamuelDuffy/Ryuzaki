"""Approved job specs (LE04 automation, competitor gap 9): a scoped processing request that a lab
manager approves before a local runner may execute it.

- `JobScope` is the scoped request: the case, the examination request it serves, the job kind
  and its declared sources (each a file name, its size and SHA-256). `JobScope.digest()` is the
  SHA-256 of its canonical JSON. An approval names that digest, so it binds exactly this scope.
- `JobApproval` records the approving role label and the scope digest it approved.
- `JobInvalidation` ends the spec and any approval of it: the sources observed by the runner (or
  the bytes received by intake) no longer match the declared ones. It is terminal; a changed
  source needs a new spec and a new approval.
- `JobExecution` is the single execution of an approved spec: its idempotency key, the intake
  batch that receives the sources and the lab processing run that wraps it. A second call with
  the same key resumes this execution; a different key is refused. That is what makes retry and
  resume produce one committed output.

Role labels are recorded, not authenticated (single-user tool; multi-tenant auth is out of
scope, CLAUDE.md). Source names are the examiner's file names: kept in the case's lab folder
like `client_name` in an intake batch, never written to the audit trail or the logs.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from .evidence import EVIDENCE_CASE_ID_PATTERN, SHA256_PATTERN, _Frozen
from .lab import LAB_REQUEST_ID_PATTERN, PROCESSING_RUN_ID_PATTERN, RoleLabel

JOB_SPEC_SCHEMA_VERSION: Literal["job-spec-v1"] = "job-spec-v1"
JOB_SPEC_ID_PATTERN = r"^J[1-9][0-9]{0,3}$"
IDEMPOTENCY_KEY_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$"
INTAKE_BATCH_ID_PATTERN = r"^[0-9a-f]{16}$"
# A flat file name: no path separator, no control character, not "." or "..".
SOURCE_NAME_PATTERN = r"^[^/\\\x00-\x1f\x7f]{1,255}$"
JOB_SOURCES_MAX = 100
JOB_SPECS_PER_CASE_MAX = 500

JobKind = Literal["intake_files"]
ApprovalState = Literal["awaiting_approval", "approved", "invalidated"]
InvalidationReason = Literal["source_changed", "source_missing", "received_bytes_differ"]


def canonical_json(obj: object) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class JobSource(_Frozen):
    """One declared source file of a job: its flat name, size and SHA-256."""

    name: str = Field(pattern=SOURCE_NAME_PATTERN)
    size: int = Field(ge=0)
    sha256: str = Field(pattern=SHA256_PATTERN)

    @model_validator(mode="after")
    def _flat(self) -> JobSource:
        if self.name in (".", ".."):
            raise ValueError("a source is a file name, not . or ..")
        return self


class JobScope(_Frozen):
    """The scoped request an approval binds to."""

    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    request_id: str = Field(pattern=LAB_REQUEST_ID_PATTERN)
    kind: JobKind = "intake_files"
    sources: tuple[JobSource, ...] = Field(min_length=1, max_length=JOB_SOURCES_MAX)

    @model_validator(mode="after")
    def _unique_names(self) -> JobScope:
        names = [s.name for s in self.sources]
        if len(set(names)) != len(names):
            raise ValueError("each source is named once")
        return self

    def digest(self) -> str:
        return hashlib.sha256(canonical_json(self.model_dump(mode="json")).encode()).hexdigest()


class JobApproval(_Frozen):
    at: datetime
    role: RoleLabel
    scope_digest: str = Field(pattern=SHA256_PATTERN)


class JobInvalidation(_Frozen):
    at: datetime
    reason: InvalidationReason
    scope_digest: str = Field(pattern=SHA256_PATTERN)
    n_sources_affected: int = Field(ge=1)


class JobExecution(_Frozen):
    idempotency_key: str = Field(pattern=IDEMPOTENCY_KEY_PATTERN)
    at: datetime
    role: RoleLabel
    intake_batch_id: str = Field(pattern=INTAKE_BATCH_ID_PATTERN)
    run_id: str | None = Field(
        default=None,
        pattern=PROCESSING_RUN_ID_PATTERN,
        description="The lab run wrapping the batch; None until it is registered (a resume "
        "registers it if a stopped process did not).",
    )


class JobSpec(_Frozen):
    schema_version: Literal["job-spec-v1"] = JOB_SPEC_SCHEMA_VERSION
    spec_id: str = Field(pattern=JOB_SPEC_ID_PATTERN)
    scope: JobScope
    scope_digest: str = Field(pattern=SHA256_PATTERN)
    submitted_at: datetime
    submitted_by_role: RoleLabel
    approval: JobApproval | None = None
    invalidation: JobInvalidation | None = None
    execution: JobExecution | None = None

    @model_validator(mode="after")
    def _bound(self) -> JobSpec:
        if self.scope_digest != self.scope.digest():
            raise ValueError("scope_digest is the scope's digest")
        if self.approval is not None and self.approval.scope_digest != self.scope_digest:
            raise ValueError("an approval binds this spec's scope")
        if self.execution is not None and self.approval is None:
            raise ValueError("only an approved spec is executed")
        return self

    @property
    def approval_state(self) -> ApprovalState:
        if self.invalidation is not None:
            return "invalidated"
        return "approved" if self.approval is not None else "awaiting_approval"
