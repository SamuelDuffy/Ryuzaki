"""Matched conversation windows for one dyad (roadmap ER08): EXPERIMENTAL, descriptive only.

The case analysis builds, for an ordered pair of accounts with explicit reply links (the focal
account replying to the partner), the early and late windows of Codex's exploratory protocol:
two matched replies per window, each with the partner message it replies to and a matched
third-party control message from the same conversation. It reports which rule excluded a dyad,
the coverage of the selection and, per window and role, the pooled Phase 09 writing-feature
values of the window's messages.

It never computes a difference between roles or windows, a score, an interval, a test or a
significance verdict, and it never states that anyone influenced, accommodated to or is anyone.
Topic and exposure alternatives are stated with every result (`ALTERNATIVES`).
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .evidence import AnalysisResult, MessageRef, Timestamp, _Frozen

ACCOMMODATION_PAYLOAD_VERSION: Literal["accommodation-windows-v1"] = "accommodation-windows-v1"
ACCOMMODATION_FEATURE = "accommodation_windows"

MessageExclusionReason = Literal[
    "quoted_lines", "undated", "assumed_time", "length_out_of_range", "no_conversation"
]
ReplyExclusionReason = Literal[
    "focal_message_excluded",
    "partner_message_excluded",
    "partner_in_other_conversation",
    "conversation_too_small",
    "parent_not_earlier",
    "dyad_already_matched_in_conversation",
    "no_matched_control",
]
DyadExclusionReason = Literal[
    "no_explicit_replies",
    "no_matched_reply",
    "fewer_than_four_matched_replies",
    "gap_below_minimum",
    "repeated_text",
]
DyadStatus = Literal["windows_built", "excluded"]
WindowName = Literal["early", "late"]
Role = Literal["focal", "partner", "control"]
RuleState = Literal["passed", "failed", "not_reached"]
FeatureUnavailable = Literal["not_applicable", "language_not_declared", "language_not_supported"]

FEATURES: tuple[str, ...] = (
    "fw_pronoun",
    "initial_capital_message",
    "terminal_exclaim",
    "token_count",
)
"""The protocol's four predeclared coordinates, as Phase 09 writing-feature rows."""

ALTERNATIVES: tuple[str, ...] = (
    "Topic: the conversations in the early and late windows can differ in subject, and subject "
    "moves these features for every writer in a conversation.",
    "Exposure: replies quote, echo or answer the partner's wording, and how much the focal "
    "account saw of the partner's writing between the windows is not measured.",
    "Time and platform: conversation phase, interface changes and the partner's own changes "
    "between the windows move the same features.",
    "Selection: these windows are a selected subset of the dyad's replies; other replies were "
    "excluded by the rules listed with them.",
)
SCOPE_STATEMENT = (
    "Descriptive selection of matched conversation windows. It makes no causal, influence, "
    "identity, authorship or accommodation claim and no significance verdict."
)
NOT_CLAIMED: tuple[str, ...] = (
    "causal influence",
    "accommodation",
    "identity",
    "authorship",
    "significance",
)
GATE = (
    "Not validated: Codex's exploratory pilot found no clear partner-specific change and left "
    "topic and exposure unresolved; a larger fresh set with explicit conversation links, "
    "matching and lead/lag placebo tests is required before any claim."
)
"""The unmet HANDOFF gate in one sentence (the pilot's numbers are read from its results file
in Settings > Methods and validation, never from here)."""


class SelectionRules(_Frozen):
    """The ported rules, echoed with every result (and in its config digest)."""

    source: Literal["experiments/forensic_research/accommodation (Codex ER08 protocol)"] = (
        "experiments/forensic_research/accommodation (Codex ER08 protocol)"
    )
    revision: str = Field(min_length=1, max_length=20)
    quote_prefixes: tuple[str, ...]
    min_words: int = Field(ge=1)
    max_words: int = Field(ge=1)
    min_conversation_messages: int = Field(ge=1)
    control_length_ratio: tuple[float, float]
    min_matched_replies: int = Field(ge=1)
    replies_per_window: int = Field(ge=1)
    min_gap_days: int = Field(ge=0)
    include_assumed: bool
    not_applied: tuple[str, ...] = (
        "One dyad per account and conversation across a pooled sample (a research-sample rule).",
        "Profile distances, the partner-minus-control contrast, intervals and shuffle tests.",
    )


class ReasonCount(_Frozen):
    reason: str = Field(min_length=1, max_length=60)
    count: int = Field(ge=1)


class AccommodationCoverage(_Frozen):
    """What the selection considered and why things were left out."""

    n_messages: int = Field(ge=0)
    n_messages_eligible: int = Field(ge=0)
    messages_excluded: tuple[ReasonCount, ...] = ()
    n_explicit_replies: int = Field(ge=0)
    """Replies whose native target resolves to another account's message in scope."""
    n_dyads_considered: int = Field(ge=0)
    """Ordered (focal, partner) account pairs with at least one explicit reply."""
    n_dyads_windows_built: int = Field(ge=0)
    dyads_excluded: tuple[ReasonCount, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> AccommodationCoverage:
        if self.n_messages_eligible + sum(r.count for r in self.messages_excluded) != (
            self.n_messages
        ):
            raise ValueError("message counts must partition the messages")
        if self.n_dyads_windows_built + sum(r.count for r in self.dyads_excluded) != (
            self.n_dyads_considered
        ):
            raise ValueError("dyad counts must partition the dyads considered")
        return self


class DyadSummary(_Frozen):
    dyad_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    file_id: str
    focal_account_ref: str = Field(pattern=r"^[0-9a-f]{32}$")
    focal_label: str = Field(max_length=300)
    partner_account_ref: str = Field(pattern=r"^[0-9a-f]{32}$")
    partner_label: str = Field(max_length=300)
    status: DyadStatus
    excluded_by: DyadExclusionReason | None = None
    n_explicit_replies: int = Field(ge=0)
    n_matched_replies: int = Field(ge=0)
    replies_excluded: tuple[ReasonCount, ...] = ()
    gap_days: float | None = Field(default=None, ge=0)
    """Days from the last early reply to the first late reply, when four replies exist."""

    @model_validator(mode="after")
    def _check(self) -> DyadSummary:
        if (self.status == "excluded") != (self.excluded_by is not None):
            raise ValueError("an excluded dyad names its rule; a built one names none")
        if self.n_matched_replies + sum(r.count for r in self.replies_excluded) != (
            self.n_explicit_replies
        ):
            raise ValueError("reply counts must partition the dyad's explicit replies")
        return self


class RuleCheck(_Frozen):
    rule: Literal[
        "explicit_replies",
        "matched_replies",
        "four_matched_replies",
        "minimum_gap",
        "distinct_texts",
    ]
    state: RuleState
    observed: float | None = None
    """The count or days the rule was checked against (None when not reached)."""
    required: float | None = None


class WindowMessage(_Frozen):
    role: Role
    ref: MessageRef
    account_ref: str = Field(pattern=r"^[0-9a-f]{32}$")
    conversation_ref: str = Field(pattern=r"^[0-9a-f]{32}$")
    timestamp: Timestamp
    reply_index: int = Field(ge=0)
    """Which matched reply of the dyad (time order) this message belongs to."""


class MatchedReplyRow(_Frozen):
    reply_index: int = Field(ge=0)
    window: WindowName | None
    """None: a matched reply between the windows (not selected)."""
    conversation_ref: str = Field(pattern=r"^[0-9a-f]{32}$")
    focal: MessageRef
    partner: MessageRef
    control: MessageRef
    control_account_ref: str = Field(pattern=r"^[0-9a-f]{32}$")
    focal_time: Timestamp


class ExcludedReply(_Frozen):
    focal: MessageRef
    reason: ReplyExclusionReason
    timestamp: Timestamp


class FeatureValue(_Frozen):
    """One Phase 09 row pooled over one role's messages in one window."""

    feature: str = Field(min_length=1, max_length=60)
    units: str = Field(max_length=60)
    window: WindowName
    role: Role
    numerator: float | None
    denominator: float | None
    value: float | None
    unavailable: FeatureUnavailable | None = None

    @model_validator(mode="after")
    def _check(self) -> FeatureValue:
        if (self.value is None) != (self.unavailable is not None):
            raise ValueError("a missing value names why")
        return self


class AccommodationWindow(_Frozen):
    window: WindowName
    messages: tuple[WindowMessage, ...]
    n_conversations: int = Field(ge=0)


class _Claim(_Frozen):
    scope_of_claim: Literal["descriptive_only"] = "descriptive_only"
    statement: str = SCOPE_STATEMENT
    not_claimed: tuple[str, ...] = NOT_CLAIMED
    alternatives: tuple[str, ...] = ALTERNATIVES
    gate: str = GATE

    @model_validator(mode="after")
    def _fixed(self) -> _Claim:
        if (self.statement, self.not_claimed, self.alternatives, self.gate) != (
            SCOPE_STATEMENT,
            NOT_CLAIMED,
            ALTERNATIVES,
            GATE,
        ):
            raise ValueError("the claim statement, alternatives and gate are fixed")
        return self


class AccommodationPayload(_Claim):
    """The dyads in scope with their status and the coverage of the selection."""

    payload_version: Literal["accommodation-windows-v1"] = ACCOMMODATION_PAYLOAD_VERSION
    rules: SelectionRules
    coverage: AccommodationCoverage
    dyads: tuple[DyadSummary, ...]


class AccommodationDyadPayload(_Claim):
    """One dyad: the rule trace, every matched or excluded reply, and the two windows."""

    payload_version: Literal["accommodation-windows-v1"] = ACCOMMODATION_PAYLOAD_VERSION
    rules: SelectionRules
    dyad: DyadSummary
    trace: tuple[RuleCheck, ...]
    replies: tuple[MatchedReplyRow, ...]
    excluded_replies: tuple[ExcludedReply, ...]
    windows: tuple[AccommodationWindow, ...]
    features: tuple[FeatureValue, ...]
    language: str | None = None

    @model_validator(mode="after")
    def _check(self) -> AccommodationDyadPayload:
        if (self.dyad.status == "windows_built") != bool(self.windows):
            raise ValueError("windows exist exactly when the dyad was not excluded")
        return self


class AccommodationResult(AnalysisResult):
    """`AnalysisResult` with the dyad-list payload typed."""

    payload: AccommodationPayload  # type: ignore[assignment]


class AccommodationDyadResult(AnalysisResult):
    """`AnalysisResult` with the one-dyad payload typed."""

    payload: AccommodationDyadPayload  # type: ignore[assignment]
