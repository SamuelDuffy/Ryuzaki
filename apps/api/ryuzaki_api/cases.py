"""Saved cases on this machine (F3): files, choices and notes, with a retention deadline.

Layout under `Settings.cases_dir` (default data/cases/, gitignored):

    <case_id>/case.json        metadata, choices, notes, per-file parse-preview facts
    <case_id>/files/<E7>.bin   the uploaded bytes, exactly as received

Message exhibits (chat, email, mapped records) are `case["files"]`; every other exhibit (an
image, a device log, a file no reader supports: RP01) is `case["artifacts"]`. Both share one
exhibit label space (`exhibit_ids`) and one snapshot.

Ids are validated strictly (case id = 32 lowercase hex chars issued here; file id = exhibit
label E1..E9999) and are the only thing ever joined into a path; the uploaded filename is kept
as metadata only. A case is deleted, bytes and all, at `delete_after` (created_at +
retention_days); expired cases are purged when the app starts and on every case request.

Cases are not tied to a browser session: this is a single-examiner tool on one machine.

Every action is recorded in the audit trail (audit.py) with ids, hashes and counts only: never
message text, never notes, never the case name or account names in clear (CLAUDE.md rule 4).
Log lines carry ids only.
"""

from __future__ import annotations

import builtins
import contextlib
import copy
import io
import json
import logging
import os
import re
import secrets
import shutil
import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi import Path as PathParam
from fastapi.responses import Response
from pydantic import ValidationError
from ryuzaki_core.ingest import PARSER_VERSION
from starlette.datastructures import Headers

from . import search_index
from .audit import AuditLog, sha256_hex
from .case_lifecycle import (
    LifecycleUnreadable,
    append_lifecycle,
    has_lifecycle,
    n_active_holds,
    read_lifecycle,
)
from .errors import ApiError, error_responses, not_found
from .field_mapping import file_structure
from .log_redaction import SafeStr
from .review_blinding import (
    active_session,
    history_visible,
    not_released,
    review_session_guard,
    session_view,
)
from .routes import Svc, parse_preview
from .settings import Clock, Settings
from .transport import (
    CASE_FILE_ID_PATTERN,
    CASE_ID_PATTERN,
    CASE_TAG_MAX_CHARS,
    CASE_TAGS_MAX,
    CaseChoice,
    CaseChoices,
    CaseComparison,
    CaseCreateRequest,
    CaseEvent,
    CaseFileOut,
    CaseFilesResponse,
    CaseFileTagsRequest,
    CaseHistoryResponse,
    CaseLink,
    CaseListResponse,
    CaseResponse,
    CaseSummary,
    CaseUpdateRequest,
    MappingProposalShown,
    ParsePreviewResponse,
    PlanApprovalRequest,
)

log = logging.getLogger("ryuzaki_api.cases")

CASE_VERSION = "case-v1"
SCREENINGS_KEPT = 20
"""Cross-compare runs kept with a case for specifying a pair from them (T02)."""
SPECS_KEPT = 500
"""Comparison specifications kept with a case (oldest dropped first)."""
_CASE_ID = re.compile(CASE_ID_PATTERN)
_FILE_ID = re.compile(CASE_FILE_ID_PATTERN)
_SIDES = ("known", "questioned")
# Audit events that name a case, and those that belong to a comparison started from one.
_CASE_EVENTS = frozenset(
    {
        "case_created",
        "case_file_added",
        "case_updated",
        "note_saved",
        "case_file_deleted",
        "plan_proposed",
        "plan_approved",
        "plan_reviewed",
        "comparison_started",
        "content_viewed",
        "accounts_linked",
        "accounts_unlinked",
        "file_tagged",
        "file_untagged",
        "comparison_specified",
        "case_exported",
        "case_device_log_added",
        # Reserved for the review platform lanes (RP02 intake, RP03 views, RP04 search, RP05
        # review) so their events show in the history without another edit here.
        "intake_batch_opened",
        "intake_item_stored",
        "intake_item_failed",
        "intake_item_duplicate",
        "intake_batch_cancelled",
        "intake_batch_abandoned",
        "search_run",
        "search_saved",
        "derivative_added",
        "derivative_approved",
        "derivative_revoked",
        "review_bulk_applied",
        "review_note_saved",
        "review_note_deleted",
        # ER07 sequential disclosure (review_sessions.py).
        "review_session_started",
        "review_stage_released",
        "review_decision_recorded",
        "review_session_ended",
        # ER04: the examiner's hypothesis matrices (ids, counts and a hash only).
        "hypotheses_saved",
        "hypotheses_deleted",
        "exhibit_package_created",  # RP09
        # ER09: examiner-declared derived-from links.
        "dependency_declared",
        "dependency_withdrawn",
        # ER06: the examiner's declared acquisition inputs (ids, counts and a hash only).
        "acquisitions_saved",
        "acquisitions_deleted",
        # ER02: objection reviews and the examiner's decisions (ids, codes and hashes only).
        "objections_reviewed",
        "objection_decided",
        # ER03: a stored fragility run (ids and counts only).
        "fragility_run_saved",
        # AI-3: original-first verification of agent-drafted leads (ids, counts, digests).
        "lead_review_queued",
        "lead_review_started",
        "lead_interpretation_revealed",
        "lead_review_decided",
        "lead_promoted",
        "lead_review_invalidated",
        # Optional 11: entity mentions (ids, codes and hashes only; never a value or label).
        "entity_mention_reviewed",
        "entity_saved",
        # Phase 08: reconstruction decisions (ids and codes only).
        "reconstruction_decided",
        "reconstruction_withdrawn",
        # Lab slice (lab.py): requests, processing runs, retention policy and its enforcement.
        "lab_request_submitted",
        "lab_request_updated",
        "lab_request_transitioned",
        "lab_run_started",
        "lab_run_retried",
        "lab_run_cancelled",
        "retention_declared",
        "retention_enforced",
        # file-triage: imported known-file hash sets (ids, counts and a hash only).
        "hash_set_imported",
        "hash_set_removed",
        # BT01: a saved version of a device's clock declaration (device, version, hash).
        "case_clock_declaration_saved",
        # BT03: audio review examiner records (ids, closed-list reasons and a hash only).
        "audio_mark_saved",
        "audio_mark_deleted",
        "audio_conditions_saved",
        # AI-1: investigation jobs (ids, counts, versions and hashes only).
        "investigation_job_created",
        "investigation_job_run",
        # Evidence-first notes review: the authorization and the reconciliation (ids, sources,
        # counts and digests only).
        "investigation_notes_authorized",
        "investigation_notes_reconciled",
        # XCASE: correlation pool membership and cross-case queries (correlation.py).
        "correlation_pool_joined",
        "correlation_pool_left",
        "correlation_queried",
        "correlation_searched",
        # XCASE-PHONE: identifier columns of a record exhibit (identifiers.py), hash only.
        "identifier_columns_declared",
        "identifier_columns_cleared",
        # Case findings (findings.py): ids, revisions, counts and hashes only, never text.
        "finding_saved",
        "finding_deleted",
        "findings_report_exported",
        # Phase 10 cross-platform eligibility: ids, codes and directions only.
        "cross_platform_spec_declared",
        "cross_platform_spec_withdrawn",
        "cross_platform_enrollment_added",
        "cross_platform_enrollment_withdrawn",
        # LE01 custody log (custody.py): ids, codes, role labels and hashes only.
        "custody_item_registered",
        "custody_transferred",
        "custody_received",
        "custody_relinked",
        "custody_corrected",
        # LE03 holds, expiry, purge and restore (lifecycle.py).
        "legal_hold_placed",
        "legal_hold_released",
        "deletion_blocked",
        "retention_expiry_deferred",
        "case_purged",
        "case_restore_refused",
        "case_restored",
        "purged_case_destroyed",
    }
)
_JOB_EVENTS = frozenset({"report_exported", "comparison_deleted"})
# What the history returns from an entry: ids, hashes, counts, times. Hashed names stay in the
# trail; they are not needed to read the history.
_HISTORY_FIELDS = frozenset(CaseEvent.model_fields)


def _iso(t: datetime) -> str:
    return t.isoformat()


def _write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, path)


def _write_new(path: Path, data: bytes) -> None:
    """Write a file that must not exist yet (O_EXCL): an original is never overwritten.
    Raises FileExistsError if it does."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, data)
        os.fsync(fd)
    except BaseException:
        os.close(fd)
        path.unlink(missing_ok=True)
        raise
    os.close(fd)


def exhibit_ids(case: dict[str, Any]) -> set[str]:
    """Every exhibit label in the case: message and non-message exhibits share one space."""
    return {f["file_id"] for f in case["files"]} | {f["file_id"] for f in artifact_entries(case)}


def artifact_entries(case: dict[str, Any]) -> list[dict[str, Any]]:
    """The non-message exhibits (`case["artifacts"]`). A `device_logs` entry written by the
    BT01 prototype is read as a `device_log_csv` exhibit (read compatibility, never rewritten)."""
    legacy = [
        {
            "file_id": f["file_id"],
            "filename": f.get("filename", ""),
            "added_at": f.get("added_at", ""),
            "reader": "device_log_csv",
            "sha256": f["sha256"],
            "n_bytes": f.get("n_bytes", 0),
            "media_type": "text/csv",
            "declaration": f.get("declaration"),
        }
        for f in case.get("device_logs", [])
    ]
    return [*case.get("artifacts", []), *legacy]


def _link_key(link: dict[str, Any]) -> frozenset[tuple[str, str]]:
    return frozenset((c["file_id"], c["account"]) for c in (link["a"], link["b"]))


def _link_fields(link: dict[str, Any]) -> dict[str, Any]:
    """One alias link for the audit trail: exhibit ids, hashed account names and the source."""
    a, b = link["a"], link["b"]
    return {
        "a_file_id": a["file_id"],
        "a_account_sha256": sha256_hex(a["account"]),
        "b_file_id": b["file_id"],
        "b_account_sha256": sha256_hex(b["account"]),
        "link_source": link["source"],
        # The basis code only: the examiner's note may name people, so it stays in the case.
        "link_basis": link.get("basis"),
    }


class CaseStore:
    """File-backed case store. One lock: requests are few and the files are small."""

    def __init__(self, root: Path, clock: Clock, audit: AuditLog) -> None:
        self._root = root
        self._clock = clock
        self._audit = audit
        self._lock = threading.RLock()
        # FF02: which exhibits a case releases, per exact case.json (inode, mtime, size). Every
        # write replaces case.json (a new inode), so a changed case is always read again; this
        # keeps reading N exhibits' bytes from parsing case.json N times (O(N^2) on a list).
        self._release_cache: dict[str, tuple[tuple[int, int, int], frozenset[str] | None]] = {}

    def now(self) -> datetime:
        return self._clock()

    # -- paths (only validated ids reach these) -------------------------------------------

    def _case_dir(self, case_id: str) -> Path:
        if not _CASE_ID.fullmatch(case_id):
            raise ValueError("invalid case id")
        return self._root / case_id

    def _file_path(self, case_id: str, file_id: str) -> Path:
        if not _FILE_ID.fullmatch(file_id):
            raise ValueError("invalid file id")
        return self._case_dir(case_id) / "files" / f"{file_id}.bin"

    # -- persistence ----------------------------------------------------------------------

    def _read(self, case_id: str) -> dict[str, Any] | None:
        path = self._case_dir(case_id) / "case.json"
        try:
            case: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, json.JSONDecodeError):
            log.warning("case metadata unreadable case=%s", SafeStr(case_id))
            return None
        return case

    def _fresh(self, case: dict[str, Any]) -> dict[str, Any]:
        """Bring the caller's copy up to date from disk, in place; call it under the lock.

        Routes read a case, then may await (adding a file parses it first) before they write.
        Writing that stale copy back would silently undo whatever another request saved in
        between (tags, notes, links: review 2026-12-01). Every write therefore re-reads the
        case under the lock and applies its own change to the current version."""
        current = self._read(case["case_id"])
        if current is not None:
            case.clear()
            case.update(current)
        return case

    def _write(self, case: dict[str, Any]) -> None:
        d = self._case_dir(case["case_id"])
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
        _write_atomic(d / "case.json", json.dumps(case, ensure_ascii=False).encode())

    def _ids(self) -> list[str]:
        if not self._root.is_dir():
            return []
        return [p.name for p in self._root.iterdir() if p.is_dir() and _CASE_ID.fullmatch(p.name)]

    @staticmethod
    def delete_after(case: dict[str, Any]) -> datetime:
        return datetime.fromisoformat(case["created_at"]) + timedelta(days=case["retention_days"])

    def _remove(self, case_id: str) -> None:
        shutil.rmtree(self._case_dir(case_id), ignore_errors=True)

    def _audit_safe(self, event: str, **fields: Any) -> None:
        """For deletions: never block removing evidence on a failed audit write."""
        try:
            self._audit.append(event, **fields)
        except OSError as e:
            log.error(
                "audit write failed event=%s type=%s", SafeStr(event), SafeStr(type(e).__name__)
            )

    def check_no_hold(self, case_id: str, kind: str, file_id: str | None = None) -> None:
        """LE03: refuse a deletion while the case is under a legal hold (409), and record the
        refusal. Call under the lock."""
        n = n_active_holds(self._case_dir(case_id))
        if not n:
            return
        fields: dict[str, Any] = {"deletion_kind": kind, "n_holds": n}
        if file_id is not None:
            fields["file_id"] = file_id
        self._audit_safe("deletion_blocked", case_id=case_id, **fields)
        raise ApiError(
            409,
            "legal_hold_active",
            "The case is under a legal hold: nothing of it is deleted until every hold is "
            "released. The refusal is recorded in the case history.",
        )

    def _defer_expiry(self, case_id: str) -> None:
        """LE03: a case with a lifecycle record (a hold, ever, or a restore) is never deleted by
        expiry; it waits for an explicit purge. Recorded once (again after a restore)."""
        d = self._case_dir(case_id)
        try:
            events = read_lifecycle(d)
        except LifecycleUnreadable:
            return
        since = [e.kind for e in events]
        if "restored" in since:
            since = since[len(since) - since[::-1].index("restored") :]
        if "expiry_deferred" in since:
            return
        try:
            append_lifecycle(
                d, {"case_id": case_id, "kind": "expiry_deferred", "at": self._clock()}
            )
        except OSError:
            return
        self._audit_safe("retention_expiry_deferred", case_id=case_id, n_holds=n_active_holds(d))
        log.info("case expiry deferred case=%s", SafeStr(case_id))

    def purge_expired(self) -> int:
        with self._lock:
            now = self._clock()
            n = 0
            for case_id in self._ids():
                case = self._read(case_id)
                if case is None or self.delete_after(case) > now:
                    continue
                if has_lifecycle(self._case_dir(case_id)):
                    self._defer_expiry(case_id)
                    continue
                self._remove(case_id)
                self._audit_safe("case_expired", case_id=case_id, n_files=len(case["files"]))
                log.info("case expired case=%s", SafeStr(case_id))
                n += 1
            return n

    # -- operations -----------------------------------------------------------------------

    def create(self, name: str, retention_days: int, description: str = "") -> dict[str, Any]:
        with self._lock:
            self.purge_expired()
            now = _iso(self._clock())
            case: dict[str, Any] = {
                "version": CASE_VERSION,
                "case_id": secrets.token_hex(16),
                "name": name,
                "description": description,
                "created_at": now,
                "updated_at": now,
                "retention_days": retention_days,
                "notes": "",
                "choices": {"known": None, "questioned": None},
                "links": [],
                "comparisons": [],
                "files": [],
            }
            self._write(case)
            try:
                self._audit.append(
                    "case_created",
                    case_id=case["case_id"],
                    name_sha256=sha256_hex(name),
                    retention_days=retention_days,
                    delete_after=_iso(self.delete_after(case)),
                )
            except OSError:
                self._remove(case["case_id"])
                raise
            log.info("case created case=%s", SafeStr(case["case_id"]))
            return case

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            self.purge_expired()
            cases = [session_view(c) for c in (self._read(i) for i in self._ids()) if c]
            return sorted(cases, key=lambda c: c["updated_at"], reverse=True)

    def get(self, case_id: str) -> dict[str, Any] | None:
        """The case as routes may read it: while a review session is active, only its released
        material (ER07, review_blinding.session_view)."""
        with self._lock:
            self.purge_expired()
            case = self._read(case_id)
            return None if case is None else session_view(case)

    def raw(self, case_id: str) -> dict[str, Any] | None:
        """The whole case, whatever review session is active: for the review-session routes
        and the session guard only. Raises ValueError for a malformed id."""
        with self._lock:
            return self._read(case_id)

    def save_review_sessions(
        self,
        case_id: str,
        change: Callable[[dict[str, Any]], builtins.list[dict[str, Any]]],
        audit: Callable[[], None],
    ) -> dict[str, Any]:
        """Replace the case's review sessions with `change(current case)` (ER07), then run
        `audit()`. If the audit raises, the sessions are written back as they were and the
        error is re-raised. Returns the case as written."""
        with self._lock:
            case = self._read(case_id)
            if case is None:
                raise FileNotFoundError(case_id)
            before = copy.deepcopy(case.get("review_sessions", []))
            case["review_sessions"] = change(case)
            self._write(case)
            try:
                audit()
            except BaseException:
                case["review_sessions"] = before
                self._write(case)
                raise
            return case

    def add_file(
        self,
        case: dict[str, Any],
        file_id: str,
        filename: str,
        data: bytes,
        preview: dict[str, Any],
        mapping_source: str | None = None,
        mapping_proposal: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """`preview["mapping"]` (mapped files) is kept with the file so reopening the case
        reads it the same way; the audit records its field paths only, never values, with
        where it came from and the suggestion that was shown before it was approved."""
        with self._lock:
            self._fresh(case)
            if file_id in exhibit_ids(case):
                raise FileExistsError(file_id)
            path = self._file_path(case["case_id"], file_id)
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            _write_atomic(path, data)
            entry: dict[str, Any] = {
                "file_id": file_id,
                "filename": filename,
                "added_at": _iso(self._clock()),
                "preview": preview,
            }
            mapping = preview.get("mapping")
            if mapping is not None:
                entry["mapping"] = mapping
                entry["mapping_source"] = mapping_source
                if mapping_proposal is not None:
                    entry["mapping_proposal"] = mapping_proposal
            case["files"].append(entry)
            case["updated_at"] = entry["added_at"]
            self._write(case)
            try:
                self._audit.append(
                    "case_file_added",
                    case_id=case["case_id"],
                    file_id=file_id,
                    file_sha256=preview["sha256"],
                    file_bytes=len(data),
                    format=preview["format"],
                    **(
                        {
                            "mapping": {k: v for k, v in mapping.items() if v is not None},
                            "mapping_source": mapping_source,
                            **(
                                {"mapping_proposal": mapping_proposal}
                                if mapping_proposal is not None
                                else {}
                            ),
                        }
                        if mapping is not None
                        else {}
                    ),
                )
            except OSError:
                case["files"].pop()
                self._write(case)
                path.unlink(missing_ok=True)
                raise
            log.info("case file added case=%s file=%s", SafeStr(case["case_id"]), SafeStr(file_id))
            return entry

    def add_artifact(
        self,
        case: dict[str, Any],
        file_id: str,
        filename: str,
        data: bytes,
        reader: str,
        artifact_kind: str,
        media_type: str | None,
        declaration: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """Keep a non-message exhibit (RP01). The bytes are written once (never over an
        existing file); the audit records the reader and kind, never the filename or content.
        A declaration is examiner configuration (column names) and stays in the case."""
        with self._lock:
            self._fresh(case)
            if file_id in exhibit_ids(case):
                raise FileExistsError(file_id)
            path = self._file_path(case["case_id"], file_id)
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            _write_new(path, data)
            entry: dict[str, Any] = {
                "file_id": file_id,
                "filename": filename,
                "added_at": _iso(self._clock()),
                "reader": reader,
                "sha256": sha256_hex(data),
                "n_bytes": len(data),
                "media_type": media_type,
            }
            if declaration is not None:
                entry["declaration"] = declaration
            case.setdefault("artifacts", []).append(entry)
            case["updated_at"] = entry["added_at"]
            self._write(case)
            try:
                self._audit.append(
                    "case_file_added",
                    case_id=case["case_id"],
                    file_id=file_id,
                    file_sha256=entry["sha256"],
                    file_bytes=len(data),
                    reader=reader,
                    artifact_kind=artifact_kind,
                )
            except OSError:
                case["artifacts"].pop()
                self._write(case)
                path.unlink(missing_ok=True)
                raise
            log.info(
                "case exhibit added case=%s file=%s", SafeStr(case["case_id"]), SafeStr(file_id)
            )
            return entry

    def add_device_log(
        self,
        case: dict[str, Any],
        file_id: str,
        filename: str,
        data: bytes,
        meta: dict[str, Any],
    ) -> dict[str, Any]:
        """A device-log exhibit (BT01): kept beside the message exhibits under the same label
        space, read only by the device-record routes. `meta` holds the SHA-256, size and the
        examiner's declaration (column names and reading rules, never cell values); the audit
        records the same."""
        with self._lock:
            self._fresh(case)
            if file_id in exhibit_ids(case):
                raise FileExistsError(file_id)
            path = self._file_path(case["case_id"], file_id)
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            _write_atomic(path, data)
            entry: dict[str, Any] = {
                "file_id": file_id,
                "filename": filename,
                "added_at": _iso(self._clock()),
                **meta,
            }
            case.setdefault("device_logs", []).append(entry)
            case["updated_at"] = entry["added_at"]
            self._write(case)
            try:
                self._audit.append(
                    "case_device_log_added",
                    case_id=case["case_id"],
                    file_id=file_id,
                    file_sha256=meta["sha256"],
                    file_bytes=len(data),
                    declaration=meta["declaration"],
                )
            except OSError:
                case["device_logs"].pop()
                self._write(case)
                path.unlink(missing_ok=True)
                raise
            log.info(
                "case device log added case=%s file=%s",
                SafeStr(case["case_id"]),
                SafeStr(file_id),
            )
            return entry

    def add_clock_declaration(
        self, case_id: str, body: dict[str, Any], sha256: str, limit: int
    ) -> tuple[dict[str, Any], bool]:
        """Save the next version of a device's clock declaration (BT01, experimental). A body
        equal to the device's latest version returns that version unchanged. Versions are never
        edited. The audit records the device, version and hash only. Raises OverflowError when
        the case already keeps `limit` versions."""
        with self._lock:
            case = self._read(case_id)
            if case is None:
                raise FileNotFoundError(case_id)
            saved: list[dict[str, Any]] = case.setdefault("clock_declarations", [])
            device = body["device_file_id"]
            mine = [d for d in saved if d["device_file_id"] == device]
            if mine and mine[-1]["declaration_sha256"] == sha256:
                return mine[-1], False
            if len(saved) >= limit:
                raise OverflowError(limit)
            entry = {
                "device_file_id": device,
                "version": len(mine) + 1,
                "declaration_sha256": sha256,
                "saved_at": _iso(self._clock()),
                "body": body,
            }
            saved.append(entry)
            self._write(case)
            try:
                self._audit.append(
                    "case_clock_declaration_saved",
                    case_id=case_id,
                    file_id=device,
                    declaration_version=entry["version"],
                    declaration_sha256=sha256,
                )
            except OSError:
                saved.pop()
                self._write(case)
                raise
            return entry, True

    def _released(self, case_id: str, file_id: str) -> bool:
        """`is_released` for the case as stored now (call under the lock)."""
        try:
            st = (self._case_dir(case_id) / "case.json").stat()
            key: tuple[int, int, int] | None = (st.st_ino, st.st_mtime_ns, st.st_size)
        except OSError:
            key = None
        hit = self._release_cache.get(case_id)
        if key is not None and hit is not None and hit[0] == key:
            return hit[1] is None or file_id in hit[1]
        case = self._read(case_id) or {}
        session = active_session(case)  # an unreadable session raises: never cached
        released = None if session is None else session.released_file_ids()
        if key is not None:
            self._release_cache[case_id] = (key, released)
        return released is None or file_id in released

    def file_bytes(self, case_id: str, file_id: str) -> bytes | None:
        with self._lock:
            if not self._released(case_id, file_id):
                raise not_released()
            try:
                return self._file_path(case_id, file_id).read_bytes()
            except FileNotFoundError:
                return None

    def replace_preview(self, case: dict[str, Any], file_id: str, preview: dict[str, Any]) -> None:
        with self._lock:
            self._fresh(case)
            for f in case["files"]:
                if f["file_id"] == file_id:
                    f["preview"] = preview
            self._write(case)

    def delete_file(self, case: dict[str, Any], file_id: str) -> bool:
        with self._lock:
            self._fresh(case)
            if file_id not in exhibit_ids(case):
                return False
            self.check_no_hold(case["case_id"], "exhibit_delete", file_id)
            case["files"] = [f for f in case["files"] if f["file_id"] != file_id]
            for key in ("artifacts", "device_logs"):
                if key in case:
                    case[key] = [f for f in case[key] if f["file_id"] != file_id]
            for side in _SIDES:
                choice = case["choices"].get(side)
                if choice is not None and choice["file_id"] == file_id:
                    case["choices"][side] = None
            case["links"] = [
                k
                for k in case.get("links", [])
                if file_id not in (k["a"]["file_id"], k["b"]["file_id"])
            ]
            case["updated_at"] = _iso(self._clock())
            self._write(case)
            self._file_path(case["case_id"], file_id).unlink(missing_ok=True)
            # Its derivatives (RP07 previews) go with it: derivatives/<kind>/<file_id>/.
            for kept in (self._case_dir(case["case_id"]) / "derivatives").glob(f"*/{file_id}"):
                shutil.rmtree(kept, ignore_errors=True)
            search_index.drop_file(self._case_dir(case["case_id"]), file_id)  # RP04
            self._audit_safe("case_file_deleted", case_id=case["case_id"], file_id=file_id)
            log.info(
                "case file deleted case=%s file=%s", SafeStr(case["case_id"]), SafeStr(file_id)
            )
            return True

    def set_tags(
        self, case: dict[str, Any], file_id: str, tags: builtins.list[str]
    ) -> dict[str, Any] | None:
        """Replace a file's tags (F10); one `file_tagged` / `file_untagged` event per change.
        Tags are the examiner's labels: kept in clear in the case, but written to the audit
        trail as SHA-256 only (like the case name), since a label may name a person."""
        with self._lock:
            self._fresh(case)
            entry: dict[str, Any] | None = next(
                (f for f in case["files"] if f["file_id"] == file_id), None
            )
            if entry is None:
                return None
            before: builtins.list[str] = entry.get("tags", [])
            old = {t.casefold() for t in before}
            new = {t.casefold() for t in tags}
            added = [t for t in tags if t.casefold() not in old]
            removed = [t for t in before if t.casefold() not in new]
            if tags == before:
                return entry
            entry["tags"] = tags
            case["updated_at"] = _iso(self._clock())
            self._write(case)
            try:
                for event, changed in (("file_untagged", removed), ("file_tagged", added)):
                    for t in changed:
                        self._audit.append(
                            event,
                            case_id=case["case_id"],
                            file_id=file_id,
                            tag_sha256=sha256_hex(t),
                            n_tags=len(tags),
                        )
            except OSError:
                entry["tags"] = before
                self._write(case)
                raise
            log.info(
                "case file tags set case=%s file=%s", SafeStr(case["case_id"]), SafeStr(file_id)
            )
            return entry

    def update(self, case: dict[str, Any], changes: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._fresh(case)
            before = {_link_key(k): k for k in case.get("links", [])}
            now = _iso(self._clock())
            case.update(changes)
            case["updated_at"] = now
            if "notes" in changes:
                # The examiner's notes are one document per case; each save is a new revision.
                case["notes_revision"] = case.get("notes_revision", 0) + 1
                case["notes_saved_at"] = now
            self._write(case)
            if "notes" in changes:
                # Revision, length and hash only: the notes are examiner text (rule 4).
                self._audit.append(
                    "note_saved",
                    case_id=case["case_id"],
                    note_revision=case["notes_revision"],
                    note_length=len(changes["notes"]),
                    note_sha256=sha256_hex(changes["notes"]),
                )
            others = sorted(k for k in changes if k != "notes")
            if not others:
                log.info("case notes saved case=%s", SafeStr(case["case_id"]))
                return case
            fields: dict[str, Any] = {"changed": others}
            choices = changes.get("choices")
            if choices is not None:
                for side in _SIDES:
                    c = choices[side]
                    fields[f"{side}_file_id"] = c["file_id"] if c else None
                    fields[f"{side}_account_sha256"] = sha256_hex(c["account"]) if c else None
            if "links" in changes:
                # Linked accounts are subjects of the case: counts only, never names.
                fields["n_links"] = len(changes["links"])
            if "retention_days" in changes:
                fields["retention_days"] = changes["retention_days"]
                fields["delete_after"] = _iso(self.delete_after(case))
            self._audit.append("case_updated", case_id=case["case_id"], **fields)
            if "links" in changes:
                after = {_link_key(k): k for k in changes["links"]}
                for event, gone in (
                    ("accounts_unlinked", [v for k, v in before.items() if k not in after]),
                    ("accounts_linked", [v for k, v in after.items() if k not in before]),
                ):
                    for link in gone:
                        self._audit.append(event, case_id=case["case_id"], **_link_fields(link))
            log.info("case updated case=%s", SafeStr(case["case_id"]))
            return case

    def add_comparison(self, case_id: str, entry: dict[str, Any]) -> None:
        """Keep a comparison run from the case with the case (account names stay in case.json,
        like links; the audit trail gets the comparison event with hashes only)."""
        with self._lock:
            case = self._read(case_id)
            if case is None:
                return
            case.setdefault("comparisons", []).append(entry)
            case["comparisons"] = case["comparisons"][-500:]
            case["updated_at"] = _iso(self._clock())
            self._write(case)

    def add_screening(self, case_id: str, entry: dict[str, Any]) -> None:
        """Keep an exploratory Cross-compare run's pairing facts (file hashes, usable account
        names in order, profile and genre) with the case, so a pair can later be specified
        from what was actually screened (T02). The last SCREENINGS_KEPT runs are kept."""
        with self._lock:
            case = self._read(case_id)
            if case is None:
                return
            case["screenings"] = [*case.get("screenings", []), entry][-SCREENINGS_KEPT:]
            self._write(case)

    def add_spec(
        self, case_id: str, spec: dict[str, Any], audit: Callable[[], None] | None = None
    ) -> tuple[dict[str, Any], bool]:
        """Keep a comparison specification with the case (T02). Specs are content-addressed:
        an identical spec returns the one already kept, never a changed copy. Returns the
        kept spec and whether it is new. A new spec's `audit` runs under the store lock after
        the write; if it raises, the case is written back as it was (the new spec removed and
        any spec evicted by the SPECS_KEPT limit restored) and the error is re-raised."""
        with self._lock:
            case = self._read(case_id)
            if case is None:
                raise FileNotFoundError(case_id)
            specs: dict[str, Any] = case.setdefault("specs", {})
            kept = specs.get(spec["spec_id"])
            if kept is not None:
                return kept, False
            before = {"specs": dict(specs), "updated_at": case.get("updated_at")}
            specs[spec["spec_id"]] = spec
            if len(specs) > SPECS_KEPT:
                case["specs"] = dict(list(specs.items())[-SPECS_KEPT:])
            case["updated_at"] = _iso(self._clock())
            self._write(case)
            if audit is not None:
                try:
                    audit()
                except BaseException:
                    case.update(before)
                    self._write(case)
                    raise
            return spec, True

    def record(self, case_id: str, event: str, **fields: Any) -> dict[str, Any]:
        """Append a case event to the audit trail (raises OSError if it cannot be written)."""
        entry = self._audit.append(event, case_id=case_id, **fields)
        log.info("case event case=%s event=%s", SafeStr(case_id), SafeStr(event))
        return entry

    def check_view(self, case_id: str | None, file_id: str | None) -> None:
        """Before reading a file for viewing: `case_id` and `file_id` come together and name a
        file of a saved case (400 / 404 otherwise)."""
        if (case_id is None) != (file_id is None):
            raise ApiError(400, "malformed_request", "case_id and file_id go together.")
        if case_id is not None:
            case = self.get(case_id)
            if case is None or not any(f["file_id"] == file_id for f in case["files"]):
                raise not_found()

    def record_view(
        self,
        case_id: str,
        file_id: str,
        data: bytes,
        kind: str,
        n_shown: int,
        account: str | None = None,
        reasons: builtins.list[str] | None = None,
        ref: tuple[str, int] | None = None,
    ) -> None:
        """Record that message text from a case file was shown to the examiner: which file,
        which account (hashed), which removal reasons or message ref, and how many items.
        Never the text.
        Raises ApiError 404 when the case or the file is unknown, 500 when the trail can't be
        written (the text is then not returned)."""
        case = self.get(case_id)
        if case is None or not any(f["file_id"] == file_id for f in case["files"]):
            raise not_found()
        fields: dict[str, Any] = {
            "kind": kind,
            "file_id": file_id,
            "file_sha256": sha256_hex(data),
            "n_shown": n_shown,
        }
        if account is not None:
            fields["account_sha256"] = sha256_hex(account)
        if reasons is not None:
            fields["reasons"] = reasons
        if ref is not None:
            # A resolved MessageRef (Phase 01): its parse revision and row, never the text.
            fields["parse_revision"], fields["row_index"] = ref
        try:
            self.record(case_id, "content_viewed", **fields)
        except OSError:
            raise _audit_failed() from None

    def history(self, case_id: str) -> builtins.list[dict[str, Any]]:
        """The case's audit events, oldest first, plus exports and deletions of comparisons
        started from it. Only the fields of `CaseEvent` are kept."""
        entries = self._audit.entries()
        mine = [e for e in entries if e.get("case_id") == case_id]
        jobs = {e["job_id"] for e in mine if e.get("event") == "comparison_started"}
        out = [
            e
            for e in entries
            if (e.get("case_id") == case_id and e.get("event") in _CASE_EVENTS)
            or (e.get("event") in _JOB_EVENTS and e.get("job_id") in jobs)
        ]
        case = self._read(case_id) or {}
        out = [e for e in out if history_visible(case, e)]
        return [{k: v for k, v in e.items() if k in _HISTORY_FIELDS} for e in out]

    def delete(self, case_id: str) -> bool:
        with self._lock:
            case = self._read(case_id)
            if case is None:
                return False
            self.check_no_hold(case_id, "case_delete")
            self._remove(case_id)
            self._audit_safe("case_deleted", case_id=case_id, n_files=len(case["files"]))
            log.info("case deleted case=%s", SafeStr(case_id))
            return True


# -- HTTP ---------------------------------------------------------------------------------


def case_store(request: Request) -> CaseStore:
    store: CaseStore = request.app.state.cases
    return store


Store = Annotated[CaseStore, Depends(case_store)]
CaseIdPath = Annotated[str, PathParam(pattern=CASE_ID_PATTERN)]
FileIdPath = Annotated[str, PathParam(pattern=CASE_FILE_ID_PATTERN)]

# ER07: every case route passes the review-session guard (review_blinding.py).
cases_router = APIRouter(
    prefix="/v1/cases", tags=["cases"], dependencies=[Depends(review_session_guard)]
)

_ERR = error_responses(400, 404)


def _summary(case: dict[str, Any]) -> CaseSummary:
    return CaseSummary(
        case_id=case["case_id"],
        name=case["name"],
        description=case.get("description", ""),
        created_at=case["created_at"],
        updated_at=case["updated_at"],
        retention_days=case["retention_days"],
        delete_after=CaseStore.delete_after(case),
        n_files=len(case["files"]),
        n_exhibits=len(exhibit_ids(case)),
        n_comparisons=len(case.get("comparisons", [])),
        n_links=len(case.get("links", [])),
    )


async def _recompute_preview(
    svc: Svc, store: CaseStore, case: dict[str, Any], f: dict[str, Any]
) -> ParsePreviewResponse:
    data = store.file_bytes(case["case_id"], f["file_id"]) or b""
    upload = UploadFile(
        file=io.BytesIO(data),
        filename=f["filename"],
        headers=Headers({"content-type": "application/octet-stream"}),
    )
    mapping = f.get("mapping")
    preview = await parse_preview(upload, svc, None if mapping is None else json.dumps(mapping))
    store.replace_preview(case, f["file_id"], preview.model_dump(mode="json"))
    return preview


async def _file_out(
    svc: Svc, store: CaseStore, case: dict[str, Any], f: dict[str, Any]
) -> CaseFileOut:
    try:
        preview = ParsePreviewResponse.model_validate(f["preview"])
    except ValidationError:
        # Stored by an older preview shape: read the facts again from the kept bytes.
        preview = await _recompute_preview(svc, store, case, f)
    if preview.parser_version != PARSER_VERSION:
        # Stored by another parser (its speaker names may differ): read the kept bytes again.
        # If they can't be read, the stored facts stay (the modules report the exhibit).
        with contextlib.suppress(ApiError):
            preview = await _recompute_preview(svc, store, case, f)
    return CaseFileOut(
        file_id=f["file_id"],
        filename=f["filename"],
        added_at=f["added_at"],
        preview=preview,
        mapping_source=f.get("mapping_source"),
        tags=f.get("tags", []),
    )


async def _case_out(svc: Svc, store: CaseStore, case: dict[str, Any]) -> CaseResponse:
    choices = case["choices"]
    return CaseResponse(
        **_summary(case).model_dump(),
        choices=CaseChoices(
            known=CaseChoice(**choices["known"]) if choices["known"] else None,
            questioned=CaseChoice(**choices["questioned"]) if choices["questioned"] else None,
        ),
        notes=case["notes"],
        notes_revision=case.get("notes_revision", 0),
        notes_saved_at=case.get("notes_saved_at"),
        links=[CaseLink.model_validate(k) for k in case.get("links", [])],
        files=[await _file_out(svc, store, case, f) for f in case["files"]],
        comparisons=[  # ER02 keeps `review` facts with each comparison; they are not listed here
            CaseComparison.model_validate({k: v for k, v in c.items() if k != "review"})
            for c in case.get("comparisons", [])
        ],
    )


def _get(store: CaseStore, case_id: str) -> dict[str, Any]:
    case = store.get(case_id)
    if case is None:
        raise not_found()
    return case


def _retention(settings: Settings, days: int) -> int:
    if days > settings.max_case_retention_days:
        raise ApiError(
            422,
            "retention_too_long",
            f"retention_days must be at most {settings.max_case_retention_days}.",
        )
    return days


def _audit_failed() -> ApiError:
    return ApiError(500, "internal_error", "Could not record the audit trail.")


def _checked_links(
    links: list[CaseLink],
    speakers: dict[str, set[str]],
    legacy: set[frozenset[tuple[str, str]]],
) -> list[dict[str, Any]]:
    """Every linked account must exist in the case; no account linked to itself; no repeats.
    Every link needs a basis (and a note when the basis is `other`), except a link in `legacy`:
    one saved before the basis existed, which may keep `basis: null`. Errors never echo a name
    or note."""
    out: list[dict[str, Any]] = []
    seen: set[frozenset[tuple[str, str]]] = set()
    for i, link in enumerate(links):
        ends = [(c.file_id, c.account) for c in (link.a, link.b)]
        if any(acc not in speakers.get(fid, set()) for fid, acc in ends):
            raise ApiError(422, "unknown_link", f"links[{i}]: no such account in that file.")
        key = frozenset(ends)
        if len(key) == 1:
            raise ApiError(422, "self_link", f"links[{i}]: an account cannot be linked to itself.")
        if key in seen:
            raise ApiError(422, "duplicate_link", f"links[{i}]: these accounts are already linked.")
        seen.add(key)
        note = (link.basis_note or "").strip() or None
        if link.basis is None and key not in legacy:
            raise ApiError(
                422, "link_basis_missing", f"links[{i}]: say what the link is based on (basis)."
            )
        if link.basis == "other" and note is None:
            raise ApiError(
                422, "link_note_missing", f"links[{i}]: a basis of 'other' needs a short note."
            )
        out.append({**link.model_dump(), "basis_note": note})
    return out


@cases_router.post(
    "",
    status_code=201,
    response_model=CaseResponse,
    responses=error_responses(400, 422, 500),
    summary="Create a case saved on this machine",
)
async def create_case(body: CaseCreateRequest, svc: Svc, store: Store) -> CaseResponse:
    days = _retention(svc.settings, body.retention_days or svc.settings.case_retention_days)
    try:
        case = store.create(body.name, days, body.description or "")
    except OSError:
        raise _audit_failed() from None
    return await _case_out(svc, store, case)


@cases_router.get("", response_model=CaseListResponse, summary="List saved cases")
def list_cases(store: Store) -> CaseListResponse:
    return CaseListResponse(cases=[_summary(c) for c in store.list()])


@cases_router.get("/{case_id}", response_model=CaseResponse, responses=_ERR)
async def get_case(case_id: CaseIdPath, svc: Svc, store: Store) -> CaseResponse:
    return await _case_out(svc, store, _get(store, case_id))


@cases_router.patch(
    "/{case_id}",
    response_model=CaseResponse,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Change a case's name, notes, known/questioned choices, linked accounts or retention",
)
async def update_case(
    case_id: CaseIdPath, body: CaseUpdateRequest, svc: Svc, store: Store
) -> CaseResponse:
    case = _get(store, case_id)
    sent = body.model_fields_set
    changes: dict[str, Any] = {}
    if "name" in sent and body.name is not None:
        changes["name"] = body.name
    if "description" in sent and body.description is not None:
        changes["description"] = body.description
    if "notes" in sent and body.notes is not None and body.notes != case["notes"]:
        _check_notes_base(case, body.notes_base_revision)
        changes["notes"] = body.notes
    if "retention_days" in sent and body.retention_days is not None:
        changes["retention_days"] = _checked_retention(
            svc.settings, store, case, body.retention_days
        )
    speakers = {
        f["file_id"]: {s["speaker"] for s in f["preview"].get("speakers", [])}
        for f in case["files"]
    }
    if "links" in sent and body.links is not None:
        # Only links saved before the basis existed may stay without one: a link stored with a
        # basis can't lose it by being re-sent with `basis: null` (review 2026-12-01).
        legacy = {_link_key(k) for k in case.get("links", []) if k.get("basis") is None}
        changes["links"] = _checked_links(body.links, speakers, legacy)
    if sent & set(_SIDES):
        changes["choices"] = _checked_choices(case, body, speakers)
    if changes:
        try:
            case = store.update(case, changes)
        except OSError:
            raise _audit_failed() from None
    return await _case_out(svc, store, case)


def _check_notes_base(case: dict[str, Any], base: int | None) -> None:
    """Refuse notes saved from another tab or window since this text was opened, rather than
    overwrite them (review 2026-12-01). The notes are never echoed."""
    if base is not None and base != case.get("notes_revision", 0):
        raise ApiError(
            409,
            "notes_conflict",
            "The case notes were changed in another tab or window after you opened them, "
            "so yours were not saved. Copy your text, open the case again to see the newer "
            "notes, then add your changes.",
        )


def _checked_retention(
    settings: Settings, store: CaseStore, case: dict[str, Any], requested: int
) -> int:
    days = _retention(settings, requested)
    if CaseStore.delete_after({**case, "retention_days": days}) <= store.now():
        raise ApiError(
            422, "retention_in_past", "That retention would end before now; keep it longer."
        )
    return days


def _checked_choices(
    case: dict[str, Any], body: CaseUpdateRequest, speakers: dict[str, set[str]]
) -> dict[str, Any]:
    """The sides as updated: each sent side must name an account in its file, and they differ."""
    choices = dict(case["choices"])
    for side in _SIDES:
        if side not in body.model_fields_set:
            continue
        choice: CaseChoice | None = getattr(body, side)
        if choice is not None and choice.account not in speakers.get(choice.file_id, set()):
            # Do not echo the account name back.
            raise ApiError(422, "unknown_choice", f"{side}: no such account in that file.")
        choices[side] = choice.model_dump() if choice is not None else None
    k, q = choices["known"], choices["questioned"]
    if k is not None and k == q:
        raise ApiError(422, "same_choice", "Known and questioned must be different accounts.")
    return choices


@cases_router.delete(
    "/{case_id}",
    status_code=204,
    responses=error_responses(400, 404, 409),
    summary="Delete a case and its files from this machine",
)
def delete_case(case_id: CaseIdPath, store: Store) -> None:
    if not store.delete(case_id):
        raise not_found()


@cases_router.get("/{case_id}/files", response_model=CaseFilesResponse, responses=_ERR)
async def list_case_files(case_id: CaseIdPath, svc: Svc, store: Store) -> CaseFilesResponse:
    case = _get(store, case_id)
    return CaseFilesResponse(files=[await _file_out(svc, store, case, f) for f in case["files"]])


@cases_router.post(
    "/{case_id}/files",
    status_code=201,
    response_model=CaseFileOut,
    responses=error_responses(400, 404, 409, 413, 415, 422, 500),
    summary="Add a file to a case (kept on this machine; only its counts come back)",
)
async def add_case_file(
    case_id: CaseIdPath,
    svc: Svc,
    store: Store,
    file: Annotated[UploadFile, File()],
    file_id: Annotated[
        str | None,
        Form(
            pattern=CASE_FILE_ID_PATTERN,
            description="Exhibit label (E1, E2, ...). Omitted = the next free label.",
        ),
    ] = None,
    mapping: Annotated[
        str | None,
        Form(
            max_length=2000,
            description="CSV / JSON records: the approved field mapping (see /v1/parse-preview). "
            "Kept with the file so the case reads it the same way when reopened.",
        ),
    ] = None,
    mapping_source: Annotated[
        Literal["assistant", "heuristic", "examiner"] | None,
        Form(description="Where the approved mapping came from (recorded in the audit trail)."),
    ] = None,
    mapping_proposal: Annotated[
        str | None,
        Form(
            max_length=4000,
            description="The suggestion shown before the mapping was approved, as JSON "
            "{source, mapping, rejected_because} (field paths and check codes only). Recorded "
            "in the audit trail even when the approved mapping differs from it.",
        ),
    ] = None,
) -> CaseFileOut:
    shown = _proposal_form(mapping_proposal)
    case = _get(store, case_id)
    taken = exhibit_ids(case)
    if len(taken) >= svc.settings.max_case_files:
        raise ApiError(
            409, "case_full", f"A case holds at most {svc.settings.max_case_files} files."
        )
    if file_id is None:
        file_id = f"E{max((int(t[1:]) for t in taken), default=0) + 1}"
    if file_id in taken:
        raise ApiError(409, "conflict", "That exhibit label is already used in this case.")
    # Same checks and facts as /v1/parse-preview (format, size limit, unusable content).
    preview = await parse_preview(file, svc, mapping)
    await file.seek(0)
    data = await file.read()
    filename = (file.filename or "")[-255:]
    source = mapping_source if preview.mapping is not None else None
    proposal = None
    if shown is not None and preview.mapping is not None:
        # Only the file's own listed field paths may be recorded (never free text).
        listed = {
            f.path for f in file_structure(data, max_bytes=svc.settings.max_file_bytes).fields
        }
        suggested = shown.mapping.model_dump().values() if shown.mapping else []
        if any(p is not None and p not in listed for p in suggested):
            raise ApiError(
                400,
                "invalid_mapping_proposal",
                "mapping_proposal: the suggested fields aren't among the file's listed fields.",
            )
        proposal = shown.model_dump(mode="json")
    try:
        entry = store.add_file(
            case, file_id, filename, data, preview.model_dump(mode="json"), source, proposal
        )
    except FileExistsError:
        # Taken by another request while this file was being read.
        raise ApiError(
            409, "conflict", "That exhibit label is already used in this case."
        ) from None
    except OSError:
        raise _audit_failed() from None
    return await _file_out(svc, store, case, entry)


_SPACES = re.compile(r"\s+")
# Control characters, and text-direction controls that would make a tag display as something
# other than what is stored (e.g. U+202E right-to-left override; review 2026-12-01).
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def _clean_tags(raw: list[str]) -> list[str]:
    """Trim, collapse spaces, drop empties and repeats (ignoring case). Errors never echo a tag."""
    out: list[str] = []
    seen: set[str] = set()
    for i, t in enumerate(raw):
        if _CONTROL.search(t.replace("\t", " ").replace("\n", " ")):
            raise ApiError(
                422,
                "invalid_tag",
                f"tags[{i}]: control or text-direction characters aren't allowed.",
            )
        tag = _SPACES.sub(" ", t).strip()
        if not tag:
            continue
        if len(tag) > CASE_TAG_MAX_CHARS:
            raise ApiError(
                422, "tag_too_long", f"tags[{i}]: at most {CASE_TAG_MAX_CHARS} characters."
            )
        if tag.casefold() in seen:
            continue
        seen.add(tag.casefold())
        out.append(tag)
    if len(out) > CASE_TAGS_MAX:
        raise ApiError(422, "too_many_tags", f"A file can have at most {CASE_TAGS_MAX} tags.")
    return out


@cases_router.put(
    "/{case_id}/files/{file_id}/tags",
    response_model=CaseFileOut,
    responses=error_responses(400, 404, 422, 500),
    summary="Replace a file's tags (the examiner's own labels; never used in scoring)",
)
async def set_case_file_tags(
    case_id: CaseIdPath, file_id: FileIdPath, body: CaseFileTagsRequest, svc: Svc, store: Store
) -> CaseFileOut:
    case = _get(store, case_id)
    tags = _clean_tags(body.tags)
    try:
        entry = store.set_tags(case, file_id, tags)
    except OSError:
        raise _audit_failed() from None
    if entry is None:
        raise not_found()
    return await _file_out(svc, store, case, entry)


def _proposal_form(raw: str | None) -> MappingProposalShown | None:
    """The suggestion shown before approval (JSON form field). Errors never echo it."""
    if raw is None or not raw.strip():
        return None
    try:
        return MappingProposalShown.model_validate_json(raw)
    except ValidationError:
        raise ApiError(
            400,
            "invalid_mapping_proposal",
            "mapping_proposal: expected a JSON object {source, mapping, rejected_because}.",
        ) from None


@cases_router.get(
    "/{case_id}/files/{file_id}/content",
    response_class=Response,
    responses={
        200: {"content": {"application/octet-stream": {}}, "description": "The bytes as added."},
        **_ERR,
    },
    summary="The file's bytes as added, so this machine's browser can compare it again",
)
def get_case_file_content(case_id: CaseIdPath, file_id: FileIdPath, store: Store) -> Response:
    case = _get(store, case_id)
    if not any(f["file_id"] == file_id for f in case["files"]):
        raise not_found()
    data = store.file_bytes(case_id, file_id)
    if data is None:
        raise not_found()
    return Response(
        data, media_type="application/octet-stream", headers={"Cache-Control": "no-store"}
    )


@cases_router.delete(
    "/{case_id}/files/{file_id}",
    status_code=204,
    responses=error_responses(400, 404, 409),
    summary="Remove a file (and its bytes) from a case",
)
def delete_case_file(case_id: CaseIdPath, file_id: FileIdPath, store: Store) -> None:
    case = _get(store, case_id)
    if not store.delete_file(case, file_id):
        raise not_found()


@cases_router.get(
    "/{case_id}/history",
    response_model=CaseHistoryResponse,
    responses=_ERR,
    summary="The case's audit events (ids, hashes and times only; never names, notes or text)",
)
def case_history(case_id: CaseIdPath, svc: Svc, store: Store) -> CaseHistoryResponse:
    _get(store, case_id)
    return CaseHistoryResponse(
        case_id=case_id,
        events=[CaseEvent.model_validate(e) for e in store.history(case_id)],
        audit_persistent=svc.audit.persistent,
    )


@cases_router.post(
    "/{case_id}/plan-approvals",
    response_model=CaseEvent,
    status_code=201,
    responses=error_responses(400, 404, 500),
    summary="Record that the examiner approved an assistant proposal (names stored hashed)",
)
def approve_plan(case_id: CaseIdPath, body: PlanApprovalRequest, store: Store) -> CaseEvent:
    _get(store, case_id)
    try:
        entry = store.record(
            case_id,
            "plan_approved",
            tool=body.tool,
            known_file_id=body.known.file_id,
            questioned_file_id=body.questioned.file_id,
            known_account_sha256=sha256_hex(body.known.account),
            questioned_account_sha256=sha256_hex(body.questioned.account),
        )
    except OSError:
        raise _audit_failed() from None
    return CaseEvent.model_validate({k: v for k, v in entry.items() if k in _HISTORY_FIELDS})
