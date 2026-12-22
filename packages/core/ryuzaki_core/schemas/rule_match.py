"""Local Sigma and YARA rule matching contracts (competitor gap 13, LE04/LE07/LE08).

A *rule profile* is a versioned, read-only bundle of examiner-written rules for one engine:

- `sigma`: rules evaluated by Ryuzaki's own bounded Sigma subset against ONE exported log
  schema (`ryuzaki-process-jsonl-v1`, process-creation events as JSON Lines);
- `yara`: rules compiled by the pinned `yara-python` engine and run over a bounded set of
  exhibit bytes.

A profile is imported once and never edited: a change is a new version. Each rule keeps its id,
its declared status, the SHA-256 of its text and whether it loaded (or why it was refused).

A run of a profile over chosen exhibits states, per exhibit, whether it was scanned (or why
not: unsupported format, resource limit, timeout, bytes not read) and, per rule and exhibit,
match / no_match / not_evaluated. A match is an `examiner_review_candidate` with byte offsets
into the original exhibit: never a finding, a verdict or an attribution. Nothing here holds a
record value, matched bytes or message text: only ids, hashes, codes, counts and offsets.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from .evidence import (
    DIGEST_ID_PATTERN,
    EVIDENCE_FILE_ID_PATTERN,
    SHA256_PATTERN,
    AnalysisResult,
    _Frozen,
)

RULE_MATCH_PAYLOAD_VERSION: Literal["rule-match-v1"] = "rule-match-v1"
RULE_MATCH_FEATURE = "rule_match"
RULE_PROFILE_FORMAT: Literal["ryuzaki-rule-profile-v1"] = "ryuzaki-rule-profile-v1"
SIGMA_LOG_SCHEMA: Literal["ryuzaki-process-jsonl-v1"] = "ryuzaki-process-jsonl-v1"
PROFILE_NAME_MAX = 100
PROFILE_VERSION_MAX = 40
RULE_PROFILES_MAX = 20
RULES_PER_PROFILE_MAX = 100
RULE_ID_MAX = 128
RULE_TITLE_MAX = 200

RuleEngine = Literal["sigma", "yara"]
DeclaredStatus = Literal["stable", "test", "experimental", "deprecated", "unsupported"]
"""The rule author's own status (Sigma's vocabulary; a YARA rule's `status` meta)."""
RuleLoadStatus = Literal["loaded", "refused"]
RuleRefusal = Literal[
    "missing_id",
    "invalid_id",
    "duplicate_id",
    "missing_title",
    "invalid_status",
    "declared_unsupported",
    "logsource_mismatch",
    "invalid_detection",
    "keywords",
    "unknown_field",
    "unsupported_modifier",
    "unsupported_value",
    "unsupported_condition",
    "unknown_selection",
    "too_complex",
    "rule_too_long",
    "module_import",
    "include",
    "syntax_error",
    "rule_count",
]
"""Why a rule did not load. Codes only: the rule text is never echoed in an error."""
TargetStatus = Literal[
    "scanned", "unsupported_format", "resource_limit", "timeout", "not_read", "engine_error"
]
TargetReason = Literal[
    "not_utf8",
    "malformed_record",
    "nested_value",
    "unknown_field",
    "missing_required_field",
    "no_records",
    "target_bytes",
    "total_bytes",
    "line_bytes",
    "records",
    "evaluations",
    "timeout",
    "source_unavailable",
    "engine_error",
]
Outcome = Literal["match", "no_match", "not_evaluated"]
CitationKind = Literal["record", "string"]
ReviewState = Literal["examiner_review_candidate"]


class RuleEngineInfo(_Frozen):
    """The engine a profile was compiled with, or a run used. A run refuses a profile whose
    recorded engine differs from the one now installed."""

    engine: RuleEngine
    name: str = Field(min_length=1, max_length=40)
    """`ryuzaki-sigma-subset` or `yara-python`."""
    version: str = Field(min_length=1, max_length=20)
    library_version: str | None = Field(default=None, max_length=20)
    """libyara's version for `yara-python`; None for the Sigma subset."""


class RuleLimits(_Frozen):
    """Resource limits of a run. A profile may declare tighter values than the engine's
    ceilings, never looser ones; they are part of the profile's hash."""

    max_targets: int = Field(ge=1)
    max_target_bytes: int = Field(ge=1)
    max_total_bytes: int = Field(ge=1)
    max_line_bytes: int = Field(ge=1)
    max_records: int = Field(ge=1)
    max_evaluations: int = Field(ge=1)
    """Sigma: records x loaded rules of one exhibit."""
    max_candidates: int = Field(ge=1)
    max_citations: int = Field(ge=1)
    """Per candidate: string offsets (YARA) are capped and the cap is stated."""
    timeout_seconds: int = Field(ge=1)
    """YARA's own per-exhibit scan timeout (a backstop; the byte limits are deterministic)."""


class RuleInfo(_Frozen):
    ordinal: int = Field(ge=0)
    """Position in the profile's `rules` list."""
    rule_id: str | None = Field(default=None, max_length=RULE_ID_MAX)
    """Sigma: the rule's `id`. YARA: the rule identifier. None when the rule has none."""
    title: str | None = Field(default=None, max_length=RULE_TITLE_MAX)
    declared_status: DeclaredStatus | None = None
    rule_sha256: str = Field(pattern=SHA256_PATTERN)
    """Sigma: SHA-256 of the rule's canonical JSON. YARA: SHA-256 of its source as written."""
    load_status: RuleLoadStatus
    refusal: RuleRefusal | None = None

    @model_validator(mode="after")
    def _check(self) -> RuleInfo:
        if (self.load_status == "refused") != (self.refusal is not None):
            raise ValueError("a refused rule says why, a loaded one does not")
        if self.load_status == "loaded" and self.rule_id is None:
            raise ValueError("a loaded rule has an id")
        return self


class RuleProfileInfo(_Frozen):
    profile_id: str = Field(pattern=DIGEST_ID_PATTERN)
    name: str = Field(min_length=1, max_length=PROFILE_NAME_MAX)
    version: str = Field(min_length=1, max_length=PROFILE_VERSION_MAX)
    format: Literal["ryuzaki-rule-profile-v1"]
    engine: RuleEngineInfo
    log_schema: Literal["ryuzaki-process-jsonl-v1"] | None = None
    """Sigma profiles only: the one exported log schema their rules are evaluated against."""
    file_sha256: str = Field(pattern=SHA256_PATTERN)
    """SHA-256 of the profile file as imported."""
    limits: RuleLimits
    rules: tuple[RuleInfo, ...] = Field(min_length=1, max_length=RULES_PER_PROFILE_MAX)
    n_loaded: int = Field(ge=0)
    imported_at: datetime

    @model_validator(mode="after")
    def _check(self) -> RuleProfileInfo:
        if (self.engine.engine == "sigma") != (self.log_schema is not None):
            raise ValueError("a Sigma profile names its log schema; a YARA profile does not")
        if self.n_loaded != sum(1 for r in self.rules if r.load_status == "loaded"):
            raise ValueError("n_loaded counts the loaded rules")
        if [r.ordinal for r in self.rules] != list(range(len(self.rules))):
            raise ValueError("rules are listed in profile order")
        return self


class MatchCitation(_Frozen):
    """Where in the original exhibit bytes a match is: a whole record (Sigma) or one string
    instance (YARA). Offsets are 0-based byte offsets into the exhibit as kept."""

    kind: CitationKind
    byte_offset: int = Field(ge=0)
    byte_length: int = Field(ge=0)
    line: int | None = Field(default=None, ge=1)
    """Sigma: 1-based line of the record."""
    record_index: int | None = Field(default=None, ge=0)
    """Sigma: 0-based ordinal of the record among the exhibit's records."""
    string_id: str | None = Field(default=None, max_length=RULE_ID_MAX)
    """YARA: the rule's string identifier (`$a`)."""
    selections: tuple[str, ...] = ()
    """Sigma: the rule's selections that held for the record."""
    fields: tuple[str, ...] = ()
    """Sigma: the schema fields those selections test (names only, never values)."""

    @model_validator(mode="after")
    def _check(self) -> MatchCitation:
        record = self.kind == "record"
        if record != (self.line is not None and self.record_index is not None):
            raise ValueError("a record citation has its line and record index")
        if record == (self.string_id is not None):
            raise ValueError("a string citation names its string; a record one does not")
        if not record and (self.selections or self.fields):
            raise ValueError("selections and fields are Sigma record citations only")
        return self


class RuleCandidate(_Frozen):
    """A rule matched an exhibit: a candidate for the examiner to review in the original."""

    candidate_id: str = Field(pattern=DIGEST_ID_PATTERN)
    review: ReviewState = "examiner_review_candidate"
    rule_ordinal: int = Field(ge=0)
    rule_id: str = Field(min_length=1, max_length=RULE_ID_MAX)
    rule_sha256: str = Field(pattern=SHA256_PATTERN)
    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    file_sha256: str = Field(pattern=SHA256_PATTERN)
    n_hits: int = Field(ge=0)
    """Matching records (Sigma) or string instances (YARA); 0 for a YARA rule whose condition
    holds without a string (e.g. `filesize`)."""
    citations: tuple[MatchCitation, ...] = ()
    """The first `limits.max_citations` hits in byte order."""
    citations_truncated: bool = False

    @model_validator(mode="after")
    def _check(self) -> RuleCandidate:
        if self.citations_truncated != (self.n_hits > len(self.citations)):
            raise ValueError("citations are truncated exactly when hits exceed them")
        if len(self.citations) > self.n_hits:
            raise ValueError("more citations than hits")
        return self


class RuleTarget(_Frozen):
    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    file_sha256: str = Field(pattern=SHA256_PATTERN)
    n_bytes: int = Field(ge=0)
    status: TargetStatus
    reason: TargetReason | None = None
    reason_line: int | None = Field(default=None, ge=1)
    """For a record-format refusal: the first line that failed (the line, never its text)."""
    n_records: int | None = Field(default=None, ge=0)
    """Sigma: records read when the exhibit was scanned."""
    n_candidates: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _check(self) -> RuleTarget:
        if (self.status == "scanned") != (self.reason is None):
            raise ValueError("an exhibit that was not scanned says why")
        if self.status != "scanned" and self.n_candidates:
            raise ValueError("only a scanned exhibit has candidates")
        return self


class RuleOutcome(_Frozen):
    rule_ordinal: int = Field(ge=0)
    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    outcome: Outcome


class RuleRunPayload(_Frozen):
    payload_version: Literal["rule-match-v1"] = RULE_MATCH_PAYLOAD_VERSION
    profile: RuleProfileInfo
    engine: RuleEngineInfo
    """The engine installed now (equal to the profile's when the run is not unavailable)."""
    targets: tuple[RuleTarget, ...]
    outcomes: tuple[RuleOutcome, ...]
    """One per loaded rule and requested exhibit, in rule then exhibit order."""
    candidates: tuple[RuleCandidate, ...]
    candidates_truncated: bool = False
    """The run reached `limits.max_candidates`: later matches are `not_evaluated`."""


class RuleRunResult(AnalysisResult):
    """`AnalysisResult` with the rule-run payload typed (same JSON and `result_id`)."""

    payload: RuleRunPayload  # type: ignore[assignment]
