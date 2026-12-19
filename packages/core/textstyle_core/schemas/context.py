"""Context view contracts (review platform RP06): threads, attachments, contacts and calls.

A thread result is an `AnalysisResult` (feature `message_thread`, class `observed_fact`) whose
payload is a `ThreadPayload`: the selected message's conversation inside its own exhibit, in
evidence order, with the Phase 01 `ReplyLink` of each message, its resolved children, the
Phase 05 recipients an email states and the attachments the source serializes.

A contacts result (feature `case_contacts`, `observed_fact`) lists exhibit-scoped contact
records and explicit call records.

Rules (all observed source metadata, never identity claims):
- Every link resolves by native id inside one verified namespace, the exhibit
  (`exhibit:E#`), exactly like `ReplyLink`. One candidate links; several stay ambiguous; none
  stays missing. Nothing is matched by name, time or position across records.
- An attachment names its parent message by the parent's native id. It links only when exactly
  one imported message of the exhibit has that id.
- A contact is one exhibit-scoped account key (the Phase 01 / Phase 05 account ref: the label,
  or the lowercased address for email). The same name in another exhibit is another contact and
  is only reported as `same_label_elsewhere`; a name with several native user ids, or a display
  name several addresses use, is marked ambiguous. No contact is ever merged.
- Fields the source has but no reader interprets are counted in `unsupported_fields`.

Nothing here holds message text. Labels, display names and attachment file names are case
data returned only to authorized case views and never logged.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .evidence import (
    DIGEST_ID_PATTERN,
    EVIDENCE_FILE_ID_PATTERN,
    SHA256_PATTERN,
    AccountRef,
    AnalysisResult,
    MessageRef,
    ReplyLink,
    Timestamp,
    _Frozen,
)
from .relationships import RecipientField

CONTEXT_PAYLOAD_VERSION: Literal["context-v1"] = "context-v1"
THREAD_ITEMS_MAX = 500
"""A thread lists at most this many messages, a window that holds the selected one
(`n_items` still counts all of them)."""

NativeIdStatus = Literal["unique", "duplicate", "absent"]
"""A message's native id inside its exhibit: held by this message only, by several, or none."""
AttachmentBasis = Literal["mime_part", "telegram_media", "discord_attachment"]
AttachmentLink = Literal["linked", "parent_ambiguous", "parent_not_imported", "parent_id_absent"]
"""`linked`: exactly one imported message has the parent's native id. `parent_ambiguous`:
several do. `parent_not_imported`: the parent record exists in the source but is not an
imported message (for example a photo with no text). `parent_id_absent`: the parent record
has no native id, so nothing can be resolved."""
ContentStatus = Literal["in_source", "referenced", "not_included"]
"""`in_source`: the bytes are inside the exhibit (a MIME part; size and hash are of the decoded
bytes). `referenced`: the export names a file kept outside the exhibit. `not_included`: the
export says the file was not exported."""
SupportStatus = Literal["available", "unsupported_by_reader"]
ThreadBasis = Literal["email_thread", "reply_links", "single_message"]
"""`email_thread`: the messages the email importer groups in one thread (References root, else
In-Reply-To, else subject). `reply_links`: the messages joined to the selected one through
resolved native reply ids. `single_message`: the message has no resolved reply link."""
ContactAmbiguity = Literal["name_has_several_native_ids", "display_name_shared"]
CallBasis = Literal["telegram_phone_call", "discord_call"]


class UnsupportedField(_Frozen):
    """A source field present in this exhibit that no context reader interprets."""

    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    name: str = Field(min_length=1, max_length=60)
    n_records: int = Field(ge=1)


class ExhibitContextSupport(_Frozen):
    """What the exhibit's context reader can state (never inferred from absence)."""

    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    importer: str = Field(min_length=1, max_length=64)
    attachments: SupportStatus
    calls: SupportStatus
    native_user_ids: SupportStatus
    recipients: SupportStatus


class AttachmentEntry(_Frozen):
    attachment_id: str = Field(pattern=DIGEST_ID_PATTERN)
    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    source_item: int = Field(ge=0)
    """The parent record's position in the source as the context reader walks it (0-based)."""
    ordinal: int = Field(ge=0)
    """Position among the parent record's attachments."""
    basis: AttachmentBasis
    parent_native_id: str | None = Field(default=None, max_length=300)
    link: AttachmentLink
    parent: MessageRef | None = None
    n_candidates: int = Field(ge=0)
    filename: str | None = Field(default=None, max_length=300)
    media_type: str | None = Field(default=None, max_length=120)
    content: ContentStatus
    n_bytes: int | None = Field(default=None, ge=0)
    sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)

    @model_validator(mode="after")
    def _check(self) -> AttachmentEntry:
        if (self.link == "linked") != (self.parent is not None):
            raise ValueError("only a linked attachment has a parent ref")
        expected = {"linked": 1, "parent_not_imported": 0, "parent_id_absent": 0}.get(self.link)
        if expected is not None and self.n_candidates != expected:
            raise ValueError("candidate count does not match the link status")
        if self.link == "parent_ambiguous" and self.n_candidates < 2:
            raise ValueError("an ambiguous parent has two or more candidates")
        if (self.link == "parent_id_absent") != (self.parent_native_id is None):
            raise ValueError("only a parent without a native id has no parent id")
        if self.sha256 is not None and self.content != "in_source":
            raise ValueError("only bytes inside the exhibit have a hash")
        return self


class ThreadRecipient(_Frozen):
    """One explicit recipient the email states (Phase 05 data, the same exhibit-scoped key)."""

    account: AccountRef
    address: str = Field(min_length=1, max_length=320)
    fields: tuple[RecipientField, ...] = Field(min_length=1)
    display_name: str | None = Field(default=None, max_length=300)


class ThreadItem(_Frozen):
    ref: MessageRef
    account: AccountRef
    account_label: str = Field(max_length=300)
    timestamp: Timestamp
    native_message_id: str | None = Field(default=None, max_length=300)
    native_id_status: NativeIdStatus
    reply: ReplyLink | None = None
    """The Phase 01 reply link, unchanged: `target_missing` is a missing parent."""
    children: tuple[MessageRef, ...] = ()
    """Messages whose reply resolves to this one, in evidence order."""
    depth: int = Field(ge=0)
    """Resolved reply steps from the nearest listed ancestor (0: none listed)."""
    selected: bool = False
    recipients: tuple[ThreadRecipient, ...] | None = None
    """None when the message states no recipient header (or the importer reads none)."""
    n_unreadable_recipients: int = Field(default=0, ge=0)
    attachments: tuple[AttachmentEntry, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> ThreadItem:
        if (self.native_message_id is None) != (self.native_id_status == "absent"):
            raise ValueError("a native id status of absent means no native id")
        if any(a.parent != self.ref for a in self.attachments):
            raise ValueError("an item lists only its own linked attachments")
        return self


class ThreadPayload(_Frozen):
    payload_version: Literal["context-v1"] = CONTEXT_PAYLOAD_VERSION
    focus: MessageRef
    namespace: str = Field(min_length=1, max_length=80)
    basis: ThreadBasis
    native_conversation_id: str | None = Field(default=None, max_length=300)
    items: tuple[ThreadItem, ...] = Field(max_length=THREAD_ITEMS_MAX)
    n_items: int = Field(ge=1)
    n_missing_parents: int = Field(ge=0)
    n_ambiguous_parents: int = Field(ge=0)
    unlinked_attachments: tuple[AttachmentEntry, ...] = ()
    """Attachments of this thread's source records that do not link to one imported message."""
    support: ExhibitContextSupport
    unsupported_fields: tuple[UnsupportedField, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> ThreadPayload:
        if sum(i.selected for i in self.items) != 1:
            raise ValueError("a thread lists the selected message once")
        if self.n_items < len(self.items):
            raise ValueError("listed items exceed the thread")
        if any(a.link == "linked" for a in self.unlinked_attachments):
            raise ValueError("an unlinked attachment is not linked")
        return self


class ThreadResult(AnalysisResult):
    """`AnalysisResult` with the thread payload typed (same JSON and `result_id`)."""

    payload: ThreadPayload  # type: ignore[assignment]


class ContactRecord(_Frozen):
    contact_id: str = Field(pattern=DIGEST_ID_PATTERN)
    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    namespace: str = Field(min_length=1, max_length=80)
    importer: str = Field(min_length=1, max_length=64)
    account: AccountRef
    label: str = Field(max_length=320)
    display_names: tuple[str, ...] = ()
    native_ids: tuple[str, ...] = ()
    """Native user ids the source states for this label (Telegram `from_id`, Discord author)."""
    ambiguity: tuple[ContactAmbiguity, ...] = ()
    n_sent: int = Field(ge=0)
    n_to: int = Field(ge=0)
    n_cc: int = Field(ge=0)
    n_bcc: int = Field(ge=0)
    n_calls: int = Field(ge=0)
    same_label_elsewhere: tuple[str, ...] = ()
    """Other exhibits with a contact of the same label or display name. Reported, never merged."""
    merge_basis: Literal["none"] = "none"


class CallRecord(_Frozen):
    call_id: str = Field(pattern=DIGEST_ID_PATTERN)
    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    source_item: int = Field(ge=0)
    basis: CallBasis
    native_id: str | None = Field(default=None, max_length=300)
    native_time: str | None = Field(default=None, max_length=64)
    """As written in the source."""
    timestamp: Timestamp
    caller: AccountRef | None = None
    caller_label: str | None = Field(default=None, max_length=300)
    duration_s: int | None = Field(default=None, ge=0)
    """Only when the source states a duration (never computed)."""
    outcome: str | None = Field(default=None, max_length=40)
    """The source's own outcome value (for example Telegram `discard_reason`), as written."""
    ended_native_time: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def _check(self) -> CallRecord:
        if (self.caller is None) != (self.caller_label is None):
            raise ValueError("a caller ref and its label come together")
        return self


class ContactsPayload(_Frozen):
    payload_version: Literal["context-v1"] = CONTEXT_PAYLOAD_VERSION
    contacts: tuple[ContactRecord, ...]
    calls: tuple[CallRecord, ...]
    support: tuple[ExhibitContextSupport, ...]
    unsupported_fields: tuple[UnsupportedField, ...] = ()
    time_scope: Literal["all_observations"] = "all_observations"
    """Counts cover every record of the scoped exhibits; the date range does not apply."""


class ContactsResult(AnalysisResult):
    payload: ContactsPayload  # type: ignore[assignment]
