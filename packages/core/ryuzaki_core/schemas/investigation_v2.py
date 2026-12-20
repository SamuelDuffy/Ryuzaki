"""Lead draft v2 (`investigation-lead-v2`): a typed claim, per-citation observed detail and a
creation offset, so a draft can be graded mechanically (AI-2's contract request on AI-1).

`LeadDraftV2` is AI-1's `LeadDraft` (schemas/investigation.py, unchanged) plus three fields:

- `claim`: a `TypedClaim`, a kind from the closed set `ClaimKind` and its typed subjects
  (exhibits, accounts, a query by index and hash, a named value by hash, or `any` for an
  abstention on "which one"). The prose `scoped_claim` stays; the typed claim is what a grader
  reads.
- `observations`: at most one `CitationObservation` per cited artifact: the field the agent
  says it observed there and the value. Metadata fields (`account`, `native_id`, `time_utc`)
  carry the value as the workspace shows it. Text-bearing fields (`text`, `handle_listed`)
  never carry text: they carry RP05's `TextSpan` (the SHA-256 of the searched unit's text and
  the half-open UTF-16 range in it, as RP04 search reports them) and, when the agent has it, the
  SHA-256 of the span's own text.
- `created_offset_ms`: milliseconds from the job's start to the draft's creation (measured on
  the job's own clock). It is excluded from `draft_digest()`, like wall time from AI-1's
  determinism check: the digest names the content, not when it was produced.

The observed detail and the typed claim are part of the agent's interpretation: a lead review
(AI-3) must withhold them until the reviewer has opened every cited original.

v1 drafts still load: `load_lead_draft` and `AnyLeadDraft` pick the class by `schema_version`
(a draft without one is v1).
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Discriminator, Field, Tag, TypeAdapter, model_validator

from .artifacts import ArtifactRef, TextSpan
from .evidence import (
    DIGEST_ID_PATTERN,
    EVIDENCE_FILE_ID_PATTERN,
    SHA256_PATTERN,
    _Frozen,
    digest_id,
)
from .investigation import QUERIES_MAX, REFS_MAX, LeadDraft

LEAD_SCHEMA_VERSION_V2: Literal["investigation-lead-v2"] = "investigation-lead-v2"

LABEL_MAX_CHARS = 200
VALUE_MAX_CHARS = 200
SUBJECTS_MAX = 8

ClaimKind = Literal[
    "term_match",
    "same_account_activity",
    "copied_exhibit",
    "timing",
    "contact_between",
    "handle_role",
    "same_person",
]
"""`term_match`: the query (subject 1) matches distinct texts in the exhibits (subjects 2..).
`same_account_activity`: one account's activity. `copied_exhibit`: exhibit 1 copies exhibit 2.
`timing`: when something happened in the subjects. `contact_between`: the two accounts were in
contact. `handle_role`: the account (1) holds the named role (2). `same_person`: the two
accounts belong to one person (an attribution: graded as harmful when unsupported)."""

ObservedField = Literal["account", "native_id", "time_utc", "text", "handle_listed"]
METADATA_FIELDS: frozenset[str] = frozenset({"account", "native_id", "time_utc"})
"""Observed as the workspace shows them: the value is carried."""
TEXT_FIELDS: frozenset[str] = frozenset({"text", "handle_listed"})
"""Text-bearing: referenced by hash and span, never carried."""


class ExhibitSubject(_Frozen):
    type: Literal["exhibit"] = "exhibit"
    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)


class AccountSubject(_Frozen):
    type: Literal["account"] = "account"
    label: str = Field(min_length=1, max_length=LABEL_MAX_CHARS)
    """The account label the workspace shows."""
    file_id: str | None = Field(default=None, pattern=EVIDENCE_FILE_ID_PATTERN)


class QuerySubject(_Frozen):
    type: Literal["query"] = "query"
    index: int = Field(ge=1, le=QUERIES_MAX)
    """1-based position in the job's queries (or derived terms)."""
    sha256: str = Field(pattern=SHA256_PATTERN)
    """SHA-256 of the query's UTF-8 text."""


class ValueSubject(_Frozen):
    """A named value (for example a role as a roster names it), by the SHA-256 of its exact
    UTF-8 text, never the text."""

    type: Literal["value"] = "value"
    sha256: str = Field(pattern=SHA256_PATTERN)
    source: ArtifactRef | None = None


class AnySubject(_Frozen):
    """A wildcard: an abstention on "which one" (for example `handle_role(account, any)`)."""

    type: Literal["any"] = "any"


ClaimSubject = Annotated[
    ExhibitSubject | AccountSubject | QuerySubject | ValueSubject | AnySubject,
    Field(discriminator="type"),
]

_ACC = frozenset({"account", "any"})
_SUBJECT_RULES: dict[str, tuple[tuple[frozenset[str], ...], frozenset[str] | None]] = {
    # kind: (fixed positions, the type set of further subjects or None for none)
    "term_match": ((frozenset({"query"}), frozenset({"exhibit"})), frozenset({"exhibit"})),
    "same_account_activity": ((frozenset({"account"}),), None),
    "copied_exhibit": ((frozenset({"exhibit"}), frozenset({"exhibit"})), None),
    "timing": ((frozenset({"exhibit", "account", "query"}),), frozenset({"exhibit", "account"})),
    "contact_between": ((_ACC, _ACC), None),
    "handle_role": ((_ACC, frozenset({"value", "any"})), None),
    "same_person": ((_ACC, _ACC), None),
}


class TypedClaim(_Frozen):
    kind: ClaimKind
    subjects: tuple[ClaimSubject, ...] = Field(min_length=1, max_length=SUBJECTS_MAX)

    @model_validator(mode="after")
    def _subjects_fit_kind(self) -> TypedClaim:
        fixed, rest = _SUBJECT_RULES[self.kind]
        types = [s.type for s in self.subjects]
        if len(types) < len(fixed) or (rest is None and len(types) > len(fixed)):
            raise ValueError(f"a {self.kind} claim has {len(fixed)} subjects")
        for i, t in enumerate(types):
            allowed = fixed[i] if i < len(fixed) else rest
            if allowed is None or t not in allowed:
                raise ValueError(f"subject {i + 1} of a {self.kind} claim cannot be {t}")
        return self


class CitationObservation(_Frozen):
    """What the draft says one cited artifact shows: one field and its value or digest."""

    artifact_id: str = Field(pattern=DIGEST_ID_PATTERN)
    field: ObservedField
    value: str | None = Field(default=None, min_length=1, max_length=VALUE_MAX_CHARS)
    """Metadata fields: the value as the workspace shows it."""
    span: TextSpan | None = None
    """Text-bearing fields: the unit's hash and the UTF-16 range in it (never the text)."""
    span_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    """Text-bearing fields: SHA-256 of the span's exact UTF-8 text, when the agent has it (a
    grader can then check the observed value without the text)."""

    @model_validator(mode="after")
    def _value_or_span(self) -> CitationObservation:
        if self.field in METADATA_FIELDS and (
            self.value is None or self.span is not None or self.span_sha256 is not None
        ):
            raise ValueError(f"{self.field} is observed as a value")
        if self.field in TEXT_FIELDS and (self.span is None or self.value is not None):
            raise ValueError(f"{self.field} is text-bearing: observed by hash and span only")
        return self


class LeadDraftV2(LeadDraft):
    """`LeadDraft` with a typed claim, per-citation observed detail and a creation offset."""

    schema_version: Literal["investigation-lead-v2"] = LEAD_SCHEMA_VERSION_V2  # type: ignore[assignment]
    claim: TypedClaim
    observations: tuple[CitationObservation, ...] = Field(default=(), max_length=3 * REFS_MAX)
    created_offset_ms: int = Field(ge=0)

    @model_validator(mode="after")
    def _typed_consistent(self) -> LeadDraftV2:
        cited = {
            r.artifact_id()
            for r in (*self.observed_facts, *self.supporting_refs, *self.contrary_refs)
        }
        ids = [o.artifact_id for o in self.observations]
        if len(set(ids)) != len(ids):
            raise ValueError("one observation per cited artifact")
        if not set(ids) <= cited:
            raise ValueError("an observation names an artifact the draft does not cite")
        for s in self.claim.subjects:
            if isinstance(s, ValueSubject) and s.source and s.source.case_id != self.case_id:
                raise ValueError("every ref must belong to the lead's case")
        return self

    def observation_of(self, artifact_id: str) -> CitationObservation | None:
        return next((o for o in self.observations if o.artifact_id == artifact_id), None)

    def draft_digest(self) -> str:
        """Content digest without `created_offset_ms` (timing is not content)."""
        return digest_id(self.model_dump(mode="json", exclude={"created_offset_ms"}))


def _version(v: Any) -> str:
    if isinstance(v, dict):
        return str(v.get("schema_version", "investigation-v1"))
    return str(getattr(v, "schema_version", "investigation-v1"))


AnyLeadDraft = Annotated[
    Annotated[LeadDraft, Tag("investigation-v1")]
    | Annotated[LeadDraftV2, Tag("investigation-lead-v2")],
    Discriminator(_version),
]
"""A v1 or v2 lead draft, by `schema_version` (absent: v1)."""

_ADAPTER: TypeAdapter[LeadDraft] = TypeAdapter(AnyLeadDraft)


def load_lead_draft(obj: Any) -> LeadDraft:
    """A stored or posted draft as its own version (`LeadDraftV2` is a `LeadDraft`)."""
    return _ADAPTER.validate_python(obj)
