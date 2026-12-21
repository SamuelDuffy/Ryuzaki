"""Portable verified case backup (roadmap FF11).

A backup is one ZIP that carries a whole case to another machine and back into a case store:

    backup.json               this manifest, canonical JSON (sorted keys, compact, UTF-8)
    case/<path>               every file of the case folder, byte for byte (LE03 inventory)
    trail/case-trail.jsonl    the case's entries of the source audit trail, as written there
    SHA256SUMS                every other file's SHA-256 (the RP09 package form)

It is not the LE03 purge (same store, same machine) and not the RP09 exhibit package (a
read-only selection for a reader): it is the case itself, restorable into a store with a
different storage path. Paths are relative to the case folder, so nothing in it names the
source machine. The manifest says what was left out and why (`optional`, `excluded`), what the
target needs (`prerequisites`) and how the copy must be handled (`protection`).

Restore re-verifies everything and refuses a package that is altered, incomplete, moved to a
different prefix, duplicates a case id, has an unsupported version or is out of the target's
policy, before anything is written.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from .evidence import EVIDENCE_CASE_ID_PATTERN, SHA256_PATTERN, _Frozen
from .lab import RoleLabel
from .lifecycle import ManifestFile

CASE_BACKUP_SCHEMA_VERSION: Literal["case-backup-v1"] = "case-backup-v1"
SUPPORTED_BACKUP_VERSIONS: tuple[str, ...] = (CASE_BACKUP_SCHEMA_VERSION,)

BACKUP_ID_PATTERN = r"^[0-9a-f]{16}$"

BackupReason = Literal[
    "routine", "before_transfer", "before_migration", "court_disclosure", "other"
]
OptionalItem = Literal["previews"]
"""Items a backup may leave out because they are remade from what it keeps: `previews` are
the RP07 gallery previews (deterministic, remade on demand from the originals)."""

RefusalCode = Literal[
    "altered",
    "incomplete",
    "moved_prefix",
    "duplicate_id",
    "unsupported_version",
    "out_of_policy",
    "not_recorded",
]
"""Why a backup was refused, one code per failed check: bytes changed (`altered`), files or
entries missing or truncated (`incomplete`), payload outside `case/` or naming another case
(`moved_prefix`), a case or exhibit id that is already taken or repeated (`duplicate_id`), a
format the target does not read (`unsupported_version`), a case the target's limits do not
accept (`out_of_policy`), and a manifest that is not the one recorded at export
(`not_recorded`)."""


class BackupOptional(_Frozen):
    item: OptionalItem
    included: bool
    n_files: int = Field(ge=0)
    n_bytes: int = Field(ge=0)
    effect: str = Field(max_length=200, description="What leaving it out means after restore.")


class BackupExcluded(_Frozen):
    """Files never carried, by rule (counted, not listed)."""

    rule: Literal["earlier_backups", "sqlite_transient"]
    n_files: int = Field(ge=0)
    n_bytes: int = Field(ge=0)


class BackupPrerequisites(_Frozen):
    """What the target must read: the versions of the stored formats in the case folder."""

    api_version: str
    case_version: str
    parser_version: str
    search_index_revision: str
    lifecycle_event_schema: str
    custody_event_schema: str


class BackupProtection(_Frozen):
    """How the copy must be handled. A backup is not encrypted: it holds the original evidence
    and the examiner's records as stored, so it is handled as evidence."""

    encrypted: Literal[False] = False
    contains_original_evidence: bool
    contains_message_text: bool
    contains_examiner_text: bool
    handling: str = Field(max_length=400)


class BackupSummary(_Frozen):
    """Counts read from the case at backup time, compared again after a restore."""

    n_exhibits: int = Field(ge=0)
    n_message_files: int = Field(ge=0)
    n_findings: int = Field(ge=0)
    n_review_items: int = Field(ge=0)
    n_review_notes: int = Field(ge=0)
    n_saved_searches: int = Field(ge=0)
    n_custody_events: int = Field(ge=0)
    n_lifecycle_events: int = Field(ge=0)
    note_revision: int = Field(ge=0)
    n_open_intake: int = Field(ge=0)
    retention_days: int = Field(ge=0)


class BackupTrail(_Frozen):
    """The case's entries of the source deployment's audit trail (oldest first). Each entry
    keeps its own `entry_sha256` and `prev_sha256`, so each can be checked on its own and two
    entries that were adjacent in the source chain can be checked against each other."""

    path: Literal["trail/case-trail.jsonl"] = "trail/case-trail.jsonl"
    sha256: str = Field(pattern=SHA256_PATTERN)
    n_entries: int = Field(ge=0)
    first_seq: int | None = None
    last_seq: int | None = None
    head_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    source_persistent: bool = Field(
        description="False when the source trail lived in memory only (not durable)."
    )


class CaseBackupManifest(_Frozen):
    schema_version: Literal["case-backup-v1"] = CASE_BACKUP_SCHEMA_VERSION
    backup_id: str = Field(pattern=BACKUP_ID_PATTERN)
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    created_at: datetime
    actor_role: RoleLabel
    reason: BackupReason
    scope_sha256: str = Field(
        pattern=SHA256_PATTERN, description="LE03 scope digest of `files` (path, size, SHA-256)."
    )
    files: tuple[ManifestFile, ...]
    optional: tuple[BackupOptional, ...]
    excluded: tuple[BackupExcluded, ...]
    prerequisites: BackupPrerequisites
    protection: BackupProtection
    summary: BackupSummary
    trail: BackupTrail
