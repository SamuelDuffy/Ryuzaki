"""Wire types of the unified examiner report (FF12).

An issued report is one retained ZIP, kept unchanged with the case and listed by its record:

- `report.json`: an `ExaminerReportDocument` as canonical JSON (sorted keys, compact, UTF-8:
  the audit trail's form). It holds the selected findings as saved, every cited record once
  (resolved through the shared citation resolver at issue time, with its reason when it does
  not resolve), the record's review disposition, the examiner's opt-ins and what was left out,
  and the method versions.
- `report.html`: the same document as a static, printable page (no script, no network).
- `citations.json`: the cited refs, in record order: the input of
  `python -m ryuzaki_api.exhibit_verify exhibit --citations citations.json`.
- `exhibit/…`: the RP09 exhibit package of the cited records, unchanged (its own manifest,
  viewer, originals and derivatives the examiner ticked, and `SHA256SUMS`).
- `SHA256SUMS`: the SHA-256 of every other file, checked offline by
  `python -m ryuzaki_api.report_verify`.

Message text is never copied into the report: it reaches the package only inside an original
message exhibit ticked for inclusion. Note text is in the report only with its opt-in.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator
from ryuzaki_core.schemas import CaseSnapshot
from ryuzaki_core.schemas.artifacts import ArtifactKind, ArtifactRef
from ryuzaki_core.schemas.citations import (
    CitationOpenKind,
    CitationUnavailableReason,
    ResolvedCitation,
)
from ryuzaki_core.schemas.evidence import DIGEST_ID_PATTERN
from ryuzaki_core.schemas.findings import CaseFinding

from .transport import ExportAuditRef, ExportMethod, _In, _Out
from .transport_exhibit import (
    EXHIBIT_ITEMS_MAX,
    ExhibitPlanItem,
    PackageCheck,
    PackageDerivative,
    PackageExclusion,
    PackageOriginal,
    PackageReview,
)
from .transport_findings import FINDINGS_MAX

EXAMINER_REPORT_VERSION: Literal["examiner-report-v1"] = "examiner-report-v1"
REPORTS_MAX = 200
"""Most issued reports kept with one case."""


def _hex_ids(ids: list[str]) -> None:
    for x in ids:
        if len(x) != 32 or any(c not in "0123456789abcdef" for c in x):
            raise ValueError("ids are 32 hex characters")


class ExaminerReportRequest(_In):
    """What the report holds. Nothing beyond the findings and references is included unless
    named here; every inclusion is the examiner's explicit opt-in."""

    finding_ids: list[str] = Field(min_length=1, max_length=FINDINGS_MAX)
    """The findings, in report order (each once)."""
    include_note_text: bool = False
    """The text of the examiner's notes on the cited records (else their SHA-256 and length)."""
    include_originals: list[str] = Field(default_factory=list, max_length=EXHIBIT_ITEMS_MAX)
    """Cited artifact ids whose original exhibit bytes go into the package."""
    include_previews: list[str] = Field(default_factory=list, max_length=EXHIBIT_ITEMS_MAX)
    """Cited image artifact ids whose preview derivative (RP07) goes into the package."""
    include_redacted: list[str] = Field(default_factory=list, max_length=EXHIBIT_ITEMS_MAX)
    """Approved redacted copies (RP10) of cited records, by derivative id."""
    accept_unavailable: bool = False
    """Issue even though some citations no longer resolve: each is listed with its reason.
    Without it, such a report is refused (409 `citations_unavailable`)."""

    @model_validator(mode="after")
    def _ids(self) -> ExaminerReportRequest:
        _hex_ids([*self.finding_ids, *self.include_originals, *self.include_previews])
        _hex_ids(self.include_redacted)
        return self


class ExaminerReportPlanIn(_In):
    finding_ids: list[str] = Field(min_length=1, max_length=FINDINGS_MAX)

    @model_validator(mode="after")
    def _ids(self) -> ExaminerReportPlanIn:
        _hex_ids(self.finding_ids)
        return self


class ReportPlanRecord(_Out):
    """One cited record before issue: the shared resolver's answer now, the findings that cite
    it, and what the exhibit builder can include for it (RP09 plan item; metadata only)."""

    citation: ResolvedCitation
    cited_by: list[int]
    plan: ExhibitPlanItem


class ExaminerReportPlan(_Out):
    snapshot_id: str
    records: list[ReportPlanRecord]
    """Each cited record once, in first-cited order (the report's record order)."""
    n_unavailable: int


class ReportRecord(_Out):
    """One cited record (each once, in first-cited order; `index` is its item in the exhibit
    package). The citation fields are the shared resolver's answer at issue time."""

    index: int
    artifact_id: str
    ref: ArtifactRef
    status: Literal["available", "unavailable"]
    reason: CitationUnavailableReason | None = None
    detail: str | None = None
    artifact_kind: ArtifactKind | None = None
    opens_with: CitationOpenKind | None = None
    """The audited view that opens the original in the case (None: none exists for it)."""
    cited_by: list[int]
    """The numbers of the findings that cite it."""
    review: PackageReview
    """Disposition: review state, bookmark, tags (ids) and notes (text only with the opt-in)."""
    original: PackageOriginal
    derivatives: list[PackageDerivative]
    viewer_anchor: str
    """Where the record is in the package's offline viewer (`exhibit/viewer.html#item-N`)."""


class ReportFinding(_Out):
    number: int
    finding: CaseFinding
    revision: int
    saved_at: datetime
    record_indexes: list[int]
    """The cited records, in the finding's reference order."""


class ReportMethod(_Out):
    report_version: Literal["examiner-report-v1"] = EXAMINER_REPORT_VERSION
    renderer_revision: str
    citation_contract: str
    """The shared resolver's contract version (`citation-v1`)."""
    exhibit_package_version: str
    export: ExportMethod
    """Parser, projection and timeline revisions, build and API version of this deployment."""
    preview_revision: str
    viewer_revision: str


class ReportInclusions(_Out):
    """What the examiner opted in to and what the report leaves out (fixed rules)."""

    note_text: bool
    n_notes: int
    n_originals: int
    n_previews: int
    n_redacted: int
    contains_message_text: bool
    """True only when an included original is a message exhibit (its bytes hold the text)."""
    excluded: list[PackageExclusion]


class ReportExhibitLink(_Out):
    path: Literal["exhibit/"] = "exhibit/"
    manifest_sha256: str
    package_version: str
    n_items: int


class ExaminerReportDocument(_Out):
    """The issued report. Findings and notes are examiner text; nothing here is computed,
    scored or inferred, and no message text is copied."""

    schema_version: Literal["examiner-report-v1"] = EXAMINER_REPORT_VERSION
    report_id: str
    issued_at: datetime
    case_id: str
    case_name: str
    snapshot: CaseSnapshot
    observation_class: Literal["examiner_assertion"] = "examiner_assertion"
    findings: list[ReportFinding]
    records: list[ReportRecord]
    n_unavailable: int
    """Cited records that did not resolve at issue time (each listed with its reason)."""
    method: ReportMethod
    inclusions: ReportInclusions
    exhibit: ReportExhibitLink
    limits: str


class ExaminerReportRecord(_Out):
    """The immutable export record kept beside the retained ZIP."""

    report_id: str = Field(pattern=DIGEST_ID_PATTERN)
    issued_at: datetime
    snapshot_id: str
    file_name: str
    report_sha256: str
    """SHA-256 of `report.json` (the trail's `export_sha256`)."""
    package_sha256: str
    """SHA-256 of the retained ZIP, byte for byte (the trail's `package_sha256`)."""
    exhibit_manifest_sha256: str
    n_bytes: int
    n_findings: int
    n_records: int
    n_unavailable: int
    note_text: bool
    n_originals: int
    n_previews: int
    n_redacted: int
    contains_message_text: bool
    audit: ExportAuditRef


class ExaminerReportList(_Out):
    reports: list[ExaminerReportRecord]
    """Newest first."""


class ExaminerReportIssued(_Out):
    record: ExaminerReportRecord
    checks: list[PackageCheck]
    """The offline verifier's checks, run on the ZIP before it was kept."""


class ReportIntegrity(_Out):
    status: Literal["verified", "changed", "missing"]
    """`verified`: the kept ZIP has the SHA-256 the trail recorded when it was issued."""
    recorded_sha256: str | None
    """From the hash-chained trail entry that recorded the issue."""
    stored_sha256: str | None
    detail: str


class ExaminerReportReopened(_Out):
    record: ExaminerReportRecord
    integrity: ReportIntegrity
    document: ExaminerReportDocument | None
    """The retained `report.json`, exactly as issued (None unless `verified`)."""
    citations_now: list[ResolvedCitation]
    """Each cited record resolved in the case now, in record order: the retained report is
    unchanged, but a record deleted, replaced or revoked since is listed `unavailable`."""
    n_expired: int
    """Records available at issue that no longer resolve now."""
