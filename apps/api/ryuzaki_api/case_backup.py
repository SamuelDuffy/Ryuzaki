"""FF11: portable, verified case backup and restore onto another machine.

Built from the LE03 purge and restore machinery (the case-folder `inventory`, its `area`s, the
scope digest and manifest `parity`) and verified with the RP09 package rules (safe paths,
`SHA256SUMS`, canonical manifest; `backup_verify.py`). Kept apart from both: a purge moves a case
within one store; an exhibit package is a read-only selection for a reader; a backup is the whole
case, restorable into a different store with a different storage path.

Routes:

- `GET  /v1/cases/{case_id}/backups`: what a backup would carry now, the backups kept for the
  case and the audit trails of the backups it was restored from.
- `POST /v1/cases/{case_id}/backups`: make a backup (case name typed again, role, reason). The
  ZIP is verified before the export is recorded (`case_backup_created`), then kept inside the
  case folder (`backups/`, so it goes with the case under its retention, and is never nested
  into a later backup).
- `GET  /v1/cases/{case_id}/backups/{backup_id}/content`: the ZIP (recorded per download).
- `GET  /v1/lab/backups`: every case with its backups.
- `POST /v1/lab/backups/uploads`: receive a backup for restore and check it (offline checks,
  this store's policy, a taken case id). Nothing of a case is written.
- `POST /v1/lab/backups/uploads/{upload_id}/restore`: restore after the case name is typed
  again. Everything is checked again; the case is written into a private staging folder,
  matched file by file against the manifest (LE03 `parity`) and only then moved into the store
  in one rename. Any failure leaves no case, no staging and a `case_backup_restore_refused`
  entry with its refusal codes.
- `DELETE /v1/lab/backups/uploads/{upload_id}`: discard a received backup.

Audit: export (`case_backup_created`, `case_backup_downloaded`) and restore
(`case_backup_restored`, `case_backup_restore_refused`) are separate events. Ids, hashes,
counts, codes and role labels only; never the case name, file names or content.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import zipfile
from pathlib import Path
from typing import Annotated, Any

from fastapi import File, Response, UploadFile
from fastapi import Path as PathParam
from fastapi.responses import FileResponse
from ryuzaki_core.custody import verify_chain
from ryuzaki_core.ingest import PARSER_VERSION
from ryuzaki_core.lifecycle import parity, scope_digest
from ryuzaki_core.schemas.backup import (
    BACKUP_ID_PATTERN,
    BackupExcluded,
    BackupOptional,
    BackupPrerequisites,
    BackupProtection,
    BackupSummary,
    BackupTrail,
    CaseBackupManifest,
    RefusalCode,
)
from ryuzaki_core.schemas.custody import CUSTODY_EVENT_SCHEMA_VERSION, CustodyEvent
from ryuzaki_core.schemas.lifecycle import LIFECYCLE_EVENT_SCHEMA_VERSION, ManifestFile

from . import backup_verify, search_index
from .audit import canonical, sha256_hex
from .case_lifecycle import (
    LifecycleUnreadable,
    append_lifecycle,
    area,
    inventory,
    read_lifecycle,
)
from .cases import (
    _JOB_EVENTS,
    CASE_VERSION,
    CaseIdPath,
    CaseStore,
    Store,
    _audit_failed,
    _get,
    cases_router,
    exhibit_ids,
)
from .errors import ApiError, error_responses, not_found
from .intake import Runner
from .lab import lab_router
from .lifecycle import PURGED_DIR
from .log_redaction import SafeStr
from .review_blinding import active_session
from .routes import Svc
from .settings import API_VERSION, Settings
from .transport_backup import (
    BackupCheck,
    BackupRecordOut,
    BackupRestoreOut,
    BackupRestoreRequest,
    BackupScopeOut,
    BackupsQueueResponse,
    BackupsQueueRow,
    BackupUploadOut,
    CaseBackupCreated,
    CaseBackupRequest,
    CaseBackupsOut,
    PriorTrailOut,
)
from .transport_custody import PurgeArea

log = logging.getLogger("ryuzaki_api.case_backup")

BackupIdPath = Annotated[str, PathParam(pattern=BACKUP_ID_PATTERN)]
BACKUPS_DIR = "backups"
PRIOR_TRAILS = Path("lab") / "prior_trails"
RESTORING_DIR = "_restoring"
UPLOADS_KEPT = 3
_AREAS = ("originals", "derivatives", "indexes", "intake_staging", "lab_records", "case_records")
_OPEN_BATCH = frozenset({"open", "processing"})
_SQLITE = ("index/search.sqlite", "review/review.sqlite")
_HANDLING = (
    "Not encrypted. Holds the original evidence and the examiner's records as stored: keep it "
    "under the same custody, access and retention rules as the case itself."
)


def backup_body_limits(settings: Settings) -> tuple[tuple[str, re.Pattern[str], int], ...]:
    """The upload route's own body limit (one backup, up to `max_backup_bytes`)."""
    return (
        ("POST", re.compile(r"/v1/lab/backups/uploads"), settings.max_backup_bytes + 64 * 1024),
    )


# -- reading a case folder ----------------------------------------------------------------------


def _is_preview(path: str) -> bool:
    return path.startswith("derivatives/preview/")


def _rule(path: str) -> str | None:
    """Files never carried: earlier backups, and SQLite's transient files (the databases are
    checkpointed first, so the main files hold every committed change)."""
    if path.startswith(BACKUPS_DIR + "/"):
        return "earlier_backups"
    if path.endswith(("-wal", "-shm", "-journal")):
        return "sqlite_transient"
    return None


def _files(case_dir: Path) -> list[tuple[str, Path, int]]:
    out: list[tuple[str, Path, int]] = []
    for p in sorted(case_dir.rglob("*")):
        if p.is_file() and not p.is_symlink():
            out.append((p.relative_to(case_dir).as_posix(), p, p.stat().st_size))
    return out


def _checkpoint(case_dir: Path) -> None:
    """Fold each case database's write-ahead log into the database file, so the file alone is
    the database (409 when a writer holds it)."""
    with search_index.index_lock():
        for rel in _SQLITE:
            path = case_dir / rel
            if not path.exists():
                continue
            conn = sqlite3.connect(path, timeout=10.0)
            try:
                busy = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
            finally:
                conn.close()
            if busy:
                raise ApiError(409, "case_busy", "The case is being written. Try again shortly.")


def _count(db: Path, table: str) -> int:
    if not db.exists():
        return 0
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return int(conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0])
    except sqlite3.Error:
        return 0
    finally:
        conn.close()


def _json_rows(path: Path, key: str) -> int:
    try:
        rows = json.loads(path.read_bytes())[key]
    except (OSError, ValueError, KeyError, TypeError):
        return 0
    return len(rows) if isinstance(rows, list) else 0


def summary(case_dir: Path, case: dict[str, Any], n_open_intake: int) -> BackupSummary:
    return BackupSummary(
        n_exhibits=len(exhibit_ids(case)),
        n_message_files=len(case.get("files", [])),
        n_findings=_json_rows(case_dir / "findings.json", "findings"),
        n_review_items=_count(case_dir / "review" / "review.sqlite", "items"),
        n_review_notes=_count(case_dir / "review" / "review.sqlite", "notes"),
        n_saved_searches=_count(case_dir / "index" / "search.sqlite", "saved_queries"),
        n_custody_events=_json_rows(case_dir / "lab" / "custody.json", "events"),
        n_lifecycle_events=_json_rows(case_dir / "lab" / "lifecycle.json", "events"),
        note_revision=int(case.get("notes_revision", 0)),
        n_open_intake=n_open_intake,
        retention_days=int(case.get("retention_days", 0)),
    )


def _trail(store: CaseStore, case_id: str) -> list[dict[str, Any]]:
    """The case's entries of this deployment's audit trail, as written (the history's selection
    before its field filter: the case's own events and those of comparisons it started)."""
    entries = store._audit.entries()
    jobs = {
        e["job_id"]
        for e in entries
        if e.get("case_id") == case_id and e.get("event") == "comparison_started"
    }
    return [
        e
        for e in entries
        if e.get("case_id") == case_id
        or (e.get("event") in _JOB_EVENTS and e.get("job_id") in jobs)
    ]


def _open_batches(runner: Any, case_id: str) -> int:
    return len([b for b in runner.batches(case_id) if b["state"] in _OPEN_BATCH])


def _scope(store: CaseStore, runner: Any, case: dict[str, Any]) -> BackupScopeOut:
    d = store._case_dir(case["case_id"])
    by: dict[str, list[int]] = {a: [0, 0] for a in _AREAS}
    prev = [0, 0]
    excl: dict[str, list[int]] = {}
    for rel, _, size in _files(d):
        rule = _rule(rel)
        if rule is not None:
            acc = excl.setdefault(rule, [0, 0])
        elif _is_preview(rel):
            acc = prev
            by[area(rel)][0] += 1
            by[area(rel)][1] += size
        else:
            acc = by[area(rel)]
        acc[0] += 1
        acc[1] += size
    n = sum(v[0] for v in by.values())
    return BackupScopeOut(
        n_files=n,
        n_bytes=sum(v[1] for v in by.values()),
        areas=[PurgeArea(area=a, n_files=v[0], n_bytes=v[1]) for a, v in by.items()],
        optional=[
            BackupOptional(
                item="previews",
                included=True,
                n_files=prev[0],
                n_bytes=prev[1],
                effect="Gallery previews are remade from the originals when next opened.",
            )
        ],
        excluded=[
            BackupExcluded(rule=r, n_files=v[0], n_bytes=v[1])
            for r, v in sorted(excl.items())
        ],
        n_open_intake=_open_batches(runner, case["case_id"]),
        contains_message_text=bool(case.get("files")),
    )


# -- kept backups -------------------------------------------------------------------------------


def _backups_dir(store: CaseStore, case_id: str) -> Path:
    return store._case_dir(case_id) / BACKUPS_DIR


def _records(store: CaseStore, case_id: str) -> list[BackupRecordOut]:
    d = _backups_dir(store, case_id)
    found: list[tuple[BackupRecordOut, int]] = []
    if d.is_dir():
        for p in sorted(d.glob("*.json")):
            with contextlib.suppress(OSError, ValueError):
                rec = BackupRecordOut.model_validate_json(p.read_bytes())
                if (d / f"{rec.backup_id}.zip").exists():
                    found.append((rec, p.stat().st_mtime_ns))
    # Newest first; two backups made in the same instant keep the order they were written in.
    found.sort(key=lambda x: (x[0].created_at, x[1]), reverse=True)
    out = [r for r, _ in found]
    return out


def _prior_trails(case_dir: Path, case_id: str) -> list[PriorTrailOut]:
    d = case_dir / PRIOR_TRAILS
    out: list[PriorTrailOut] = []
    if not d.is_dir():
        return out
    for p in sorted(d.glob("*.jsonl")):
        try:
            entries = backup_verify.trail_entries(p.read_bytes())
        except OSError:
            entries = None
        problems = (
            ["the kept trail is not readable"]
            if entries is None
            else backup_verify.check_trail_entries(entries, case_id)
        )
        rows = entries or []
        out.append(
            PriorTrailOut(
                manifest_sha256=p.stem,
                n_entries=len(rows),
                first_seq=rows[0].get("seq") if rows else None,
                last_seq=rows[-1].get("seq") if rows else None,
                head_sha256=rows[-1].get("entry_sha256") if rows else None,
                intact=not problems,
                problems=problems[:12],
            )
        )
    return out


@cases_router.get(
    "/{case_id}/backups",
    response_model=CaseBackupsOut,
    responses=error_responses(400, 404, 500),
    summary="What a backup of the case would carry, its kept backups and prior trails",
)
def get_backups(
    case_id: CaseIdPath, response: Response, store: Store, runner: Runner
) -> CaseBackupsOut:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    with store._lock:
        case = store._fresh(case)
        raw = store.raw(case_id) or case
        return CaseBackupsOut(
            case_id=case_id,
            case_name=raw["name"],
            scope=_scope(store, runner, case),
            backups=_records(store, case_id),
            prior_trails=_prior_trails(store._case_dir(case_id), case_id),
        )


def _checks(result: dict[str, Any]) -> list[BackupCheck]:
    return [BackupCheck.model_validate(c) for c in result["checks"]]


@cases_router.post(
    "/{case_id}/backups",
    status_code=201,
    response_model=CaseBackupCreated,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Make a verified portable backup of the whole case",
)
def create_backup(
    case_id: CaseIdPath, body: CaseBackupRequest, store: Store, runner: Runner
) -> CaseBackupCreated:
    case = _get(store, case_id)
    with store._lock:
        case = store._fresh(case)
        raw = store.raw(case_id) or case
        if body.confirm_name != raw["name"]:
            raise ApiError(
                422, "confirmation_mismatch", "Type the case name exactly to confirm the backup."
            )
        n_open = _open_batches(runner, case_id)
        if n_open:
            raise ApiError(
                409, "intake_open", "Finish or cancel the case's open intake batches first."
            )
        d = store._case_dir(case_id)
        _checkpoint(d)
        backup_id = secrets.token_hex(8)
        out_dir = _backups_dir(store, case_id)
        out_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = out_dir / f"{backup_id}.zip.tmp"
        try:
            manifest = _write_zip(store, case, d, tmp, body, backup_id, n_open)
            result = backup_verify.verify(tmp)
            if not result["ok"]:  # pragma: no cover - a fresh backup always verifies
                raise ApiError(500, "internal_error", "The backup failed its own verification.")
            package_sha = _file_sha(tmp)
            size = tmp.stat().st_size
            manifest_sha: str = result["manifest_sha256"]
            try:
                store.record(
                    case_id,
                    "case_backup_created",
                    backup_id=backup_id,
                    export_sha256=manifest_sha,
                    package_sha256=package_sha,
                    file_bytes=size,
                    n_items=len(manifest.files),
                    n_trail_entries=manifest.trail.n_entries,
                    backup_reason=body.reason,
                    actor_role=body.actor_role,
                    package_includes=["previews"] if body.include_previews else [],
                    contains_message_text=manifest.protection.contains_message_text,
                )
            except OSError:
                raise _audit_failed() from None
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        os.replace(tmp, out_dir / f"{backup_id}.zip")
        rec = BackupRecordOut(
            backup_id=backup_id,
            case_id=case_id,
            file_name=f"ryuzaki-case-{case_id[:8]}-backup-{backup_id[:8]}.zip",
            created_at=manifest.created_at,
            actor_role=body.actor_role,
            reason=body.reason,
            manifest_sha256=manifest_sha,
            package_sha256=package_sha,
            package_bytes=size,
            n_files=len(manifest.files),
            n_bytes=sum(f.size for f in manifest.files),
            n_trail_entries=manifest.trail.n_entries,
            previews_included=body.include_previews,
        )
        (out_dir / f"{backup_id}.json").write_text(rec.model_dump_json(), encoding="utf-8")
        log.info("case backup created case=%s backup=%s", SafeStr(case_id), SafeStr(backup_id))
        return CaseBackupCreated(**rec.model_dump(), checks=_checks(result))


def _file_sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while c := f.read(1 << 20):
            h.update(c)
    return h.hexdigest()


_ZIP_TIME = (1980, 1, 1, 0, 0, 0)


def _put(zf: zipfile.ZipFile, name: str, data: bytes) -> None:
    info = zipfile.ZipInfo(name, date_time=_ZIP_TIME)
    info.external_attr = 0o600 << 16
    zf.writestr(info, data, compress_type=zipfile.ZIP_STORED)


def _write_zip(
    store: CaseStore,
    case: dict[str, Any],
    d: Path,
    tmp: Path,
    body: CaseBackupRequest,
    backup_id: str,
    n_open: int,
) -> CaseBackupManifest:
    files: list[ManifestFile] = []
    sums: list[tuple[str, str]] = []
    excl: dict[str, list[int]] = {}
    prev = [0, 0]
    with zipfile.ZipFile(tmp, "x", allowZip64=True) as zf:
        for rel, p, _ in _files(d):
            rule = _rule(rel)
            if rule is not None:
                acc = excl.setdefault(rule, [0, 0])
                acc[0] += 1
                acc[1] += p.stat().st_size
                continue
            if _is_preview(rel):
                prev[0] += 1
                prev[1] += p.stat().st_size
                if not body.include_previews:
                    continue
            info = zipfile.ZipInfo("case/" + rel, date_time=_ZIP_TIME)
            info.external_attr = 0o600 << 16
            info.compress_type = zipfile.ZIP_STORED
            h, n = hashlib.sha256(), 0
            with p.open("rb") as src, zf.open(info, "w", force_zip64=True) as out:
                while c := src.read(1 << 20):
                    h.update(c)
                    n += len(c)
                    out.write(c)
            files.append(ManifestFile(path=rel, size=n, sha256=h.hexdigest()))
            sums.append(("case/" + rel, h.hexdigest()))
        trail = _trail(store, case["case_id"])
        trail_raw = "".join(canonical(e) + "\n" for e in trail).encode("utf-8")
        _put(zf, backup_verify.TRAIL, trail_raw)
        sums.append((backup_verify.TRAIL, sha256_hex(trail_raw)))
        summ = summary(d, case, n_open)
        manifest = CaseBackupManifest(
            backup_id=backup_id,
            case_id=case["case_id"],
            created_at=store.now(),
            actor_role=body.actor_role,
            reason=body.reason,
            scope_sha256=scope_digest(files),
            files=tuple(files),
            optional=(
                BackupOptional(
                    item="previews",
                    included=body.include_previews,
                    n_files=prev[0],
                    n_bytes=prev[1],
                    effect="Gallery previews are remade from the originals when next opened.",
                ),
            ),
            excluded=tuple(
                BackupExcluded(rule=r, n_files=v[0], n_bytes=v[1])
                for r, v in sorted(excl.items())
            ),
            prerequisites=BackupPrerequisites(
                api_version=API_VERSION,
                case_version=str(case.get("version", CASE_VERSION)),
                parser_version=PARSER_VERSION,
                search_index_revision=search_index.INDEX_REVISION,
                lifecycle_event_schema=LIFECYCLE_EVENT_SCHEMA_VERSION,
                custody_event_schema=CUSTODY_EVENT_SCHEMA_VERSION,
            ),
            protection=BackupProtection(
                contains_original_evidence=summ.n_exhibits > 0,
                contains_message_text=bool(case.get("files")),
                contains_examiner_text=bool(
                    summ.note_revision
                    or summ.n_findings
                    or summ.n_review_notes
                    or summ.n_custody_events
                    or summ.n_saved_searches
                ),
                handling=_HANDLING,
            ),
            summary=summ,
            trail=BackupTrail(
                sha256=sha256_hex(trail_raw),
                n_entries=len(trail),
                first_seq=trail[0]["seq"] if trail else None,
                last_seq=trail[-1]["seq"] if trail else None,
                head_sha256=trail[-1]["entry_sha256"] if trail else None,
                source_persistent=store._audit.persistent,
            ),
        )
        mraw = canonical(manifest.model_dump(mode="json")).encode("utf-8")
        _put(zf, backup_verify.MANIFEST, mraw)
        sums.append((backup_verify.MANIFEST, sha256_hex(mraw)))
        sums_raw = "".join(f"{h}  {n}\n" for n, h in sorted(sums)).encode("utf-8")
        _put(zf, backup_verify.SUMS, sums_raw)
    return manifest


@cases_router.get(
    "/{case_id}/backups/{backup_id}/content",
    response_class=FileResponse,
    responses={200: {"content": {"application/zip": {}}}, **error_responses(400, 404, 500)},
    summary="Download a kept backup of the case (recorded)",
)
def backup_content(case_id: CaseIdPath, backup_id: BackupIdPath, store: Store) -> FileResponse:
    _get(store, case_id)
    with store._lock:
        rec = next((r for r in _records(store, case_id) if r.backup_id == backup_id), None)
        if rec is None:
            raise not_found()
        try:
            store.record(
                case_id,
                "case_backup_downloaded",
                backup_id=backup_id,
                export_sha256=rec.manifest_sha256,
                package_sha256=rec.package_sha256,
            )
        except OSError:
            raise _audit_failed() from None
        path = _backups_dir(store, case_id) / f"{backup_id}.zip"
    return FileResponse(
        path,
        media_type="application/zip",
        filename=rec.file_name,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@lab_router.get(
    "/backups",
    response_model=BackupsQueueResponse,
    summary="Every case with its kept backups and whether it was restored from one",
)
def backups_queue(response: Response, store: Store) -> BackupsQueueResponse:
    response.headers["Cache-Control"] = "no-store"
    rows: list[BackupsQueueRow] = []
    for view in store.list():
        case_id = view["case_id"]
        raw = store.raw(case_id) or view
        with store._lock:
            recs = _records(store, case_id)
            restored = (store._case_dir(case_id) / PRIOR_TRAILS).is_dir()
        rows.append(
            BackupsQueueRow(
                case_id=case_id,
                case_name=view["name"],
                blinded=active_session(raw) is not None,
                n_exhibits=len(exhibit_ids(raw)),
                n_backups=len(recs),
                last_backup_at=recs[0].created_at if recs else None,
                restored_from_backup=restored,
            )
        )
    rows.sort(key=lambda r: r.case_name.casefold())
    return BackupsQueueResponse(rows=rows, n_backups=sum(r.n_backups for r in rows))


# -- restore ------------------------------------------------------------------------------------


def _restoring(store: CaseStore) -> Path:
    d = store._root / RESTORING_DIR
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    return d


def _upload_path(store: CaseStore, upload_id: str) -> Path:
    if not (len(upload_id) == 16 and all(c in "0123456789abcdef" for c in upload_id)):
        raise not_found()
    p = _restoring(store) / f"{upload_id}.zip"
    if not p.exists():
        raise not_found()
    return p


def _manifest(path: Path) -> dict[str, Any] | None:
    try:
        with zipfile.ZipFile(path) as zf:
            m = json.loads(zf.read(backup_verify.MANIFEST))
            return m if isinstance(m, dict) else None
    except (zipfile.BadZipFile, KeyError, OSError, ValueError):
        return None


def _case_name(path: Path) -> str | None:
    try:
        with zipfile.ZipFile(path) as zf:
            name = json.loads(zf.read("case/case.json")).get("name")
            return name if isinstance(name, str) else None
    except (zipfile.BadZipFile, KeyError, OSError, ValueError, AttributeError):
        return None


def _target_checks(
    store: CaseStore, settings: Settings, m: dict[str, Any] | None, size: int
) -> tuple[list[BackupCheck], list[str]]:
    """This store's policy and ids, beside the offline checks."""
    checks: list[BackupCheck] = []
    notes: list[str] = []
    if m is None:
        return checks, notes
    problems: list[str] = []
    s: dict[str, Any] = m["summary"] if isinstance(m.get("summary"), dict) else {}
    pre: dict[str, Any] = m["prerequisites"] if isinstance(m.get("prerequisites"), dict) else {}
    if size > settings.max_backup_bytes:
        problems.append("larger than this store's backup limit")
    if int(s.get("retention_days") or 0) > settings.max_case_retention_days:
        problems.append("retention longer than this store allows")
    if int(s.get("n_message_files") or 0) > settings.max_case_files:
        problems.append("more message files than this store allows in a case")
    if int(s.get("n_open_intake") or 0):
        problems.append("made while intake was open")
    if pre.get("case_version") != CASE_VERSION:
        checks.append(
            BackupCheck(
                name="prerequisites",
                ok=False,
                detail="the case format is not one this store reads",
                code="unsupported_version",
            )
        )
    else:
        checks.append(
            BackupCheck(name="prerequisites", ok=True, detail=f"case format {CASE_VERSION}")
        )
        if pre.get("search_index_revision") != search_index.INDEX_REVISION:
            notes.append("The search index is rebuilt on first use (a different revision).")
        if pre.get("parser_version") != PARSER_VERSION:
            notes.append("Message files are read with this store's parser revision.")
    checks.append(
        BackupCheck(
            name="policy",
            ok=not problems,
            detail="; ".join(problems) or "within this store's limits",
            code="out_of_policy" if problems else None,
        )
    )
    case_id = m.get("case_id")
    taken = False
    if isinstance(case_id, str) and backup_verify._CASE_ID.fullmatch(case_id):
        taken = store._case_dir(case_id).exists() or (store._root / PURGED_DIR / case_id).exists()
    checks.append(
        BackupCheck(
            name="case_id",
            ok=not taken,
            detail="this case id is already in this store (live or purged)"
            if taken
            else "the case id is free in this store",
            code="duplicate_id" if taken else None,
        )
    )
    opt: list[Any] = m["optional"] if isinstance(m.get("optional"), list) else []
    for o in opt:
        if isinstance(o, dict) and o.get("included") is False:
            notes.append(f"Left out: {o.get('item')}. {o.get('effect')}")
    return checks, notes


def _codes(checks: list[BackupCheck]) -> list[RefusalCode]:
    out: list[RefusalCode] = []
    for c in checks:
        if not c.ok and c.code is not None and c.code not in out:
            out.append(c.code)
    return out


def _upload_out(
    store: CaseStore, settings: Settings, upload_id: str, path: Path, expect: str | None = None
) -> BackupUploadOut:
    size = path.stat().st_size
    result = backup_verify.verify(path, expect)
    checks = _checks(result)
    m = _manifest(path) if result["checks"][2]["ok"] else None
    target, notes = _target_checks(store, settings, m, size)
    checks += target
    out = BackupUploadOut(
        upload_id=upload_id,
        package_sha256=_file_sha(path),
        package_bytes=size,
        ok=all(c.ok for c in checks),
        refusal_codes=_codes(checks),
        checks=checks,
        manifest_sha256=result["manifest_sha256"],
        case_id=result["case_id"],
        notes=notes,
    )
    if m is not None:
        with contextlib.suppress(ValueError):
            man = CaseBackupManifest.model_validate(m)
            out = out.model_copy(
                update={
                    "case_name": _case_name(path),
                    "backup_created_at": man.created_at,
                    "reason": man.reason,
                    "n_files": len(man.files),
                    "n_bytes": sum(f.size for f in man.files),
                    "n_trail_entries": man.trail.n_entries,
                    "summary": man.summary,
                    "optional": list(man.optional),
                    "excluded": list(man.excluded),
                    "prerequisites": man.prerequisites,
                    "protection": man.protection,
                }
            )
    return out


@lab_router.post(
    "/backups/uploads",
    status_code=201,
    response_model=BackupUploadOut,
    responses=error_responses(400, 413, 500),
    summary="Receive a case backup and check it before any restore (nothing is restored)",
)
async def upload_backup(
    file: Annotated[UploadFile, File()], store: Store, svc: Svc
) -> BackupUploadOut:
    settings = svc.settings
    upload_id = secrets.token_hex(8)
    root = _restoring(store)
    path = root / f"{upload_id}.zip"
    n = 0
    try:
        with path.open("xb") as out:
            while c := await file.read(1 << 20):
                n += len(c)
                if n > settings.max_backup_bytes:
                    raise ApiError(413, "payload_too_large", "The backup is larger than allowed.")
                out.write(c)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    with store._lock:
        kept = sorted(root.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in kept[UPLOADS_KEPT:]:
            old.unlink(missing_ok=True)
        log.info("backup received upload=%s", SafeStr(upload_id))
        return _upload_out(store, settings, upload_id, path)


@lab_router.delete(
    "/backups/uploads/{upload_id}",
    status_code=204,
    responses=error_responses(404),
    summary="Discard a received backup",
)
def discard_upload(upload_id: str, store: Store) -> None:
    with store._lock:
        _upload_path(store, upload_id).unlink(missing_ok=True)


def _verify_restored(
    store: CaseStore, case_id: str, man: CaseBackupManifest, staged_parity: tuple[int, int, int]
) -> list[BackupCheck]:
    d = store._case_dir(case_id)
    out: list[BackupCheck] = []
    missing, changed, unexpected = staged_parity
    out.append(
        BackupCheck(
            name="files",
            ok=not (missing or changed or unexpected),
            detail=f"{len(man.files)} files written and matched to the manifest "
            f"({missing} missing, {changed} changed, {unexpected} unexpected)",
        )
    )
    case = store.raw(case_id) or {}
    bad: list[str] = []
    ids = exhibit_ids(case)
    for row in [*case.get("files", []), *case.get("artifacts", []), *case.get("device_logs", [])]:
        fid = str(row.get("file_id"))
        want = row.get("sha256") or (row.get("preview") or {}).get("sha256")
        try:
            got = _file_sha(store._file_path(case_id, fid))
        except (OSError, ValueError):
            got = None
        if got != want:
            bad.append(fid)
    out.append(
        BackupCheck(
            name="evidence_refs",
            ok=not bad,
            detail=f"{len(ids)} exhibits under the same case id and labels, each original "
            "matching its recorded SHA-256"
            if not bad
            else "originals that do not match their recorded SHA-256: " + ", ".join(bad[:12]),
        )
    )
    now = summary(d, case, 0)
    want = man.summary.model_copy(update={"n_open_intake": 0})
    diff = [
        k
        for k, v in want.model_dump().items()
        if k != "n_lifecycle_events" and now.model_dump()[k] != v
    ]
    out.append(
        BackupCheck(
            name="records",
            ok=not diff,
            detail=(
                f"{now.n_findings} findings, {now.n_review_items} review records, "
                f"{now.n_review_notes} anchored notes, {now.n_saved_searches} saved searches, "
                f"{now.n_custody_events} custody events, case notes revision {now.note_revision}"
            )
            if not diff
            else "counts differ: " + ", ".join(diff),
        )
    )
    try:
        life_ok = not verify_chain(read_lifecycle(d))
    except LifecycleUnreadable:
        life_ok = False
    try:
        rows = json.loads((d / "lab" / "custody.json").read_bytes())["events"]
        custody_ok = not verify_chain([CustodyEvent.model_validate(r) for r in rows])
    except FileNotFoundError:
        custody_ok = True
    except (OSError, ValueError, KeyError, TypeError):
        custody_ok = False
    out.append(
        BackupCheck(
            name="chains",
            ok=life_ok and custody_ok,
            detail="custody and lifecycle logs: hash chains intact"
            if life_ok and custody_ok
            else "a custody or lifecycle hash chain is broken",
        )
    )
    prior = next(
        (p for p in _prior_trails(d, case_id) if p.manifest_sha256 == _sha_of_manifest(man)),
        None,
    )
    out.append(
        BackupCheck(
            name="audit_continuity",
            ok=prior is not None and prior.intact,
            detail=(
                f"{prior.n_entries} prior audit entries kept with the case and checked; this "
                "store's trail records the restore with their head hash"
            )
            if prior is not None and prior.intact
            else "the prior audit entries are missing or do not check out",
        )
    )
    return out


def _sha_of_manifest(man: CaseBackupManifest) -> str:
    return sha256_hex(canonical(man.model_dump(mode="json")))


def _refused(store: CaseStore, upload_id: str, out: BackupUploadOut, role: str) -> BackupRestoreOut:
    fields: dict[str, Any] = {
        "actor_role": role,
        "refusal_codes": out.refusal_codes or ["altered"],
        "package_sha256": out.package_sha256,
    }
    if out.manifest_sha256:
        fields["export_sha256"] = out.manifest_sha256
    if out.case_id:
        fields["case_id"] = out.case_id
    store._audit_safe("case_backup_restore_refused", **fields)
    log.info("backup restore refused upload=%s", SafeStr(upload_id))
    return BackupRestoreOut(
        restored=False,
        upload_id=upload_id,
        case_id=out.case_id,
        manifest_sha256=out.manifest_sha256,
        refusal_codes=out.refusal_codes,
        checks=out.checks,
        verified=[],
    )


@lab_router.post(
    "/backups/uploads/{upload_id}/restore",
    response_model=BackupRestoreOut,
    responses=error_responses(400, 404, 422, 500),
    summary="Restore a received backup into this store, all or nothing",
)
def restore_backup(
    upload_id: str, body: BackupRestoreRequest, store: Store, svc: Svc
) -> BackupRestoreOut:
    settings = svc.settings
    with store._lock:
        path = _upload_path(store, upload_id)
        out = _upload_out(store, settings, upload_id, path, body.expect_manifest_sha256)
        name = out.case_name
        if out.ok and (name is None or body.confirm_name != name):
            raise ApiError(
                422, "confirmation_mismatch", "Type the case name exactly to confirm the restore."
            )
        if not out.ok or out.case_id is None:
            return _refused(store, upload_id, out, body.actor_role)
        case_id = out.case_id
        man = CaseBackupManifest.model_validate(_manifest(path))
        stage = _restoring(store) / f"{upload_id}.d"
        shutil.rmtree(stage, ignore_errors=True)
        try:
            backup_verify.extract_case(path, stage)
            staged = parity(man.files, inventory(stage))
            if any(staged):
                out = out.model_copy(
                    update={
                        "ok": False,
                        "refusal_codes": ["altered"],
                        "checks": [
                            *out.checks,
                            BackupCheck(
                                name="staged",
                                ok=False,
                                detail="the written files do not match the manifest "
                                f"({staged[0]} missing, {staged[1]} changed, "
                                f"{staged[2]} unexpected)",
                                code="altered",
                            ),
                        ],
                    }
                )
                shutil.rmtree(stage, ignore_errors=True)
                return _refused(store, upload_id, out, body.actor_role)
            with zipfile.ZipFile(path) as zf:
                trail_raw = zf.read(backup_verify.TRAIL)
            manifest_sha = str(out.manifest_sha256)
            pt = stage / PRIOR_TRAILS
            pt.mkdir(mode=0o700, parents=True, exist_ok=True)
            (pt / f"{manifest_sha}.jsonl").write_bytes(trail_raw)
            if store._case_dir(case_id).exists():  # pragma: no cover - checked above, locked
                raise ApiError(409, "case_exists", "A case with this id is already in the store.")
            try:
                store.record(
                    case_id,
                    "case_backup_restored",
                    actor_role=body.actor_role,
                    export_sha256=manifest_sha,
                    package_sha256=out.package_sha256,
                    n_items=len(man.files),
                    n_trail_entries=man.trail.n_entries,
                    prior_head_sha256=man.trail.head_sha256,
                    backup_id=man.backup_id,
                )
            except OSError:
                raise _audit_failed() from None
            os.replace(stage, store._case_dir(case_id))
        except BaseException:
            shutil.rmtree(stage, ignore_errors=True)
            raise
        append_lifecycle(
            store._case_dir(case_id),
            {
                "case_id": case_id,
                "kind": "restored",
                "at": store.now(),
                "actor_role": body.actor_role,
            },
        )
        path.unlink(missing_ok=True)
        log.info("case restored from backup case=%s", SafeStr(case_id))
        return BackupRestoreOut(
            restored=True,
            upload_id=upload_id,
            case_id=case_id,
            manifest_sha256=manifest_sha,
            refusal_codes=[],
            checks=out.checks,
            verified=_verify_restored(store, case_id, man, staged),
        )
