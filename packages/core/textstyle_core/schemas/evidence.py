"""Case evidence contracts (roadmap Phase 01 foundation).

One saved case, a reproducible snapshot of its sources, references to single parsed messages,
and the metadata-only events that timeline, reuse, style-change and relationship features read.
None of these records holds message text: `EvidenceEvent` carries labels, times, refs and
eligibility codes only. Text is returned by one audited, opt-in view route that resolves a
`MessageRef` against the exact source revision first.

Hashing follows the audit trail and the T02/T05 digests: SHA-256 over canonical JSON (sorted
keys, compact separators, UTF-8 without ASCII escaping), ids are the first 32 hex characters.
Unknown or unresolved values are explicit states with a reason, never guessed (CLAUDE.md 3, 6).
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

EVIDENCE_SCHEMA_VERSION: Literal["evidence-v1"] = "evidence-v1"
ANALYSIS_RESULT_SCHEMA_VERSION: Literal["analysis-result-v1"] = "analysis-result-v1"

SHA256_PATTERN = r"^[0-9a-f]{64}$"
DIGEST_ID_PATTERN = r"^[0-9a-f]{32}$"
"""Ids derived from a canonical digest (snapshot, parse revision, refs, results)."""
EVIDENCE_CASE_ID_PATTERN = r"^[0-9a-f]{32}$"
EVIDENCE_FILE_ID_PATTERN = r"^E[1-9][0-9]{0,3}$"
SCOPE_FILES_MAX = 100
SCOPE_ACCOUNTS_MAX = 100


def canonical_json(obj: Any) -> str:
    """The audit trail's canonical form (audit.canonical): sorted keys, compact, UTF-8."""
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest_id(obj: Any) -> str:
    """First 32 hex characters of the SHA-256 of the canonical JSON of `obj`."""
    return hashlib.sha256(canonical_json(obj).encode()).hexdigest()[:32]


def exhibit_number(file_id: str) -> int:
    """E7 -> 7: exhibits sort by number, not as strings (E10 after E9)."""
    return int(file_id[1:])


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# -- snapshot ---------------------------------------------------------------------------------


class SnapshotSource(_Frozen):
    """One case exhibit as a snapshot reads it."""

    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    file_sha256: str = Field(pattern=SHA256_PATTERN)
    importer: str = Field(min_length=1, max_length=64)
    """The format the case read the file as (the API's upload format, e.g. `discord`)."""
    parse_revision: str = Field(pattern=DIGEST_ID_PATTERN)
    """Digest of the parser version, projection revision, importer and mapping digest."""
    mapping_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    """SHA-256 of the canonical approved field mapping (mapped records only)."""


class CaseSnapshot(_Frozen):
    """The sources (and any consumed metadata version) a result or page was computed on.
    `snapshot_id` is the digest of every other field, so a relevant source change gives a new
    snapshot while notes, tags and names leave it unchanged."""

    schema_version: Literal["evidence-v1"] = EVIDENCE_SCHEMA_VERSION
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    snapshot_id: str = Field(pattern=DIGEST_ID_PATTERN)
    sources: tuple[SnapshotSource, ...]
    """Sorted by exhibit number, one entry per exhibit."""
    links_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    """Digest of the reviewed account links, only when a result consumes them. The base
    snapshot (events, coverage) does not, so editing links leaves it unchanged."""

    @model_validator(mode="after")
    def _check(self) -> CaseSnapshot:
        ids = [s.file_id for s in self.sources]
        if ids != sorted(set(ids), key=exhibit_number):
            raise ValueError("sources must be unique and sorted by exhibit number")
        if self.snapshot_id != self.compute_id(self.case_id, self.sources, self.links_sha256):
            raise ValueError("snapshot_id does not match the snapshot content")
        return self

    @staticmethod
    def compute_id(
        case_id: str, sources: tuple[SnapshotSource, ...], links_sha256: str | None
    ) -> str:
        return digest_id(
            {
                "schema_version": EVIDENCE_SCHEMA_VERSION,
                "case_id": case_id,
                "sources": [s.model_dump(mode="json") for s in sources],
                "links_sha256": links_sha256,
            }
        )

    @classmethod
    def build(
        cls,
        case_id: str,
        sources: list[SnapshotSource],
        links_sha256: str | None = None,
    ) -> CaseSnapshot:
        ordered = tuple(sorted(sources, key=lambda s: exhibit_number(s.file_id)))
        return cls(
            case_id=case_id,
            snapshot_id=cls.compute_id(case_id, ordered, links_sha256),
            sources=ordered,
            links_sha256=links_sha256,
        )

    def source(self, file_id: str) -> SnapshotSource | None:
        return next((s for s in self.sources if s.file_id == file_id), None)


# -- references -------------------------------------------------------------------------------


class MessageRef(_Frozen):
    """One parsed message of one exact source revision. `row_index` is `RawMessage.index` (the
    importer's message ordinal), not a byte offset: stable for the same bytes and parse
    revision. A ref resolves only in its own case and only against that exact revision."""

    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    file_sha256: str = Field(pattern=SHA256_PATTERN)
    parse_revision: str = Field(pattern=DIGEST_ID_PATTERN)
    row_index: int = Field(ge=0, le=10_000_000)


NamespaceKind = Literal["exhibit", "platform"]
"""`exhibit`: the key is only meaningful inside one exhibit (the fallback). `platform`: the
adapter established a platform-wide namespace for the native id (no adapter does yet)."""


class AccountRef(_Frozen):
    """A case-local opaque account reference. The display label is kept separately (on the
    event), so the same label in two namespaces gives two refs: a label alone never proves
    account continuity across exports. Reviewed links are assertions, not merged refs."""

    account_ref: str = Field(pattern=DIGEST_ID_PATTERN)
    namespace_kind: NamespaceKind
    namespace: str = Field(min_length=1, max_length=80)
    """e.g. `exhibit:E1`."""


class ConversationRef(_Frozen):
    """A case-local opaque conversation reference (same namespace rule as AccountRef)."""

    conversation_ref: str = Field(pattern=DIGEST_ID_PATTERN)
    namespace_kind: NamespaceKind
    namespace: str = Field(min_length=1, max_length=80)


# -- time -------------------------------------------------------------------------------------

TimestampStatus = Literal["explicit", "assumed", "unknown"]
TimestampReason = Literal[
    "zoneless_read_as_utc",
    "basis_not_recorded",
    "absent",
    "unreadable",
]
"""Why a time is assumed (`zoneless_read_as_utc`: a local time with no zone, read as UTC by
the importer's recorded policy; `basis_not_recorded`: the importer did not say how it read the
time) or unknown (`absent`: the source has no time; `unreadable`: it had one that could not be
read)."""
_ASSUMED_REASONS = frozenset({"zoneless_read_as_utc", "basis_not_recorded"})
_UNKNOWN_REASONS = frozenset({"absent", "unreadable"})


class Timestamp(_Frozen):
    """A source time in UTC with how it is known. Offset-based (or epoch) time is explicit.
    The viewer's timezone only changes formatting."""

    utc: datetime | None
    status: TimestampStatus
    reason: TimestampReason | None = None

    @model_validator(mode="after")
    def _check(self) -> Timestamp:
        if self.status == "unknown":
            if self.utc is not None or self.reason not in _UNKNOWN_REASONS:
                raise ValueError("an unknown time has no utc and an unknown reason")
            return self
        if self.utc is None or self.utc.utcoffset() is None:
            raise ValueError("an explicit or assumed time needs an aware utc value")
        if self.status == "explicit" and self.reason is not None:
            raise ValueError("an explicit time has no reason")
        if self.status == "assumed" and self.reason not in _ASSUMED_REASONS:
            raise ValueError("an assumed time needs an assumption reason")
        return self


# -- scope ------------------------------------------------------------------------------------

UndatedPolicy = Literal["include", "exclude", "only"]


def _aware_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.utcoffset() is None:
        raise ValueError("times must carry a UTC offset")
    return value.astimezone(UTC)


class EvidenceScope(_Frozen):
    """A normalized selection inside one authorized case and snapshot. Empty `file_ids` /
    `account_refs` mean all. The optional UTC range is half-open `[start, end)` and applies to
    dated events only; undated events follow `undated` (an explicit path outside dated
    bins). Normalization (sorted, de-duplicated, UTC) makes equal selections hash equal."""

    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    snapshot_id: str = Field(pattern=DIGEST_ID_PATTERN)
    file_ids: tuple[str, ...] = Field(default=(), max_length=SCOPE_FILES_MAX)
    account_refs: tuple[str, ...] = Field(default=(), max_length=SCOPE_ACCOUNTS_MAX)
    start: datetime | None = None
    end: datetime | None = None
    undated: UndatedPolicy = "include"

    @field_validator("file_ids")
    @classmethod
    def _files(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        for f in v:
            if not _match(EVIDENCE_FILE_ID_PATTERN, f):
                raise ValueError("invalid file id")
        return tuple(sorted(set(v), key=exhibit_number))

    @field_validator("account_refs")
    @classmethod
    def _accounts(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        for a in v:
            if not _match(DIGEST_ID_PATTERN, a):
                raise ValueError("invalid account ref")
        return tuple(sorted(set(v)))

    @field_validator("start", "end")
    @classmethod
    def _utc(cls, v: datetime | None) -> datetime | None:
        return _aware_utc(v)

    @model_validator(mode="after")
    def _range(self) -> EvidenceScope:
        if self.start is not None and self.end is not None and self.start >= self.end:
            raise ValueError("start must be before end")
        return self

    def digest(self) -> str:
        return digest_id(self.model_dump(mode="json"))

    def admits(self, file_id: str, account_ref: str, ts: Timestamp) -> bool:
        if self.file_ids and file_id not in self.file_ids:
            return False
        if self.account_refs and account_ref not in self.account_refs:
            return False
        if ts.utc is None:
            return self.undated != "exclude"
        if self.undated == "only":
            return False
        if self.start is not None and ts.utc < self.start:
            return False
        return self.end is None or ts.utc < self.end


def _match(pattern: str, value: str) -> bool:
    return re.fullmatch(pattern, value) is not None


# -- events -----------------------------------------------------------------------------------

ReplyStatus = Literal["resolved", "ambiguous", "target_missing"]
EvidenceKind = Literal["chat_message", "email_message", "mapped_record"]


class ReplyLink(_Frozen):
    """A reply the source records natively. Resolved only inside the same exhibit (the one
    namespace the importer confirms) and only when exactly one message there has the target
    id. Several candidates stay `ambiguous`, none `target_missing`: never a guess."""

    status: ReplyStatus
    native_target_id: str = Field(min_length=1, max_length=300)
    target: MessageRef | None = None
    n_candidates: int = Field(ge=0)
    basis: Literal["native_reply_id_same_exhibit"] = "native_reply_id_same_exhibit"

    @model_validator(mode="after")
    def _check(self) -> ReplyLink:
        expected = {"resolved": 1, "target_missing": 0}.get(self.status)
        if (self.status == "resolved") != (self.target is not None):
            raise ValueError("only a resolved reply has a target")
        if expected is not None and self.n_candidates != expected:
            raise ValueError("candidate count does not match the status")
        if self.status == "ambiguous" and self.n_candidates < 2:
            raise ValueError("an ambiguous reply has two or more candidates")
        return self


class TextEligibility(_Frozen):
    """Whether the message's text would enter style scoring (core `classify`). The event itself
    is kept either way: the original event and its scoring eligibility are distinct."""

    eligible: bool
    exclusion_reason: str | None = Field(default=None, max_length=40)

    @model_validator(mode="after")
    def _check(self) -> TextEligibility:
        if self.eligible == (self.exclusion_reason is not None):
            raise ValueError("an excluded message needs a reason, an eligible one has none")
        return self


class EvidenceEvent(_Frozen):
    """One imported message as metadata: no text. Labels are case-sensitive data; they are
    returned only to authorized case views and never logged."""

    ref: MessageRef
    importer: str = Field(min_length=1, max_length=64)
    evidence_kind: EvidenceKind
    account: AccountRef
    account_label: str = Field(max_length=300)
    conversation: ConversationRef | None = None
    native_conversation_id: str | None = Field(default=None, max_length=300)
    native_message_id: str | None = Field(default=None, max_length=300)
    source_locator: str | None = Field(default=None, max_length=200)
    """Position in the original source when the importer exposes one (none does yet)."""
    timestamp: Timestamp
    reply: ReplyLink | None = None
    text: TextEligibility


# -- analysis result envelope -----------------------------------------------------------------

ResultStatus = Literal["ready", "partial", "insufficient", "unavailable"]
ObservationClass = Literal[
    "observed_fact", "derived_measurement", "algorithmic_candidate", "examiner_assertion"
]


class CoverageCount(_Frozen):
    """One count with its unit and, where it is a share, its denominator."""

    name: str = Field(min_length=1, max_length=60)
    count: int = Field(ge=0)
    unit: str = Field(min_length=1, max_length=30)
    denominator: int | None = Field(default=None, ge=0)
    denominator_name: str | None = Field(default=None, max_length=60)

    @model_validator(mode="after")
    def _check(self) -> CoverageCount:
        if (self.denominator is None) != (self.denominator_name is None):
            raise ValueError("a denominator needs its name")
        if self.denominator is not None and self.count > self.denominator:
            raise ValueError("count exceeds its denominator")
        return self


class AnalysisResult(_Frozen):
    """Versioned envelope every case analysis returns. The feature owns `payload`; the envelope
    pins what it was computed on (snapshot, scope, config digest), whether it is usable
    (`status` with stable reason codes), how much evidence it covers, and which class of
    statement it makes. `result_id` is the digest of everything else."""

    schema_version: Literal["analysis-result-v1"] = ANALYSIS_RESULT_SCHEMA_VERSION
    result_id: str = Field(pattern=DIGEST_ID_PATTERN)
    feature: str = Field(min_length=1, max_length=60)
    feature_revision: str = Field(min_length=1, max_length=40)
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    snapshot_id: str = Field(pattern=DIGEST_ID_PATTERN)
    scope: EvidenceScope
    config_sha256: str = Field(pattern=SHA256_PATTERN)
    status: ResultStatus
    reasons: tuple[str, ...] = ()
    observation_class: ObservationClass
    coverage: tuple[CoverageCount, ...] = ()
    evidence_refs: tuple[MessageRef, ...] = ()
    payload: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _check(self) -> AnalysisResult:
        if self.scope.case_id != self.case_id or self.scope.snapshot_id != self.snapshot_id:
            raise ValueError("the scope belongs to another case or snapshot")
        if any(r.case_id != self.case_id for r in self.evidence_refs):
            raise ValueError("an evidence ref belongs to another case")
        if self.status != "ready" and not self.reasons:
            raise ValueError("a result that is not ready says why")
        if self.result_id != self.compute_id(self.model_dump(mode="json")):
            raise ValueError("result_id does not match the result content")
        return self

    @staticmethod
    def compute_id(fields: dict[str, Any]) -> str:
        return digest_id({k: v for k, v in fields.items() if k != "result_id"})

    @classmethod
    def seal(cls, **fields: Any) -> AnalysisResult:
        """Build a result and compute its `result_id`."""
        draft = cls.model_construct(result_id="0" * 32, **fields)
        return cls(**{**fields, "result_id": cls.compute_id(draft.model_dump(mode="json"))})
