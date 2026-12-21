"""Wire types for FF13 integrity verification (integrity.py). The portable report's form and the
chain checks are in integrity_verify.py (standard library only, so a copy runs offline).

Every field is an id, a sequence number, a SHA-256, a count, a code or a fixed sentence: never
message text, notes, case names, parties or locations.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

LogId = Literal["audit_trail", "custody", "lifecycle"]
LogStatus = Literal["intact", "broken", "empty", "unreadable"]
HeadStatus = Literal["not_attested", "matches", "extends", "truncated", "diverged"]


class _Out(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ChainProblem(_Out):
    position: int = Field(description="1-based place of the entry in the stored file.")
    seq: int = Field(description="The number the entry should carry at that place.")
    code: Literal["sequence", "link", "edited"]
    detail: str


class CrossCheck(_Out):
    """The log against another record of it: the audit trail's own file against the head this
    service last wrote, or a case's custody log against the custody entries in the trail."""

    status: Literal["consistent", "inconsistent", "not_applicable"]
    detail: str


class LogCheck(_Out):
    key: str = Field(description="`audit_trail`, or `<case_id>/custody` | `<case_id>/lifecycle`.")
    log_id: LogId
    case_id: str | None = None
    status: LogStatus
    unreadable_reason: str | None = None
    n_entries: int
    checked_from_seq: int | None = Field(description="First entry number checked.")
    checked_to_seq: int | None = Field(description="Last entry number checked.")
    head_seq: int | None
    head_sha256: str | None
    intact_through_seq: int | None = Field(
        description="Last entry of the unbroken prefix; null when the first entry fails."
    )
    first_problem_seq: int | None
    n_problems: int
    problems: list[ChainProblem]
    cross_check: CrossCheck


class CaseTrail(_Out):
    """The case's entries in the deployment audit trail, up to the trail's head at the check."""

    n_entries: int
    first_seq: int | None
    last_seq: int | None
    through_seq: int | None
    entries_sha256: str = Field(description="SHA-256 of the canonical [[seq, entry_sha256], ...].")


class OriginalCheck(_Out):
    file_id: str
    status: Literal["match", "bytes_changed", "missing", "trail_disagrees", "not_in_trail"]
    recorded_sha256: str
    n_bytes: int | None


class Originals(_Out):
    n_exhibits: int
    n_match: int
    rows: list[OriginalCheck]


class Persistence(_Out):
    audit_trail: Literal["file", "memory"]
    audit_controlled_by: str
    service_head_seq: int | None = Field(description="Last entry this service wrote or read.")
    service_head_sha256: str | None
    launch_mode: Literal["compose", "local"]
    cases_dir_source: Literal["environment", "default", "service"]
    durable: bool
    fit_for_examination: bool
    label: str


class Checkpoint(_Out):
    status: Literal["unavailable"]
    reason: str


class AnchorLog(_Out):
    key: str
    status: HeadStatus
    detail: str
    anchored_seq: int | None
    anchored_sha256: str | None
    unanchored_from_seq: int | None


class AnchorCheck(_Out):
    status: Literal["accepted", "rejected"]
    detail: str
    report_sha256: str | None
    generated_at: str | None
    logs: list[AnchorLog]


class IntegrityReport(_Out):
    report_version: Literal["integrity-report-v1"]
    scope: Literal["deployment", "case"]
    case_id: str | None
    generated_at: str
    api_version: str
    build_id: str
    result: Literal["pass", "fail"]
    n_failures: int
    failures: list[str] = Field(description="One plain sentence per failed check.")
    persistence: Persistence
    logs: list[LogCheck]
    case_trail: CaseTrail | None
    originals: Originals | None
    checkpoint: Checkpoint
    anchor: AnchorCheck | None
    proves: list[str]
    does_not_prove: list[str]
    report_sha256: str


class IntegrityCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    anchor: dict[str, Any] | None = Field(
        default=None,
        description="A report saved earlier from the same scope: its heads must still be held.",
    )
