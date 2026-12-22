"""Wire types for FF11 portable case backup and restore. The stored manifest is
ryuzaki_core.schemas.backup.CaseBackupManifest. Metadata only: ids, counts, hashes, codes, and
the case name (returned to the examiner like every case view; never written to the trail)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from ryuzaki_core.schemas.backup import (
    BackupExcluded,
    BackupOptional,
    BackupPrerequisites,
    BackupProtection,
    BackupReason,
    BackupSummary,
    RefusalCode,
)
from ryuzaki_core.schemas.lab import RoleLabel

from .transport_custody import PurgeArea

BackupRole = Literal["lab_manager", "custodian", "examiner"]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Out(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BackupCheck(_Out):
    name: str
    ok: bool
    detail: str
    code: RefusalCode | None = None


class BackupScopeOut(_Out):
    """What a backup of the case would carry now."""

    n_files: int
    n_bytes: int
    areas: list[PurgeArea]
    optional: list[BackupOptional]
    excluded: list[BackupExcluded]
    n_open_intake: int
    contains_message_text: bool


class BackupRecordOut(_Out):
    backup_id: str
    case_id: str
    file_name: str
    created_at: datetime
    actor_role: RoleLabel
    reason: BackupReason
    manifest_sha256: str
    package_sha256: str
    package_bytes: int
    n_files: int
    n_bytes: int
    n_trail_entries: int
    previews_included: bool


class PriorTrailOut(_Out):
    """A restored backup's audit entries from the deployment it came from (kept in the case)."""

    manifest_sha256: str
    n_entries: int
    first_seq: int | None
    last_seq: int | None
    head_sha256: str | None
    intact: bool
    problems: list[str]


class CaseBackupsOut(_Out):
    case_id: str
    case_name: str
    scope: BackupScopeOut
    backups: list[BackupRecordOut]
    prior_trails: list[PriorTrailOut]


class CaseBackupRequest(_In):
    confirm_name: str = Field(
        min_length=1, max_length=200, description="The case name, typed again."
    )
    actor_role: BackupRole
    reason: BackupReason
    include_previews: bool = True


class CaseBackupCreated(BackupRecordOut):
    checks: list[BackupCheck]


class BackupsQueueRow(_Out):
    case_id: str
    case_name: str
    blinded: bool
    n_exhibits: int
    n_backups: int
    last_backup_at: datetime | None
    restored_from_backup: bool


class BackupsQueueResponse(_Out):
    rows: list[BackupsQueueRow]
    n_backups: int


class BackupUploadOut(_Out):
    """A backup received for restore, checked offline and against this store's policy. Nothing
    is restored and nothing of a case is written until it is confirmed."""

    upload_id: str
    package_sha256: str
    package_bytes: int
    ok: bool
    refusal_codes: list[RefusalCode]
    checks: list[BackupCheck]
    manifest_sha256: str | None = None
    case_id: str | None = None
    case_name: str | None = None
    backup_created_at: datetime | None = None
    reason: BackupReason | None = None
    n_files: int | None = None
    n_bytes: int | None = None
    n_trail_entries: int | None = None
    summary: BackupSummary | None = None
    optional: list[BackupOptional] | None = None
    excluded: list[BackupExcluded] | None = None
    prerequisites: BackupPrerequisites | None = None
    protection: BackupProtection | None = None
    notes: list[str] = Field(default_factory=list)


class BackupRestoreRequest(_In):
    confirm_name: str = Field(min_length=1, max_length=200)
    actor_role: BackupRole
    expect_manifest_sha256: str | None = Field(default=None, pattern=r"^[0-9a-fA-F]{64}$")


class BackupRestoreOut(_Out):
    """The outcome. A refusal (`restored` false) names every failed check; nothing of the case
    was written. After a restore, `verified` re-reads the restored case: files, exhibits,
    counts, the custody and lifecycle chains and the prior audit trail."""

    restored: bool
    upload_id: str
    case_id: str | None
    manifest_sha256: str | None
    refusal_codes: list[RefusalCode]
    checks: list[BackupCheck]
    verified: list[BackupCheck]
