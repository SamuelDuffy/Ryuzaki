"""Wire types for the intake queue (RP02). Intake state is API transport, not a shared contract.

Nothing here carries file content. `client_name` is the name the browser gave the file: it is
returned to the examiner like `CaseFileOut.filename`, kept in batch.json, and never written to
the audit trail or the logs.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from ryuzaki_core.ingest.artifact_readers import ReaderName

from .transport import CASE_FILE_ID_PATTERN, FieldMapping

INTAKE_BATCH_ID_PATTERN = r"^[0-9a-f]{16}$"
INTAKE_ITEM_ID_PATTERN = r"^I[1-9][0-9]{0,2}$"
SHA256_PATTERN = r"^[0-9a-f]{64}$"

IntakeItemState = Literal[
    "pending_upload",
    "receiving",
    "partial",
    "stored",
    "probing",
    "needs_mapping",
    "needs_declaration",
    "needs_label",
    "needs_confirmation",
    "ready",
    "committing",
    "committed",
    "failed",
    "duplicate",
    "cancelled",
]
IntakeFailureCode = Literal[
    "too_large",
    "digest_mismatch",
    "unreadable",
    "not_utf8",
    "invalid_json",
    "type_mismatch_refused",
    "label_unavailable",
    "case_full",
    "disk_full",
]
IntakeBatchState = Literal[
    "open", "processing", "complete", "complete_with_errors", "cancelled", "abandoned"
]
DetectedType = Literal["png", "jpeg", "pdf", "text", "binary"]
ContainerType = Literal["zip", "ooxml", "gzip", "tar", "7z", "rar"]
NestedExtraction = Literal["keep_whole", "extract"]
UnreadReason = Literal["over_reader_limit", "nested_not_extracted"]
IDEMPOTENCY_KEY_PATTERN = r"^[A-Za-z0-9_-]{8,64}$"


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class IntakeItemIn(_In):
    client_name: str = Field(min_length=1, max_length=255)
    size: int = Field(ge=0, description="The file's size in bytes, as the browser reads it.")
    sha256: str | None = Field(
        default=None,
        pattern=SHA256_PATTERN,
        description="SHA-256 of the file computed by the browser (WebCrypto). The upload is "
        "refused as digest_mismatch if the received bytes differ.",
    )
    reader_hint: ReaderName | None = Field(
        default=None,
        description="Read the file with this reader (`device_log_csv` waits for a "
        "declaration; `unsupported` keeps it unread). Magic bytes that disagree refuse it.",
    )
    file_id: str | None = Field(
        default=None,
        pattern=CASE_FILE_ID_PATTERN,
        description="Requested exhibit label. Omitted = the next free label at commit.",
    )


class IntakeBatchCreate(_In):
    items: list[IntakeItemIn] = Field(min_length=1)


class IntakeRetryRequest(_In):
    """What the examiner changes before an item is read again. Every field is optional."""

    mapping: FieldMapping | None = Field(
        default=None, description="Records file: the approved field mapping."
    )
    mapping_source: Literal["assistant", "heuristic", "examiner"] | None = None
    reader: ReaderName | None = Field(
        default=None,
        description="`unsupported` = keep the file unread as an exhibit; `device_log_csv` with "
        "a declaration = a device log.",
    )
    declaration: dict[str, Any] | None = Field(
        default=None, description="device_log_csv: the examiner's declaration."
    )
    file_id: str | None = Field(
        default=None,
        pattern=CASE_FILE_ID_PATTERN,
        description="A different requested label (needs_label); null = the next free label.",
    )
    add_separate: bool = Field(
        default=False,
        description="Duplicate: add it as a separate exhibit anyway (audited with duplicate_of).",
    )
    nested_extraction: NestedExtraction | None = Field(
        default=None,
        description="An archive (needs_confirmation): `keep_whole` adds it as one exhibit, not "
        "extracted. `extract` is refused (`extraction_unsupported`): no member extraction yet.",
    )
    idempotency_key: str | None = Field(
        default=None,
        pattern=IDEMPOTENCY_KEY_PATTERN,
        description="The same key sent again (a repeated or concurrent request) changes nothing "
        "and returns the batch as it is.",
    )


class IntakeNestedEstimate(BaseModel):
    """What extracting an archive would involve, read from its directory only (nothing is
    decompressed). Member names are never kept."""

    container: ContainerType
    estimated: bool = Field(
        description="False when the directory could not be read or is too large to read."
    )
    n_members: int | None = None
    n_encrypted: int | None = Field(default=None, description="Members flagged as encrypted.")
    n_nested_archives: int | None = Field(
        default=None, description="Members whose names say they are archives themselves."
    )
    expanded_bytes: int | None = Field(
        default=None, description="Declared uncompressed size of every member, summed."
    )


class IntakeItemOut(BaseModel):
    item_id: str
    client_name: str
    size: int
    state: IntakeItemState
    failure_code: IntakeFailureCode | None = None
    sha256: str | None = Field(default=None, description="SHA-256 of the received bytes.")
    n_bytes: int | None = None
    detected_type: DetectedType | None = Field(
        default=None, description="The type read from the magic bytes (trusted over the name)."
    )
    type_mismatch: bool = Field(
        default=False, description="The file name's extension disagrees with the magic bytes."
    )
    reader: str | None = Field(
        default=None,
        description="How it will be (or was) read: a chat format, or an artifact reader.",
    )
    duplicate_of: str | None = Field(
        default=None, description="Exhibit label or item id with the same SHA-256."
    )
    name_collision: list[str] = Field(
        default_factory=list,
        description="Exhibits and items with the same name but different bytes. Both are kept.",
    )
    requested_file_id: str | None = None
    file_id: str | None = Field(default=None, description="The exhibit label, once committed.")
    upload_needed: bool = Field(
        default=False,
        description="The server is waiting for this item's bytes: all of them, or (partial) the "
        "rest from `received_bytes`.",
    )
    received_bytes: int = Field(
        default=0, description="Bytes held durably so far; a resumed upload starts here."
    )
    container: ContainerType | None = Field(
        default=None, description="An archive or package format, read from the magic bytes."
    )
    nested: IntakeNestedEstimate | None = Field(
        default=None, description="needs_confirmation: what extraction would involve."
    )
    nested_extraction: NestedExtraction | None = Field(
        default=None, description="The examiner's choice for an archive."
    )
    unread_reason: UnreadReason | None = Field(
        default=None,
        description="Why a kept file is unread: larger than the readers take, or an archive "
        "kept whole.",
    )


class IntakeBatchOut(BaseModel):
    batch_id: str
    case_id: str
    state: IntakeBatchState
    created_at: datetime
    updated_at: datetime
    items: list[IntakeItemOut]
    chunk_bytes: int = Field(
        description="Send a file larger than this in chunks of at most this many bytes, each "
        "with `Upload-Offset` (and optionally `Upload-Chunk-SHA256`)."
    )
    max_file_bytes: int = Field(description="The largest file one item may be.")


class IntakeBatchListResponse(BaseModel):
    batches: list[IntakeBatchOut]
