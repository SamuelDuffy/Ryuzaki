"""HTTP request/response envelopes. Domain records come from textstyle_core.schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from textstyle_core.schemas import ComparisonReport, ScoreSemantics

# Outline 12.5 job states.
JobStatus = Literal[
    "CREATED",
    "UPLOADED",
    "QUEUED",
    "VALIDATING",
    "PREPROCESSING",
    "ENCODING",
    "SCORING",
    "REPORTING",
    "COMPLETED",
    "FAILED_PERMANENT",
    "FAILED_RETRY_EXHAUSTED",
    "INCONCLUSIVE",
    "CANCELLED",
    "EXPIRED",
]
Stage = Literal["VALIDATED", "PREPROCESSED", "ENCODED", "SCORED", "REPORTED"]
ChatFormat = Literal["txt", "json", "whatsapp", "discord", "telegram", "email"]
"""Upload format. `txt`/`json` are the plain chat formats; the others are real-world exports
read by the core importers (WhatsApp .txt, Discord/Telegram .json, email .mbox/.eml)."""


class _Out(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class HealthResponse(_Out):
    status: Literal["ok", "ready"]


class ModelProfileOut(_Out):
    model_profile: str
    model_version: str
    is_mock: bool
    description: str
    score_semantics: ScoreSemantics
    calibrated: bool
    calibration_population: str | None


class ModelsResponse(_Out):
    models: list[ModelProfileOut]


class SizeBandRules(_Out):
    """A separately calibrated size band (e.g. W5: IRC with >= 100 known messages)."""

    min_known: int
    min_questioned: int
    max_known_used: int
    max_questioned_used: int
    calibration_population: str


class RegisterRules(_Out):
    calibration_population: str
    min_known: int
    """Fewer known messages: INCONCLUSIVE (insufficient_known_text)."""
    min_questioned: int
    """Fewer questioned messages: no categorical conclusion."""
    max_known_used: int
    """More are sampled evenly down to this (never extrapolated)."""
    max_questioned_used: int
    bands: list[SizeBandRules]


class ProfileRulesResponse(_Out):
    """The deployed profile's per-register rules, so clients never hard-code them."""

    model_profile: str
    model_version: str
    registers: dict[str, RegisterRules]
    """Calibrated kinds of writing, keyed by the API's register name (irc = chat)."""
    unsupported_registers: list[str]


class SpeakerSummary(_Out):
    speaker: str
    n_messages: int
    n_tokens: int
    first_message_utc: datetime | None = None
    """Earliest timestamp among the speaker's eligible messages (None if none are dated)."""
    last_message_utc: datetime | None = None


class ParsePreviewResponse(_Out):
    format: ChatFormat
    parser_version: str
    sha256: str
    """SHA-256 of the uploaded bytes, so the file can be identified as evidence."""
    n_bytes: int
    n_messages: int
    n_unparsed_lines: int
    excluded_reason_counts: dict[str, int]
    speakers: list[SpeakerSummary]
    warnings: list[str]


class JobStatusResponse(_Out):
    """Outline 12.3."""

    job_id: str
    status: JobStatus
    stages_completed: list[Stage]
    model_profile: str
    model_version: str
    created_at: datetime
    expires_at: datetime
    warnings: list[str]


class EvidenceFile(_Out):
    """An uploaded evidence file, identified by content hash (the file itself is not kept
    beyond the job)."""

    sha256: str
    n_bytes: int
    format: ChatFormat
    speaker: str
    n_messages_used: int


class Evidence(_Out):
    file_a: EvidenceFile
    """Known writing (side A)."""
    file_b: EvidenceFile
    """Questioned writing (side B)."""
    declared_register: str | None
    """Genre stated by the examiner; None = detected automatically."""


class ReportResponse(_Out):
    """Job metadata around the shared ComparisonReport contract."""

    job_id: str
    status: JobStatus
    generated_at: datetime
    deletion_deadline: datetime
    report: ComparisonReport
    evidence: Evidence | None = None
    case_reference: str | None = None
    examiner: str | None = None
    report_sha256: str | None = None
    """SHA-256 of the canonical JSON of `report`; printed on the signed document."""
    audit_entry_sha256: str | None = None
    """Hash of the audit-trail entry that recorded this comparison."""
    code_version: str | None = None


class DemoFile(_Out):
    filename: str
    media_type: str
    content: str


class DemoExample(_Out):
    example_id: str
    title: str
    description: str
    run_category: Literal["DEMO_FIXTURE"]
    file_a: DemoFile
    speaker_a: str
    file_b: DemoFile
    speaker_b: str
    model_profile: str


class DemoExamplesResponse(_Out):
    examples: list[DemoExample]


# --- Saved cases (F3) -------------------------------------------------------------------------
# A case lives on this machine only: its files' bytes, the parse-preview facts (counts, names,
# hashes), the examiner's choices and notes. Ids are strict so they can never name a path.

CASE_ID_PATTERN = r"^[0-9a-f]{32}$"
CASE_FILE_ID_PATTERN = r"^E[1-9][0-9]{0,3}$"
"""Case files are named by exhibit label (E1, E2, ...), unique within the case."""


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CaseChoice(_Out):
    file_id: str = Field(pattern=CASE_FILE_ID_PATTERN)
    account: str = Field(min_length=1, max_length=200)
    """Exact speaker name from the file's parse preview."""


class CaseChoices(_Out):
    known: CaseChoice | None = None
    questioned: CaseChoice | None = None


class CaseFileOut(_Out):
    file_id: str
    filename: str
    added_at: datetime
    preview: ParsePreviewResponse
    """Facts read from the file when it was added (counts and hashes, never message text)."""


class CaseSummary(_Out):
    case_id: str
    name: str
    created_at: datetime
    updated_at: datetime
    retention_days: int
    delete_after: datetime
    """The case and its files are deleted from this machine at this time."""
    n_files: int


class CaseResponse(CaseSummary):
    choices: CaseChoices
    notes: str
    files: list[CaseFileOut]


class CaseListResponse(_Out):
    cases: list[CaseSummary]
    """Most recently updated first."""


class CaseFilesResponse(_Out):
    files: list[CaseFileOut]


class CaseCreateRequest(_In):
    name: str = Field(min_length=1, max_length=200)
    retention_days: int | None = Field(default=None, ge=1)
    """Days the case is kept after it is created; omitted = the server default."""


class CaseUpdateRequest(_In):
    """Only the fields sent are changed. `known`/`questioned` set to null clear that side."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    notes: str | None = Field(default=None, max_length=20_000)
    known: CaseChoice | None = None
    questioned: CaseChoice | None = None
    retention_days: int | None = Field(default=None, ge=1)
