"""Evidence-channel inspection contracts (roadmap Phase 07, case side): descriptive only.

A result is an `AnalysisResult` (feature `evidence_channels`, class `observed_fact`) whose
payload is an `EvidenceChannelsPayload`: for every message in the scope, which evidence channels
the source states, and how many messages in the scope have each one.

Channels and the facts they reuse (nothing is recomputed, compared or combined):
- `lexical_text`: the message's text eligibility (Phase 01 `TextEligibility`, the same rule the
  comparison uses); the text itself is never read here.
- `timing`: the Phase 01 `Timestamp` with its status (explicit, assumed or unknown), exactly as
  the Timeline places it.
- `reply_structure`: the Phase 01 `ReplyLink` the source states, and how many messages of the
  same exhibit reply to this one through a resolved link (the Thread view's children).
- `media_attachments`: the RP06 attachment entries the exhibit's context reader links to this
  message by native id, or why the reader states none.

A channel is "available" for a message only when the source states it: an eligible text, a
known time (explicit or assumed), a resolved reply in either direction, or at least one linked
attachment. Absence is reported with its reason, never as zero. There is no similarity, score,
likelihood ratio, weight or threshold anywhere in this contract: channels are inspected one by
one, never fused (Phase 07 gate unmet, see docs/notes/P07.md).
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .context import AttachmentEntry
from .evidence import (
    AccountRef,
    AnalysisResult,
    ConversationRef,
    MessageRef,
    ReplyLink,
    TextEligibility,
    Timestamp,
    _Frozen,
)

EVIDENCE_CHANNELS_FEATURE = "evidence_channels"
EVIDENCE_CHANNELS_PAYLOAD_VERSION: Literal["evidence-channels-v1"] = "evidence-channels-v1"

ChannelName = Literal["lexical_text", "timing", "reply_structure", "media_attachments"]
CHANNELS: tuple[ChannelName, ...] = (
    "lexical_text",
    "timing",
    "reply_structure",
    "media_attachments",
)

AttachmentSupport = Literal["available", "unsupported_by_reader", "context_unreadable"]
"""Whether the exhibit's context reader can state attachments: it reads them, the importer has
no context reader, or the exhibit's bytes could not be read for context."""

ChannelState = Literal[
    # lexical_text
    "text_eligible",
    "text_excluded",
    # timing
    "time_explicit",
    "time_assumed",
    "time_unknown",
    # reply_structure
    "reply_resolved",
    "replied_to_only",
    "reply_ambiguous",
    "reply_target_missing",
    "reply_not_stated",
    # media_attachments
    "attachments_linked",
    "attachments_none_linked",
    "attachments_unsupported_by_reader",
    "attachments_context_unreadable",
]

_AVAILABLE_STATES: frozenset[str] = frozenset(
    {
        "text_eligible",
        "time_explicit",
        "time_assumed",
        "reply_resolved",
        "replied_to_only",
        "attachments_linked",
    }
)


def state_available(state: ChannelState) -> bool:
    """Whether a channel state means the source states that channel for the message."""
    return state in _AVAILABLE_STATES


class ChannelStates(_Frozen):
    """One message's state in each channel."""

    lexical_text: ChannelState
    timing: ChannelState
    reply_structure: ChannelState
    media_attachments: ChannelState

    def get(self, channel: ChannelName) -> ChannelState:
        value: ChannelState = getattr(self, channel)
        return value

    def available(self) -> tuple[ChannelName, ...]:
        return tuple(c for c in CHANNELS if state_available(self.get(c)))


class ChannelItem(_Frozen):
    """One message's channels, with the facts they come from (metadata only, never text)."""

    ref: MessageRef
    account: AccountRef
    account_label: str = Field(max_length=300)
    conversation: ConversationRef | None = None
    timestamp: Timestamp
    text: TextEligibility
    reply: ReplyLink | None = None
    n_replies_received: int = Field(ge=0)
    """Messages of the same exhibit whose reply resolves to this one."""
    attachment_support: AttachmentSupport
    attachments: tuple[AttachmentEntry, ...] = ()
    states: ChannelStates
    available: tuple[ChannelName, ...]

    @model_validator(mode="after")
    def _check(self) -> ChannelItem:
        if any(a.parent != self.ref for a in self.attachments):
            raise ValueError("an item lists only its own linked attachments")
        if self.attachment_support != "available" and self.attachments:
            raise ValueError("no attachments without a context reader")
        if self.available != self.states.available():
            raise ValueError("available channels must follow the states")
        return self


class StateCount(_Frozen):
    state: ChannelState
    count: int = Field(ge=0)


class ChannelCoverage(_Frozen):
    """How many messages in the scope have one channel, and the state of the others."""

    channel: ChannelName
    n_available: int = Field(ge=0)
    n_messages: int = Field(ge=0)
    states: tuple[StateCount, ...]

    @model_validator(mode="after")
    def _check(self) -> ChannelCoverage:
        if sum(s.count for s in self.states) != self.n_messages:
            raise ValueError("state counts must add up to the messages")
        if self.n_available != sum(s.count for s in self.states if state_available(s.state)):
            raise ValueError("available count must follow the states")
        return self


class PatternCount(_Frozen):
    """Messages with exactly this set of available channels."""

    channels: tuple[ChannelName, ...]
    count: int = Field(ge=1)


ChannelFilter = Literal["available", "missing"]


class EvidenceChannelsPayload(_Frozen):
    payload_version: Literal["evidence-channels-v1"] = EVIDENCE_CHANNELS_PAYLOAD_VERSION
    n_messages: int = Field(ge=0)
    """Messages in the scope (every readable exhibit, undated included)."""
    channels: tuple[ChannelCoverage, ...]
    patterns: tuple[PatternCount, ...]
    """Availability patterns in the scope, most frequent first."""
    filter_channel: ChannelName | None = None
    filter: ChannelFilter | None = None
    n_items: int = Field(ge=0)
    """Messages that pass the filter (all of the scope without one)."""
    offset: int = Field(ge=0)
    items: tuple[ChannelItem, ...]

    @model_validator(mode="after")
    def _check(self) -> EvidenceChannelsPayload:
        if tuple(c.channel for c in self.channels) != CHANNELS:
            raise ValueError("every channel is reported once, in order")
        if sum(p.count for p in self.patterns) != self.n_messages:
            raise ValueError("patterns must add up to the messages")
        if (self.filter is None) != (self.filter_channel is None):
            raise ValueError("a filter names its channel")
        if self.n_items > self.n_messages or self.offset + len(self.items) > self.n_items:
            raise ValueError("the page exceeds the filtered messages")
        return self


class EvidenceChannelsResult(AnalysisResult):
    """`AnalysisResult` with the channel payload typed (same JSON and `result_id`)."""

    payload: EvidenceChannelsPayload  # type: ignore[assignment]
