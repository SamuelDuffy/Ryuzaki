"""Import check: reconcile an imported export against its stored bytes (competitor gaps M1).

The contract is format-generic so later adapters (FF01 mixed-case coverage, FF06 UFDR/AXIOM
import) reuse it: each adapter states its source unit (a line, a record, a row), classifies every
unit of the stored file into parsed, skipped, unknown or malformed with a fixed reason code, and
gives every listed unit a `SourceSpan` back into the kept bytes. The first adapter is a WhatsApp
text export (`whatsapp_txt`, unit `line`).

For each exhibit of the case snapshot the check states:
- the counts per outcome and per reason, and per unit class (the adapter's own classes);
- whether the classes add up to the file's units (`units_balance`), whether rebuilding the
  items from their units gives exactly the importer's items (`importer_agrees`), and whether the
  manifest counts the same items (`manifest_agrees`);
- the listed skipped, unknown and malformed units, each with its reason and position.
Exhibits no adapter covers are listed with a fixed reason; intake items that never became
exhibits are listed with their failure. Metadata only: positions, counts and fixed codes, never
text or names.

`ImportSourceView` is the original source jump: the exact stored units of one item (or of one
listed unit), with their numbers, byte range and digest, recorded as viewed before it is
returned. It is resolved from the kept bytes and the exhibit's parse revision only, so the same
reference gives the same units, range and digest every time the case is opened.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .artifacts import ArtifactRef
from .evidence import DIGEST_ID_PATTERN, EVIDENCE_FILE_ID_PATTERN, CaseSnapshot, _Frozen

IMPORT_CHECK_VERSION: Literal["import-check-v1"] = "import-check-v1"
ISSUES_MAX = 500
SOURCE_CONTEXT_UNITS = 2
SOURCE_UNITS_MAX = 60
SOURCE_UNIT_MAX_CHARS = 2000

_CODE = r"^[a-z][a-z0-9_]{0,47}$"
_SHA256 = r"^[0-9a-f]{64}$"

SourceUnit = Literal["line", "record", "row"]

ExhibitCheckStatus = Literal["reconciled", "mismatch", "unsupported", "not_covered", "unavailable"]
"""`reconciled`: every check holds. `mismatch`: a check failed (the counts are still shown).
`unsupported`: no reader for the file type. `not_covered`: a readable exhibit no import-check
adapter covers yet. `unavailable`: the kept bytes are missing, changed or unreadable."""

NotReconciledReason = Literal[
    "no_reader_for_type",
    "no_adapter_for_format",
    "source_missing",
    "source_inaccessible",
    "source_changed",
    "source_unreadable",
]

IssueCategory = Literal["skipped", "unknown", "malformed"]
"""`skipped`: read and deliberately left out (a system notice). `unknown`: not read as anything.
`malformed`: read, but a value is damaged or impossible (kept as read, never repaired)."""


class ImportCounts(_Frozen):
    unit: SourceUnit
    n_source_units: int = Field(ge=0)
    n_parsed: int = Field(ge=0)
    """Items the importer produced (messages, records)."""
    n_skipped: int = Field(ge=0)
    n_unknown: int = Field(ge=0)
    n_malformed: int = Field(ge=0)
    """Units with a malformed value; they may also be parsed or joined to an item."""
    skipped_reasons: dict[str, int]
    unknown_reasons: dict[str, int]
    malformed_reasons: dict[str, int]
    unit_classes: dict[str, int]
    """The adapter's classes of source units; they sum to `n_source_units` when balanced."""
    excluded: dict[str, int]
    """Parsed items left out of analysis, by eligibility reason (media, system, ...)."""
    n_eligible: int = Field(ge=0)


class ImportChecks(_Frozen):
    units_balance: bool
    importer_agrees: bool
    manifest_agrees: bool


class SourceSpan(_Frozen):
    unit: SourceUnit
    start: int = Field(ge=1)
    end: int = Field(ge=1)
    """1-based, inclusive unit numbers."""
    byte_start: int | None = Field(default=None, ge=0)
    byte_end: int | None = Field(default=None, ge=0)
    """Half-open byte range of the stored file (unit separators inside included, the last
    one's excluded). None when the adapter cannot place bytes (e.g. a UTF-16 text file)."""

    @model_validator(mode="after")
    def _check(self) -> SourceSpan:
        if self.end < self.start:
            raise ValueError("end before start")
        if (self.byte_start is None) != (self.byte_end is None):
            raise ValueError("both byte offsets or neither")
        if (
            self.byte_start is not None
            and self.byte_end is not None
            and self.byte_end < self.byte_start
        ):
            raise ValueError("byte_end before byte_start")
        return self


class ImportIssue(_Frozen):
    category: IssueCategory
    reason: str = Field(pattern=_CODE)
    span: SourceSpan
    row_index: int | None = Field(default=None, ge=0)
    """The item the unit belongs to, when it belongs to one."""


class ExhibitImportCheck(_Frozen):
    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    file_sha256: str = Field(pattern=_SHA256)
    parse_revision: str = Field(pattern=DIGEST_ID_PATTERN)
    importer: str = Field(min_length=1, max_length=64)
    status: ExhibitCheckStatus
    reason: NotReconciledReason | None = None
    format: str | None = Field(default=None, pattern=_CODE)
    """The adapter's format id (e.g. `whatsapp_txt`) when one covers the exhibit."""
    adapter_revision: str | None = Field(default=None, max_length=40)
    n_bytes: int | None = Field(default=None, ge=0)
    manifest_n_artifacts: int | None = Field(default=None, ge=0)
    counts: ImportCounts | None = None
    checks: ImportChecks | None = None
    time_basis: str | None = Field(default=None, pattern=_CODE)
    """How the format writes times (`zoneless`: device-local, no zone, read as UTC)."""
    notes: tuple[str, ...] = ()
    """Fixed adapter codes about how the file was read (e.g. `day_first`, `no_byte_offsets`)."""
    issues: tuple[ImportIssue, ...] = ()
    n_issues: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _check(self) -> ExhibitImportCheck:
        checked = self.status in ("reconciled", "mismatch")
        if checked != (self.counts is not None and self.checks is not None):
            raise ValueError("only a checked exhibit carries counts and checks")
        if checked == (self.reason is not None):
            raise ValueError("a reason is given exactly when the exhibit is not checked")
        if len(self.issues) > self.n_issues:
            raise ValueError("more issues listed than counted")
        return self


class PendingIntakeItem(_Frozen):
    """An intake item that is not an exhibit (failed, cancelled or still waiting)."""

    batch_id: str = Field(min_length=1, max_length=64)
    item_id: str = Field(min_length=1, max_length=16)
    client_name: str = Field(max_length=255)
    """The name the file was sent with (metadata the examiner supplied, as intake shows it)."""
    state: str = Field(min_length=1, max_length=40)
    failure_code: str | None = Field(default=None, max_length=40)
    detected_type: str | None = Field(default=None, max_length=40)
    sha256: str | None = Field(default=None, pattern=_SHA256)
    n_bytes: int | None = Field(default=None, ge=0)


class CaseImportCheck(_Frozen):
    schema_version: Literal["import-check-v1"] = IMPORT_CHECK_VERSION
    case_id: str
    snapshot: CaseSnapshot
    formats_covered: tuple[str, ...]
    exhibits: tuple[ExhibitImportCheck, ...]
    intake: tuple[PendingIntakeItem, ...]


class SourceUnitRequest(_Frozen):
    """One listed unit of an exhibit, at the revision the caller read."""

    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    file_sha256: str = Field(pattern=_SHA256)
    parse_revision: str = Field(pattern=DIGEST_ID_PATTERN)
    unit: int = Field(ge=1)


class ImportSourceRequest(_Frozen):
    """Exactly one of `ref` (an item's ArtifactRef) or `unit`."""

    ref: ArtifactRef | None = None
    unit: SourceUnitRequest | None = None

    @model_validator(mode="after")
    def _one(self) -> ImportSourceRequest:
        if (self.ref is None) == (self.unit is None):
            raise ValueError("give exactly one of ref or unit")
        return self


class SourceUnitView(_Frozen):
    number: int = Field(ge=1)
    kind: str = Field(pattern=_CODE)
    """The adapter's unit class."""
    byte_start: int | None = Field(default=None, ge=0)
    in_span: bool
    """False for the context units around the cited span."""
    text: str
    """The stored unit decoded as written (no normalization), cut at SOURCE_UNIT_MAX_CHARS."""
    truncated: bool = False


class ImportSourceView(_Frozen):
    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    file_sha256: str = Field(pattern=_SHA256)
    parse_revision: str = Field(pattern=DIGEST_ID_PATTERN)
    format: str = Field(pattern=_CODE)
    row_index: int | None = Field(default=None, ge=0)
    span: SourceSpan
    span_sha256: str | None = Field(default=None, pattern=_SHA256)
    """SHA-256 of the stored bytes in `span` (None without byte offsets)."""
    view_differs: bool
    """The importer's view of these units is not the stored text (e.g. NFC normalization)."""
    units: tuple[SourceUnitView, ...]
    n_units_in_span: int = Field(ge=1)
