"""Wire types of the case findings routes (case-first redesign). The shared contract
(`CaseFinding`) lives in ryuzaki_core.schemas.findings; these are the request and response
envelopes and the report document."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field
from ryuzaki_core.schemas import CaseSnapshot
from ryuzaki_core.schemas.artifacts import ArtifactRef
from ryuzaki_core.schemas.evidence import DIGEST_ID_PATTERN
from ryuzaki_core.schemas.findings import (
    RATIONALE_MAX_CHARS,
    REFS_MAX,
    STATEMENT_MAX_CHARS,
    CaseFinding,
)

from .transport import ExportAuditRef, HypothesisSourceStatus, _In, _Out

FINDINGS_MAX = 200
"""Most findings kept with one case."""

FINDINGS_REPORT_SCHEMA_VERSION: Literal["findings-report-v1"] = "findings-report-v1"


class CaseFindingIn(_In):
    """The investigator's entries; the server adds the case and finding ids and validates the
    whole `CaseFinding` before it is kept."""

    statement: str = Field(min_length=1, max_length=STATEMENT_MAX_CHARS)
    rationale: str = Field(min_length=1, max_length=RATIONALE_MAX_CHARS)
    uncertainty: str = Field(min_length=1, max_length=STATEMENT_MAX_CHARS)
    open_questions: str = Field(default="", max_length=STATEMENT_MAX_CHARS)
    refs: list[ArtifactRef] = Field(min_length=1, max_length=REFS_MAX)
    from_lead_review: str | None = Field(default=None, pattern=DIGEST_ID_PATTERN)


class CaseFindingUpdate(_In):
    base_revision: int = Field(ge=1)
    """The revision the investigator edited: refused (409 `finding_conflict`) if it was saved
    again since, from another tab or window."""
    finding: CaseFindingIn


class CaseFindingOut(_Out):
    finding: CaseFinding
    revision: int
    created_at: datetime
    saved_at: datetime
    sources: list[HypothesisSourceStatus]
    """Each reference once, in the finding's order, with whether it still resolves."""


class CaseFindingsResponse(_Out):
    observation_class: Literal["examiner_assertion"] = "examiner_assertion"
    """Every finding is the investigator's assertion; nothing here is computed or scored."""
    findings: list[CaseFindingOut]


class FindingsReportRequest(_In):
    finding_ids: list[str] = Field(min_length=1, max_length=FINDINGS_MAX)
    """The findings the report holds, in report order (each once)."""


class FindingsReportExclusions(_Out):
    """What a findings report never carries: it cites references, it does not copy them."""

    message_text: Literal[False] = False
    note_text: Literal[False] = False
    originals: Literal[False] = False
    redacted_copies: Literal[False] = False


class FindingsReportDocument(_Out):
    """The findings the examiner selected, as saved, with each reference's status now. A fixed
    function of the case state and the selection: no export time, no examiner."""

    schema_version: Literal["findings-report-v1"] = FINDINGS_REPORT_SCHEMA_VERSION
    case_id: str
    snapshot: CaseSnapshot
    observation_class: Literal["examiner_assertion"] = "examiner_assertion"
    findings: list[CaseFindingOut]
    includes: FindingsReportExclusions = Field(default_factory=FindingsReportExclusions)
    limits: str = (
        "Investigator findings with their source references. The references identify records "
        "in the case; originals, message text, notes and redacted copies are not included and "
        "are shared only through the exhibit package or a redacted copy's export."
    )


class FindingsReportResponse(_Out):
    document: FindingsReportDocument
    document_sha256: str
    audit: ExportAuditRef
