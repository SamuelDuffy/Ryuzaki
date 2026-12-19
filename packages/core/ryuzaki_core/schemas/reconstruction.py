"""Conversation reconstruction contracts (roadmap Phase 08, first slice).

Two or more exports of the same conversation are reconciled into one partial chronology. What
each export observed stays separate from what the reconstruction infers:

- An **occurrence** is one parsed message of one exhibit (a Phase 01 `MessageRef`): observed.
- A **record** groups occurrences. Occurrences are grouped only by an equal native message id
  inside a **grounded namespace**: the adapter read the conversation id from the export itself
  (the first supported format is the DiscordChatExporter channel id). A record seen in one
  exhibit is an observed fact; a record that joins exhibits is an inference, and lists every
  check it rests on (`RecordCheck`). Occurrences whose contents, times, accounts or reply
  targets disagree are kept as a `conflict` record: the group says only that they share an id.
  An examiner decision (`ReconstructionDecision`) can join or split occurrences; it is an
  examiner assertion with its audit position.
- Repeated content without a shared proven id is never joined: it is listed as an unresolved
  `PossibleDuplicate`, even when the labels and the text match.
- Time: a record's observed times, or bounds inferred from the source order of exports whose
  dated rows are in time order (each bound cites the neighbouring occurrence). Bounds are
  withheld when no such export gives one or when exports disagree. Nothing is interpolated.
- Replies resolve by native id inside the namespace. A reply whose target lies in another
  exhibit is an inference and cites both ends; an absent target is kept as `target_missing`
  with the originating occurrences. Absent messages are never created.

Nothing here holds message text or display labels: refs, native ids, exhibit labels, account
refs, codes and counts only. Uncertainty is stated as checks, bases and intervals, never as a
probability.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from .evidence import (
    DIGEST_ID_PATTERN,
    EVIDENCE_FILE_ID_PATTERN,
    AnalysisResult,
    CaseSnapshot,
    MessageRef,
    ObservationClass,
    Timestamp,
    _Frozen,
)

RECONSTRUCTION_FEATURE = "conversation_reconstruction"
RECONSTRUCTION_PAYLOAD_VERSION: Literal["reconstruction-v1"] = "reconstruction-v1"
RECORDS_MAX = 5000
"""Records one result may hold. A larger scope is `unavailable` (`too_many_records`): narrow
it by exhibit."""
POSSIBLE_DUPLICATES_MAX = 500
ORDER_CONFLICTS_MAX = 500
DECISIONS_MAX = 500
DECISION_REFS_MAX = 50
NATIVE_ID_MAX = 300

NamespaceState = Literal["grounded", "no_conversation_id", "format_not_supported", "unavailable"]
"""Per exhibit: `grounded` when the adapter read the conversation id from the export; otherwise
why its native ids join nothing across exhibits."""
SourceOrder = Literal["chronological", "not_chronological", "undetermined"]
"""Whether an exhibit's dated rows are in time order (`undetermined`: fewer than two dated
rows). Only a chronological export's order bounds an undated record."""
RecordKind = Literal["single", "combined", "conflict", "examiner_combined", "examiner_split"]
CheckName = Literal["native_id", "payload", "time", "account", "reply_target", "one_per_exhibit"]
CheckResult = Literal["agree", "differ", "not_comparable"]
RecordTimeStatus = Literal["explicit", "assumed", "conflicting", "bounded", "unknown"]
TimeWithheld = Literal[
    "no_chronological_source", "no_dated_neighbour", "bounds_disagree", "source_unavailable"
]
ReplyStatus = Literal[
    "resolved_same_exhibit", "resolved_across_exhibits", "ambiguous", "target_missing"
]
DuplicateReason = Literal["same_content_no_shared_id"]
DuplicateStatus = Literal["unresolved", "examiner_distinct"]
DecisionKind = Literal["same_record", "distinct_records"]
DecisionBasis = Literal["acquisition_record", "case_documents", "examiner_knowledge", "other"]
"""Why the examiner decides (a code: free text stays out of the result and the trail)."""
DecisionState = Literal["active", "stale"]
DecisionStaleReason = Literal["source_deleted", "revision_incompatible"]


class ReconstructionExhibit(_Frozen):
    """One scoped exhibit and how far its records can be reconciled."""

    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    importer: str = Field(min_length=1, max_length=64)
    state: NamespaceState
    namespace: str | None = Field(default=None, max_length=NATIVE_ID_MAX + 40)
    """`discord:channel:<id>` when grounded."""
    n_messages: int = Field(ge=0)
    n_native_ids: int = Field(ge=0)
    source_order: SourceOrder

    @model_validator(mode="after")
    def _check(self) -> ReconstructionExhibit:
        if (self.state == "grounded") != (self.namespace is not None):
            raise ValueError("only a grounded exhibit names a namespace")
        return self


class Occurrence(_Frozen):
    """One observed message of one exhibit (metadata only)."""

    ref: MessageRef
    native_message_id: str | None = Field(default=None, max_length=NATIVE_ID_MAX)
    account_ref: str = Field(pattern=DIGEST_ID_PATTERN)
    timestamp: Timestamp
    reply_to: str | None = Field(default=None, max_length=NATIVE_ID_MAX)


class RecordCheck(_Frozen):
    """One comparison across a record's occurrences."""

    name: CheckName
    result: CheckResult


class RecordTime(_Frozen):
    """When a record happened, and how that is known. `earliest`/`latest` are the observed
    times (equal for a point; apart for `conflicting`), or the inferred bounds (`bounded`:
    after `earliest`, before `latest`; either may be open). `cited` are the occurrences a bound
    rests on."""

    status: RecordTimeStatus
    earliest: datetime | None = None
    latest: datetime | None = None
    basis: Literal["observed", "source_order", "none"]
    cited: tuple[MessageRef, ...] = ()
    withheld: TimeWithheld | None = None

    @model_validator(mode="after")
    def _check(self) -> RecordTime:
        if self.status == "unknown":
            if self.earliest or self.latest or self.withheld is None:
                raise ValueError("an unknown time has no bounds and says why")
        elif self.withheld is not None:
            raise ValueError("only an unknown time is withheld")
        observed = self.status in ("explicit", "assumed", "conflicting")
        if observed and (self.earliest is None or self.latest is None or self.basis != "observed"):
            raise ValueError("an observed time has both ends")
        if self.status == "bounded" and (
            self.basis != "source_order"
            or not self.cited
            or (self.earliest, self.latest) == (None, None)
        ):
            raise ValueError("a bound cites the occurrences it rests on")
        if self.earliest and self.latest and self.earliest > self.latest:
            raise ValueError("earliest after latest")
        return self


class RecordReply(_Frozen):
    """A reply the record's occurrences state, resolved by native id in the namespace."""

    native_target_id: str = Field(min_length=1, max_length=NATIVE_ID_MAX)
    status: ReplyStatus
    target_record_id: str | None = Field(default=None, pattern=DIGEST_ID_PATTERN)
    observation_class: ObservationClass
    """`observed_fact` in one exhibit; `derived_measurement` when it crosses exhibits."""
    cited: tuple[MessageRef, ...] = Field(min_length=1)
    """The originating occurrences, then (resolved) the target's occurrences."""
    target_conflicting: bool = False
    after_target: bool | None = None
    """Whether the reply is dated after its target (None: not comparable). False is a
    chronology conflict to review, not a correction."""

    @model_validator(mode="after")
    def _check(self) -> RecordReply:
        resolved = self.status.startswith("resolved")
        if resolved != (self.target_record_id is not None):
            raise ValueError("only a resolved reply names its target")
        return self


class ReconstructedRecord(_Frozen):
    record_id: str = Field(pattern=DIGEST_ID_PATTERN)
    position: int = Field(ge=0)
    """Place in the partial chronology (ties and overlaps keep exhibit and row order)."""
    kind: RecordKind
    observation_class: ObservationClass
    namespace: str | None = Field(default=None, max_length=NATIVE_ID_MAX + 40)
    native_message_id: str | None = Field(default=None, max_length=NATIVE_ID_MAX)
    occurrences: tuple[Occurrence, ...] = Field(min_length=1)
    checks: tuple[RecordCheck, ...] = ()
    exhibits: tuple[str, ...] = Field(min_length=1)
    sources: tuple[str, ...] = Field(min_length=1)
    """ER09 distinct upstream sources of `exhibits` (duplicates, stored derivatives and the
    examiner's active derivation links followed upstream)."""
    time: RecordTime
    order_after_previous: Literal["determined", "overlaps", "first"]
    """Whether this record's time interval lies after the previous one's (`overlaps`: the order
    between the two is not established by time)."""
    reply: RecordReply | None = None
    decision_ids: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> ReconstructedRecord:
        joined = len({o.ref.file_id for o in self.occurrences}) > 1 or len(self.occurrences) > 1
        if self.kind == "single" and joined:
            raise ValueError("a single record has one occurrence")
        if self.kind.startswith("examiner") != bool(self.decision_ids):
            raise ValueError("an examiner record names its decisions")
        if self.kind == "conflict" and not any(c.result == "differ" for c in self.checks):
            raise ValueError("a conflict names the check that differs")
        return self


class PossibleDuplicate(_Frozen):
    """Records in different exhibits with equal content and account label but no shared proven
    id. Never joined: the examiner decides."""

    group_id: str = Field(pattern=DIGEST_ID_PATTERN)
    record_ids: tuple[str, ...] = Field(min_length=2)
    refs: tuple[MessageRef, ...] = Field(min_length=2)
    reason: DuplicateReason
    status: DuplicateStatus
    decision_ids: tuple[str, ...] = ()


class OrderConflict(_Frozen):
    """Two records whose relative order differs between two exhibits' rows."""

    record_a: str = Field(pattern=DIGEST_ID_PATTERN)
    record_b: str = Field(pattern=DIGEST_ID_PATTERN)
    a_first_in: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    b_first_in: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)


class ReconstructionDecision(_Frozen):
    """An examiner's decision on occurrences, as stored and audited."""

    decision_id: str = Field(pattern=DIGEST_ID_PATTERN)
    kind: DecisionKind
    refs: tuple[MessageRef, ...] = Field(min_length=2, max_length=DECISION_REFS_MAX)
    basis: DecisionBasis
    declared_seq: int = Field(ge=0)
    state: DecisionState
    stale_reason: DecisionStaleReason | None = None

    @model_validator(mode="after")
    def _check(self) -> ReconstructionDecision:
        if (self.state == "stale") != (self.stale_reason is not None):
            raise ValueError("a stale decision says why")
        return self


class ReconstructionDecisionRequest(_Frozen):
    kind: DecisionKind
    refs: tuple[MessageRef, ...] = Field(min_length=2, max_length=DECISION_REFS_MAX)
    basis: DecisionBasis


class ReconstructionCounts(_Frozen):
    """Original observations beside the reconstructed sequence (never added together)."""

    n_observations: int = Field(ge=0)
    n_records: int = Field(ge=0)
    n_single: int = Field(ge=0)
    n_combined: int = Field(ge=0)
    n_conflict: int = Field(ge=0)
    n_examiner: int = Field(ge=0)
    n_possible_duplicates: int = Field(ge=0)
    n_order_conflicts: int = Field(ge=0)
    n_time_unknown: int = Field(ge=0)
    n_time_bounded: int = Field(ge=0)
    n_replies: int = Field(ge=0)
    n_replies_across: int = Field(ge=0)
    n_replies_missing: int = Field(ge=0)


class ReconstructionPayload(_Frozen):
    payload_version: Literal["reconstruction-v1"] = RECONSTRUCTION_PAYLOAD_VERSION
    exhibits: tuple[ReconstructionExhibit, ...]
    records: tuple[ReconstructedRecord, ...] = Field(max_length=RECORDS_MAX)
    possible_duplicates: tuple[PossibleDuplicate, ...] = Field(
        default=(), max_length=POSSIBLE_DUPLICATES_MAX
    )
    order_conflicts: tuple[OrderConflict, ...] = Field(default=(), max_length=ORDER_CONFLICTS_MAX)
    decisions: tuple[ReconstructionDecision, ...] = Field(default=(), max_length=DECISIONS_MAX)
    counts: ReconstructionCounts
    limits: str


class ReconstructionResult(AnalysisResult):
    """`conversation_reconstruction`, `derived_measurement`."""

    payload: ReconstructionPayload | None = None  # type: ignore[assignment]


class CaseReconstructionResponse(_Frozen):
    snapshot: CaseSnapshot
    result: ReconstructionResult
