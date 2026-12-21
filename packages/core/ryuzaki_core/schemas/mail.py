"""Mail and container contracts (FF08): mailbox records, MIME part ancestry, bounded archive
listings and the safe HTML view.

Everything here is source metadata read from the exhibit's own bytes: byte spans, part paths,
content types, declared file names, sizes and hashes. No body text and no subject is held. A
pointer (`MailPointer`) names one part or archive member by its exact ancestry inside one
exhibit: the mailbox record, the MIME part path, then the chain of archive member indexes.

Limits are explicit (`MailLimits`) and every place a limit stopped reading says so
(`MemberReadState`, `ArchiveListing.limits_hit`); nothing unread is reported as absent.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from .evidence import EVIDENCE_FILE_ID_PATTERN, SHA256_PATTERN, MessageRef, _Frozen

MAIL_READER_VERSION = "1"

ContainerProfile = Literal["mbox", "eml", "pst", "ost", "zip", "gzip", "7z", "rar", "tar"]
SupportStatus = Literal["read", "unsupported"]
PathIssue = Literal[
    "absolute",
    "parent_traversal",
    "backslash",
    "drive_letter",
    "nul_byte",
    "control_character",
    "empty",
    "duplicate_name",
]
"""Why a member name would be unsafe to extract as written. The name is listed, never used."""
MemberReadState = Literal[
    "read",
    "directory",
    "encrypted",
    "over_member_limit",
    "over_ratio_limit",
    "over_total_limit",
    "depth_limit",
    "member_count_limit",
    "unsupported_method",
    "crc_mismatch",
    "truncated",
]
"""`read`: the member's bytes were read and hashed. Every other state names why not; an
`encrypted` member is never decrypted and no password is tried."""
ArchiveStatus = Literal["read", "truncated", "unreadable"]
PartRole = Literal["body_plain", "body_html", "attachment", "inline", "embedded_message", "other"]
NotImportedReason = Literal["no_sender", "no_plain_body", "empty_after_cleaning", "not_imported"]
"""Why a mailbox record has no message row: the email importer reads the plain-text body of a
message with a From address. `not_imported`: the exhibit was not added as a message exhibit."""


class MailLimits(_Frozen):
    max_depth: int = 3
    """Archives nested deeper than this are listed but not opened."""
    max_members_per_archive: int = 500
    max_members_total: int = 2000
    max_member_bytes: int = 8 * 1024 * 1024
    """A member larger than this (declared or actual) is not read."""
    max_ratio: int = 100
    """A member whose declared size exceeds its compressed size by more than this is not read."""
    max_read_bytes_total: int = 64 * 1024 * 1024
    """Decompressed bytes read per exhibit inspection, across every archive."""
    max_parts_per_record: int = 200
    max_records: int = 5000
    max_html_bytes: int = 1024 * 1024
    max_inline_image_bytes: int = 2 * 1024 * 1024


class ByteSpan(_Frozen):
    """A half-open byte range [start, end) in the exhibit as stored."""

    start: int = Field(ge=0)
    end: int = Field(ge=0)


class MailPointer(_Frozen):
    """One part or member by ancestry: the record (None for an archive exhibit), the MIME part
    path ("1.2"; None for the archive exhibit itself), then archive member indexes, outermost
    first."""

    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    item: int | None = Field(default=None, ge=0, le=1_000_000)
    part: str | None = Field(default=None, pattern=r"^[1-9][0-9]{0,3}(\.[1-9][0-9]{0,3}){0,15}$")
    members: list[int] = Field(default_factory=list, max_length=8)


class ArchiveMember(_Frozen):
    index: int
    name: str
    """The stored name, decoded as the archive declares, with control characters escaped."""
    issues: list[PathIssue]
    is_dir: bool
    method: str
    encrypted: bool
    compressed_size: int
    declared_size: int
    local_header_offset: int
    """Offset of the member's local header inside its containing archive."""
    crc32: str
    read_state: MemberReadState
    n_bytes: int | None = None
    sha256: str | None = None
    detected_type: str | None = None
    archive: ArchiveListing | None = None
    """The member's own listing when it is a ZIP archive that was opened."""


class ArchiveListing(_Frozen):
    status: ArchiveStatus
    reason: str | None = None
    depth: int
    """0: the exhibit or attachment itself; 1: a member of it, and so on."""
    n_members_declared: int | None
    """The central directory's count; None when it could not be read."""
    members: list[ArchiveMember]
    n_not_listed: int = 0
    limits_hit: list[str] = Field(default_factory=list)


class MailPart(_Frozen):
    path: str
    parent: str | None
    depth: int
    content_type: str
    role: PartRole
    disposition: str | None = None
    filename: str | None = None
    content_id: str | None = None
    transfer_encoding: str | None = None
    entity_span: ByteSpan | None = None
    """The part's headers and encoded body in the exhibit; None when not resolved."""
    body_span: ByteSpan | None = None
    """The encoded body only (as stored, e.g. base64)."""
    n_bytes: int | None = None
    """Decoded size (leaf parts)."""
    sha256: str | None = None
    detected_type: str | None = None
    archive: ArchiveListing | None = None


class MailRecord(_Frozen):
    item: int
    span: ByteSpan
    native_id: str | None = None
    sender: str | None = None
    """The From address as the importer reads it (lowercased)."""
    date_native: str | None = None
    date_utc: datetime | None = None
    row: MessageRef | None = None
    not_imported: NotImportedReason | None = None
    has_plain: bool
    has_html: bool
    encrypted_body: bool
    n_parts: int
    n_attachments: int
    n_inline: int
    n_parts_not_listed: int = 0
    spans_resolved: bool
    """False when the byte scanner and the MIME parser disagree: spans are then withheld."""
    parts: list[MailPart]


class RepeatGroup(_Frozen):
    """Identical decoded bytes found at several places in one exhibit. The exhibit stays the
    one original copy; nothing is extracted or stored per occurrence."""

    sha256: str = Field(pattern=SHA256_PATTERN)
    n_bytes: int
    occurrences: list[MailPointer]
    names: list[str | None]


class MailContainer(_Frozen):
    file_id: str
    filename: str
    exhibit_kind: Literal["message", "artifact"]
    profile: ContainerProfile
    support: SupportStatus
    reason: str | None = None
    variant: str | None = None
    """e.g. PST `unicode, compressible encryption`, read from the header only."""
    sha256: str
    n_bytes: int


class MailExhibit(_Frozen):
    container: MailContainer
    records: list[MailRecord]
    n_records_not_listed: int = 0
    archive: ArchiveListing | None = None
    repeats: list[RepeatGroup]
    limits: MailLimits


class HtmlReport(_Frozen):
    charset: str | None
    truncated: bool
    n_scripts_removed: int
    n_event_handlers_removed: int
    n_remote_blocked: int
    n_inline_resolved: int
    n_inline_unresolved: int
    n_links_disabled: int
    n_styles_removed: int
    n_elements_removed: int


ArchiveMember.model_rebuild()
