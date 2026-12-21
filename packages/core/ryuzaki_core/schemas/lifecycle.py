"""Case lifecycle (roadmap LE03): legal holds, purge and restore.

A case's lifecycle log is append-only and hash-chained like the custody log. Its events:

- `hold_placed` / `hold_released`: a legal hold (basis, reference) and its release (reason).
  While any hold is active, nothing of the case is deleted: not the case, not an exhibit, not
  by retention expiry and not by a purge.
- `expiry_deferred`: the case's retention period ended after it had a lifecycle record (a hold,
  ever, or a restore); it is not deleted automatically and waits for an explicit purge.
  Recorded once (again after a restore).
- `purged`: the examiner reviewed the purge scope and confirmed it. The case leaves the case
  store for the purged area with a manifest of every file's size and SHA-256.
- `restored`: a purged case came back after its files matched the manifest.

A case with a lifecycle log is never deleted by retention expiry: only an explicit, confirmed
purge removes it from the store, and only an explicit, confirmed destroy erases it.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from .evidence import EVIDENCE_CASE_ID_PATTERN, SHA256_PATTERN, _Frozen
from .lab import REFERENCE_MAX_CHARS, RoleLabel

LIFECYCLE_EVENT_SCHEMA_VERSION: Literal["lifecycle-event-v1"] = "lifecycle-event-v1"
PURGE_MANIFEST_SCHEMA_VERSION: Literal["purge-manifest-v1"] = "purge-manifest-v1"

HOLD_ID_PATTERN = r"^H[1-9][0-9]{0,2}$"

LifecycleEventKind = Literal[
    "hold_placed", "hold_released", "expiry_deferred", "purged", "restored"
]
HoldBasis = Literal["litigation", "court_order", "investigation", "regulatory", "other"]
HoldReleaseReason = Literal["proceedings_concluded", "order_lifted", "placed_in_error", "other"]
PurgeReason = Literal[
    "retention_ended", "request_withdrawn", "duplicate_case", "created_in_error", "other"
]
DeletionKind = Literal["case_delete", "exhibit_delete", "expiry", "purge"]


class LifecycleEvent(_Frozen):
    schema_version: Literal["lifecycle-event-v1"] = LIFECYCLE_EVENT_SCHEMA_VERSION
    seq: int = Field(ge=1)
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    kind: LifecycleEventKind
    at: datetime
    actor_role: RoleLabel | None = Field(
        default=None, description="None only for expiry_deferred (the service records it)."
    )
    hold_id: str | None = Field(default=None, pattern=HOLD_ID_PATTERN)
    basis: HoldBasis | None = None
    reference: str | None = Field(default=None, min_length=1, max_length=REFERENCE_MAX_CHARS)
    release_reason: HoldReleaseReason | None = None
    purge_reason: PurgeReason | None = None
    scope_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    prev_sha256: str = Field(pattern=SHA256_PATTERN)
    event_sha256: str = Field(pattern=SHA256_PATTERN)

    @model_validator(mode="after")
    def _shape(self) -> LifecycleEvent:
        need: dict[str, tuple[str, ...]] = {
            "hold_placed": ("actor_role", "hold_id", "basis", "reference"),
            "hold_released": ("actor_role", "hold_id", "release_reason"),
            "expiry_deferred": (),
            "purged": ("actor_role", "purge_reason", "scope_sha256"),
            "restored": ("actor_role",),
        }
        missing = [f for f in need[self.kind] if getattr(self, f) is None]
        if missing:
            raise ValueError(f"a {self.kind} event needs {', '.join(missing)}")
        return self


class LegalHold(_Frozen):
    """A hold as its events say it is (placed, and released or not)."""

    hold_id: str = Field(pattern=HOLD_ID_PATTERN)
    basis: HoldBasis
    reference: str
    placed_at: datetime
    placed_by_role: RoleLabel
    released_at: datetime | None = None
    released_by_role: RoleLabel | None = None
    release_reason: HoldReleaseReason | None = None

    @property
    def active(self) -> bool:
        return self.released_at is None


class ManifestFile(_Frozen):
    path: str = Field(min_length=1, max_length=400, description="Relative to the case folder.")
    size: int = Field(ge=0)
    sha256: str = Field(pattern=SHA256_PATTERN)


class PurgeManifest(_Frozen):
    """Written beside a purged case: what left the store, to be matched before a restore."""

    schema_version: Literal["purge-manifest-v1"] = PURGE_MANIFEST_SCHEMA_VERSION
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    purged_at: datetime
    actor_role: RoleLabel
    purge_reason: PurgeReason
    scope_sha256: str = Field(pattern=SHA256_PATTERN)
    files: tuple[ManifestFile, ...]
