"""File triage contracts (lane file-triage): type discrepancies and known-file hash sets.

For every exhibit of a case (message or not) and every attachment a context reader lists
(RP06), one `FileCheckItem` states:

- the content type a versioned signature detector reads from the bytes (`FileTypeCheck`), the
  types the file claims (filename extension; for an attachment also the source's declared media
  type) and whether they agree. Content no signature identifies is `undetermined`, bytes that
  are not in the case (a referenced or not-exported attachment, a missing source) are
  `not_read`: neither is ever a mismatch;
- the examiner-imported hash sets whose SHA-256 list holds the file's SHA-256
  (`HashSetMatch`), with each set's name, version and disposition (`known_good`: may be hidden;
  `flag`: worth a look). Matching is exact SHA-256 equality, on this machine only.

Nothing here holds message text. Filenames and hash-set names are case metadata, shown to the
examiner and never logged or written to the audit trail.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from .context import AttachmentLink, ContentStatus
from .evidence import (
    DIGEST_ID_PATTERN,
    EVIDENCE_FILE_ID_PATTERN,
    SHA256_PATTERN,
    AnalysisResult,
    MessageRef,
    _Frozen,
)

FILE_CHECKS_PAYLOAD_VERSION: Literal["file-checks-v1"] = "file-checks-v1"
FILE_CHECKS_FEATURE = "file_checks"
HASH_SET_NAME_MAX = 100
HASH_SET_VERSION_MAX = 40
HASH_SETS_MAX = 20

HashSetDisposition = Literal["known_good", "flag"]
"""`known_good`: files the examiner may hide (an NSRL-like reference set). `flag`: files of
interest the table can narrow to."""
FileCheckFilter = Literal["type_mismatch", "hash_flagged", "hide_known_good"]
"""The artifact table's file-check filters: rows whose exhibit (or, for a message, one of its
linked attachments) has a type mismatch or a flag-set match; or drop rows whose exhibit matches
a known-good set. The first two combine with OR; `hide_known_good` then removes."""
TypeStatus = Literal["consistent", "mismatch", "undetermined", "no_claim", "not_read"]
"""`consistent`: every recognised claim agrees with the content. `mismatch`: at least one
recognised claim disagrees. `undetermined`: no signature identifies the content. `no_claim`:
the file claims no type the detector's table recognises. `not_read`: the bytes were not read."""
DetectionMethod = Literal["signature", "utf8_text", "none"]
ClaimSource = Literal["extension", "declared_media_type"]
FileCheckTarget = Literal["exhibit", "attachment"]


class HashSetInfo(_Frozen):
    set_id: str = Field(pattern=DIGEST_ID_PATTERN)
    name: str = Field(min_length=1, max_length=HASH_SET_NAME_MAX)
    version: str = Field(min_length=1, max_length=HASH_SET_VERSION_MAX)
    disposition: HashSetDisposition
    format: Literal["ryuzaki-hashset-csv-v1"]
    file_sha256: str = Field(pattern=SHA256_PATTERN)
    """The SHA-256 of the CSV as imported."""
    n_hashes: int = Field(ge=1)
    imported_at: datetime


class TypeClaim(_Frozen):
    source: ClaimSource
    value: str = Field(min_length=1, max_length=120)
    """`.jpg` (an extension, lowercase with its dot) or `image/jpeg` (parameters dropped)."""
    recognised: bool
    """Whether the detector's table knows this claim; an unknown one is listed, not judged."""
    consistent: bool | None = None
    """None when the claim is not recognised or the content was not identified."""

    @model_validator(mode="after")
    def _check(self) -> TypeClaim:
        if not self.recognised and self.consistent is not None:
            raise ValueError("an unrecognised claim is not judged")
        return self


class FileTypeCheck(_Frozen):
    detector: str = Field(min_length=1, max_length=40)
    detector_version: str = Field(min_length=1, max_length=20)
    method: DetectionMethod | None = None
    """None when the bytes were not read."""
    signature: str | None = Field(default=None, max_length=40)
    """The signature id that matched (method `signature` only)."""
    detected_media_type: str | None = Field(default=None, max_length=120)
    detected_label: str | None = Field(default=None, max_length=80)
    claims: tuple[TypeClaim, ...] = ()
    status: TypeStatus

    @model_validator(mode="after")
    def _check(self) -> FileTypeCheck:
        if (self.status == "not_read") != (self.method is None):
            raise ValueError("only unread bytes have no detection method")
        if (self.method == "signature") != (self.signature is not None):
            raise ValueError("a signature id goes with the signature method only")
        if (self.method in (None, "none")) != (self.detected_media_type is None):
            raise ValueError("a detected type needs a detection")
        mismatch = any(c.consistent is False for c in self.claims)
        if (self.status == "mismatch") != mismatch:
            raise ValueError("a mismatch is a recognised claim the content disagrees with")
        return self


class HashSetMatch(_Frozen):
    set_id: str = Field(pattern=DIGEST_ID_PATTERN)
    name: str = Field(min_length=1, max_length=HASH_SET_NAME_MAX)
    version: str = Field(min_length=1, max_length=HASH_SET_VERSION_MAX)
    disposition: HashSetDisposition
    entry_name: str | None = Field(default=None, max_length=300)
    """The file name the set gives for this hash, if any."""


class FileCheckAttachment(_Frozen):
    """Where an attachment sits: its RP06 id, parent record and link to an imported message."""

    attachment_id: str = Field(pattern=DIGEST_ID_PATTERN)
    source_item: int = Field(ge=0)
    ordinal: int = Field(ge=0)
    link: AttachmentLink
    parent: MessageRef | None = None
    content: ContentStatus
    declared_media_type: str | None = Field(default=None, max_length=120)

    @model_validator(mode="after")
    def _check(self) -> FileCheckAttachment:
        if (self.link == "linked") != (self.parent is not None):
            raise ValueError("only a linked attachment has a parent ref")
        return self


class FileCheckItem(_Frozen):
    item_id: str = Field(pattern=DIGEST_ID_PATTERN)
    target: FileCheckTarget
    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    """The exhibit itself, or the exhibit the attachment is inside."""
    filename: str | None = Field(default=None, max_length=300)
    n_bytes: int | None = Field(default=None, ge=0)
    sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    attachment: FileCheckAttachment | None = None
    file_type: FileTypeCheck
    hash_matches: tuple[HashSetMatch, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> FileCheckItem:
        if (self.target == "attachment") != (self.attachment is not None):
            raise ValueError("only an attachment item says where the attachment sits")
        if self.hash_matches and self.sha256 is None:
            raise ValueError("a hash match needs the file's SHA-256")
        parent = self.attachment.parent if self.attachment is not None else None
        if parent is not None and parent.file_id != self.file_id:
            raise ValueError("an attachment's parent is in its own exhibit")
        return self


class FileChecksPayload(_Frozen):
    payload_version: Literal["file-checks-v1"] = FILE_CHECKS_PAYLOAD_VERSION
    detector: str = Field(min_length=1, max_length=40)
    detector_version: str = Field(min_length=1, max_length=20)
    hash_sets: tuple[HashSetInfo, ...] = Field(default=(), max_length=HASH_SETS_MAX)
    items: tuple[FileCheckItem, ...]
    context_unreadable: tuple[str, ...] = ()
    """Message exhibits whose attachments could not be listed (their bytes or source failed)."""


class FileChecksResult(AnalysisResult):
    """`AnalysisResult` with the file-check payload typed (same JSON and `result_id`)."""

    payload: FileChecksPayload  # type: ignore[assignment]
