"""Evidence-first review of case notes (agent investigator: "Evidence-first review of case notes").

An investigation job runs in two passes.

1. **Evidence pass.** The agent reads authorized case evidence only, through AI-1's read-only
   tools. When it ends, its cited findings, search scope and snapshot are frozen as an
   `EvidencePassFreeze` with a content digest (`freeze_digest`). Notes are unreachable from
   the tools during this pass: the notes tools exist only in the second pass and refuse every
   call until a freeze is stored (enforced on the server, not in the browser).
2. **Reconciliation.** Only after the freeze, and only under an explicit `NotesAuthorization`
   recorded on the job (purpose, role, sources, exhibits), the agent compares the frozen
   findings with the case's prior records: the case notes, the examiner's artifact notes, case
   findings and hypothesis observations. Each comparison is a `ReconciliationRow` marked
   `already_recorded`, `independently_supported`, `contradicted` or `not_addressed`, with the
   source references on both sides.

An authorization is frozen once given and names only sources and exhibits; the agent cannot
widen it. Retrieval, results and spans are limited to the authorized case, role, purpose,
sources and exhibits. No tool returns note text or a snippet: the notes tools return record
ids, revisions, artifact references, content hashes and character offsets. `not_addressed`
only says the accessible records lack a match; it is not a finding that something was missed.

Every row is a comparison, not a verdict. A reconciliation never changes the frozen evidence
pass, never marks a lead verified and never edits a note.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .artifacts import ArtifactRef
from .evidence import (
    DIGEST_ID_PATTERN,
    EVIDENCE_CASE_ID_PATTERN,
    EVIDENCE_FILE_ID_PATTERN,
    SHA256_PATTERN,
    _Frozen,
    digest_id,
    exhibit_number,
)
from .investigation import (
    EXHIBITS_MAX,
    LEAD_ID_PATTERN,
    QUERIES_MAX,
    REFS_MAX,
    AgentSpec,
    InvestigationToolCall,
    JobStatus,
    LeadStatus,
)

NOTES_REVIEW_SCHEMA_VERSION: Literal["investigation-notes-v1"] = "investigation-notes-v1"
NOTES_TOOL_SCHEMA_VERSION: Literal["investigation-notes-tools-v1"] = "investigation-notes-tools-v1"

LEADS_MAX = 999
ROWS_MAX = 2000
PRIOR_RECORDS_MAX = 1000
ROW_ID_PATTERN = r"^R[1-9][0-9]{0,3}$"
RECORD_ID_PATTERN = r"^(notes|[0-9a-f]{32}|[0-9a-f]{32}:O[1-9][0-9]{0,2})$"
"""`notes` (the case notes document), a finding or artifact-note id, or `<matrix_id>:O<n>`."""

NotesPurpose = Literal["reconcile_with_notes"]
"""The one purpose a note read may serve: reconciling a frozen evidence pass."""
NOTES_PURPOSE: NotesPurpose = "reconcile_with_notes"

NotesRole = Literal["case_examiner"]
"""The role the authorization was given in. The workspace has one user and no principals, so
the role is recorded and checked but cannot tell two people apart."""
NOTES_ROLE: NotesRole = "case_examiner"

NoteSource = Literal["case_notes", "artifact_notes", "findings", "hypotheses"]
"""`case_notes`: the case's notes document. `artifact_notes`: the examiner's notes anchored to
artifacts (RP05). `findings`: case findings. `hypotheses`: observations of ER04 matrices."""
NOTE_SOURCES: tuple[NoteSource, ...] = ("case_notes", "artifact_notes", "findings", "hypotheses")

PriorRecordKind = Literal["case_notes", "artifact_note", "finding", "hypothesis_observation"]

ReconciliationState = Literal[
    "already_recorded", "independently_supported", "contradicted", "not_addressed"
]

ReconciliationBasis = Literal[
    "shared_citation",
    "copies_counted_independent",
    "cites_contrary_record",
    "other_matching_record",
    "note_mentions_query",
    "no_prior_record",
    "no_evidence_finding",
]
"""Why a row has its state (the deterministic baseline's rules, docs/notes/AI-notes-review.md):

- `shared_citation` (already recorded): the prior record cites an artifact the lead cites.
- `copies_counted_independent` (contradicted): the prior record cites two or more artifacts the
  evidence pass found to be one text (the same content hash) as separate support.
- `cites_contrary_record` (contradicted): the prior record cites, beside the lead's own
  citations, a record the evidence pass holds as contrary (co-temporal and not corroborating).
- `other_matching_record` (independently supported): the prior record cites a record that
  matches the lead's search but that the lead does not cite.
- `note_mentions_query` (already recorded): the note contains every term of the lead's query.
- `no_prior_record` (not addressed): no accessible prior record matches the lead.
- `no_evidence_finding` (not addressed): no frozen lead matches the prior record.
"""

_STATE_OF_BASIS: dict[str, str] = {
    "shared_citation": "already_recorded",
    "note_mentions_query": "already_recorded",
    "copies_counted_independent": "contradicted",
    "cites_contrary_record": "contradicted",
    "other_matching_record": "independently_supported",
    "no_prior_record": "not_addressed",
    "no_evidence_finding": "not_addressed",
}

NotesToolName = Literal["prior_records", "notes_search"]

NotesToolOutcome = Literal[
    "ok",
    "refused_phase",
    "refused_purpose",
    "refused_out_of_scope",
    "refused_snapshot_changed",
    "refused_budget",
    "invalid_request",
    "unavailable",
]
"""`refused_phase`: no frozen evidence pass is stored for the job (the first pass is running or
never ran), so no note may be read. `refused_purpose`: the authorization is missing, or not for
this purpose, role, case or job. `refused_out_of_scope`: a source or exhibit the authorization
does not name. Every `refused_*` outcome performed no read."""

ReconciliationStatus = Literal["completed", "inconclusive", "failed"]
ReconciliationReason = Literal["snapshot_changed", "budget_exhausted", "agent_unavailable"]


def _exhibits(v: tuple[str, ...]) -> tuple[str, ...]:
    for fid in v:
        if not isinstance(fid, str) or not re.match(EVIDENCE_FILE_ID_PATTERN, fid):
            raise ValueError("exhibits must be exhibit ids (E<n>)")
    if len(set(v)) != len(v):
        raise ValueError("exhibits must be unique")
    return tuple(sorted(v, key=exhibit_number))


class NotesAuthorization(_Frozen):
    """The examiner's explicit, recorded permission for the second pass to read notes."""

    schema_version: Literal["investigation-notes-v1"] = NOTES_REVIEW_SCHEMA_VERSION
    authorization_id: str = Field(pattern=DIGEST_ID_PATTERN)
    job_id: str = Field(pattern=DIGEST_ID_PATTERN)
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    purpose: NotesPurpose
    role: NotesRole
    sources: tuple[NoteSource, ...] = Field(min_length=1, max_length=len(NOTE_SOURCES))
    exhibits: tuple[str, ...] = Field(min_length=1, max_length=EXHIBITS_MAX)
    """Notes and records are read only where they refer to these exhibits (a subset of the
    job's authorized exhibits). The case notes document refers to no exhibit: it is read when
    `case_notes` is a source."""
    authorized_at: str = Field(min_length=1, max_length=40)

    @field_validator("sources")
    @classmethod
    def _sources(cls, v: tuple[NoteSource, ...]) -> tuple[NoteSource, ...]:
        if len(set(v)) != len(v):
            raise ValueError("sources must be unique")
        return tuple(s for s in NOTE_SOURCES if s in v)

    @field_validator("exhibits")
    @classmethod
    def _exhibits_sorted(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        return _exhibits(v)


class FrozenLead(_Frozen):
    """One lead of the evidence pass as frozen: its digest and the refs it cites."""

    lead_id: str = Field(pattern=LEAD_ID_PATTERN)
    status: LeadStatus
    draft_digest: str = Field(pattern=DIGEST_ID_PATTERN)
    cited: tuple[ArtifactRef, ...] = Field(default=(), max_length=2 * REFS_MAX)
    """Observed facts and supporting refs, deduplicated, in the draft's order."""
    contrary: tuple[ArtifactRef, ...] = Field(default=(), max_length=REFS_MAX)


class EvidencePassFreeze(_Frozen):
    """The first pass's cited findings, search scope and snapshot, frozen before any note is
    read. `freeze_digest` is the digest of every other field except `frozen_at`."""

    schema_version: Literal["investigation-notes-v1"] = NOTES_REVIEW_SCHEMA_VERSION
    job_id: str = Field(pattern=DIGEST_ID_PATTERN)
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    snapshot_id: str = Field(pattern=DIGEST_ID_PATTERN)
    authorized_exhibits: tuple[str, ...] = Field(min_length=1, max_length=EXHIBITS_MAX)
    agent: AgentSpec
    queries_sha256: tuple[str, ...] = Field(default=(), max_length=QUERIES_MAX)
    """The search scope: the SHA-256 of each query the pass searched, in order (never text)."""
    run_status: JobStatus
    tool_calls_sha256: str = Field(pattern=SHA256_PATTERN)
    leads: tuple[FrozenLead, ...] = Field(default=(), max_length=LEADS_MAX)
    frozen_at: str = Field(min_length=1, max_length=40)
    freeze_digest: str = Field(pattern=DIGEST_ID_PATTERN)

    @field_validator("queries_sha256")
    @classmethod
    def _hashes(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        if any(not re.match(SHA256_PATTERN, h) for h in v):
            raise ValueError("queries are recorded by SHA-256")
        return v

    @model_validator(mode="after")
    def _digest_matches(self) -> EvidencePassFreeze:
        if any(r.case_id != self.case_id for x in self.leads for r in (*x.cited, *x.contrary)):
            raise ValueError("every frozen ref must belong to the job's case")
        if self.freeze_digest != freeze_digest_of(self):
            raise ValueError("the freeze digest does not match its content")
        return self


def freeze_digest_of(freeze: EvidencePassFreeze | dict[str, object]) -> str:
    """The digest of a freeze's content: every field but `frozen_at` and `freeze_digest`."""
    raw = freeze.model_dump(mode="json") if isinstance(freeze, EvidencePassFreeze) else freeze
    return digest_id({k: v for k, v in raw.items() if k not in ("frozen_at", "freeze_digest")})


def build_freeze(**fields: object) -> EvidencePassFreeze:
    """An `EvidencePassFreeze` from its fields, with its digest computed."""
    probe = EvidencePassFreeze.model_construct(**fields)  # type: ignore[arg-type]
    content = probe.model_dump(mode="json", warnings=False)
    return EvidencePassFreeze.model_validate({**fields, "freeze_digest": freeze_digest_of(content)})


class PriorRecordRef(_Frozen):
    """One prior record as the notes tools return it: ids, refs and hashes, never its text."""

    kind: PriorRecordKind
    record_id: str = Field(pattern=RECORD_ID_PATTERN)
    revision: int = Field(ge=0)
    refs: tuple[ArtifactRef, ...] = Field(default=(), max_length=REFS_MAX)
    """The record's references inside the authorized exhibits (others are left out)."""
    content_sha256: str = Field(pattern=SHA256_PATTERN)
    """SHA-256 of the record's content at the revision read (a later edit changes it)."""
    span_start: int | None = Field(default=None, ge=0)
    span_end: int | None = Field(default=None, ge=0)
    """For a note matched by a query: the first match's half-open character range."""

    @model_validator(mode="after")
    def _consistent(self) -> PriorRecordRef:
        if (self.span_start is None) != (self.span_end is None):
            raise ValueError("a span has a start and an end")
        if (
            self.span_start is not None
            and self.span_end is not None
            and self.span_end <= self.span_start
        ):
            raise ValueError("a span is not empty")
        if self.kind == "case_notes" and (self.record_id != "notes" or self.refs):
            raise ValueError("the case notes document is record `notes` and cites no artifact")
        if self.kind == "hypothesis_observation" and ":" not in self.record_id:
            raise ValueError("a hypothesis observation is `<matrix_id>:O<n>`")
        if self.kind in ("finding", "artifact_note") and len(self.record_id) != 32:
            raise ValueError("a finding or artifact note is named by its id")
        return self

    def key(self) -> str:
        return f"{self.kind}:{self.record_id}"


class ReconciliationRow(_Frozen):
    """One comparison of a frozen evidence finding with a prior record."""

    row_id: str = Field(pattern=ROW_ID_PATTERN)
    state: ReconciliationState
    basis: ReconciliationBasis
    lead_id: str | None = Field(default=None, pattern=LEAD_ID_PATTERN)
    evidence_refs: tuple[ArtifactRef, ...] = Field(default=(), max_length=2 * REFS_MAX)
    """The lead's refs the comparison rests on (evidence side)."""
    prior: PriorRecordRef | None = None
    prior_refs: tuple[ArtifactRef, ...] = Field(default=(), max_length=REFS_MAX)
    """The prior record's refs the comparison rests on (notes side)."""

    @model_validator(mode="after")
    def _sides(self) -> ReconciliationRow:
        if _STATE_OF_BASIS[self.basis] != self.state:
            raise ValueError(f"basis {self.basis} does not give state {self.state}")
        has_lead, has_prior = self.lead_id is not None, self.prior is not None
        if self.state == "not_addressed":
            if has_lead == has_prior:
                raise ValueError("a not-addressed row has exactly one side")
            if self.basis == "no_prior_record" and not has_lead:
                raise ValueError("no_prior_record names the lead")
            if self.basis == "no_evidence_finding" and not has_prior:
                raise ValueError("no_evidence_finding names the prior record")
        elif not (has_lead and has_prior):
            raise ValueError("a comparison names both the lead and the prior record")
        if self.prior is None and self.prior_refs:
            raise ValueError("prior refs need a prior record")
        if self.lead_id is None and self.evidence_refs:
            raise ValueError("evidence refs need a lead")
        return self


class NotesToolCall(_Frozen):
    """One logged notes tool call: counts and digests only, never a query or note text."""

    seq: int = Field(ge=1)
    tool: NotesToolName
    tool_schema_version: Literal["investigation-notes-tools-v1"] = NOTES_TOOL_SCHEMA_VERSION
    params_sha256: str = Field(pattern=SHA256_PATTERN)
    sources: tuple[NoteSource, ...] = Field(default=(), max_length=len(NOTE_SOURCES))
    outcome: NotesToolOutcome
    n_records_returned: int = Field(ge=0)
    n_bytes_returned: int = Field(ge=0)
    result_digest: str | None = Field(default=None, pattern=DIGEST_ID_PATTERN)


class NotesReconciliation(_Frozen):
    """The second pass: the comparisons, both tool-call logs and what was read, by digest."""

    schema_version: Literal["investigation-notes-v1"] = NOTES_REVIEW_SCHEMA_VERSION
    job_id: str = Field(pattern=DIGEST_ID_PATTERN)
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    snapshot_id: str = Field(pattern=DIGEST_ID_PATTERN)
    freeze_digest: str = Field(pattern=DIGEST_ID_PATTERN)
    authorization_id: str = Field(pattern=DIGEST_ID_PATTERN)
    agent: AgentSpec
    status: ReconciliationStatus
    reason: ReconciliationReason | None = None
    evidence_tool_calls: tuple[InvestigationToolCall, ...] = ()
    notes_tool_calls: tuple[NotesToolCall, ...] = ()
    rows: tuple[ReconciliationRow, ...] = Field(default=(), max_length=ROWS_MAX)
    n_prior_records: int = Field(ge=0)
    """Distinct prior records the notes tools returned."""
    prior_records_digest: str | None = Field(default=None, pattern=DIGEST_ID_PATTERN)
    """Digest of the returned records' kinds, ids, revisions and content hashes."""
    reconciled_at: str = Field(min_length=1, max_length=40)

    @model_validator(mode="after")
    def _consistent(self) -> NotesReconciliation:
        if (self.status == "completed") != (self.reason is None):
            raise ValueError("only a completed reconciliation has no reason")
        if self.status != "completed" and self.rows:
            raise ValueError("an unfinished reconciliation keeps no rows")
        ids = [r.row_id for r in self.rows]
        if len(set(ids)) != len(ids):
            raise ValueError("row ids are unique")
        if any(
            r.case_id != self.case_id
            for row in self.rows
            for r in (*row.evidence_refs, *row.prior_refs)
        ):
            raise ValueError("every ref must belong to the job's case")
        return self

    def counts(self) -> dict[str, int]:
        out = dict.fromkeys(
            ("already_recorded", "independently_supported", "contradicted", "not_addressed"), 0
        )
        for r in self.rows:
            out[r.state] += 1
        return out
