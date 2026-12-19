"""Device-log exhibits (BT01, experimental): read-only ingestion and their records.

- `POST /v1/cases/{case_id}/device-logs`: add a device-log CSV with the examiner's
  declaration (which columns hold the native time, record id and label; how the time is
  written and quantized). The bytes are kept unchanged; only counts come back.
- `GET /v1/cases/{case_id}/device-records`: the records of the case's device logs as
  metadata pages, each with its locator (`DeviceRecordRef`: exhibit, revision, source row,
  native id, native time as written).

Device logs share the case's exhibit labels with message exhibits but are read only here and
by the clock routes, never by message features. Their results pin the one case snapshot
(`case_snapshot`, RP01: every exhibit, message or not), and a device log's revision is the
`device_log_csv` artifact reader's, so a `DeviceRecordRef` maps losslessly to an `ArtifactRef`
with a `RecordLocator` and resolves through the manifest's resolve function. Records are rebuilt
from
the kept bytes on each request and checked against the recorded hash; nothing derived is
stored. Errors use the repository envelope; no cell value or column name is echoed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import File, Form, Query, Response, UploadFile
from pydantic import ValidationError
from textstyle_core.ingest import artifact_readers
from textstyle_core.ingest.device_records import DeviceLogError, read_device_log
from textstyle_core.schemas import CaseSnapshot, SnapshotSource
from textstyle_core.schemas.clocks import DeviceLogDeclaration, DeviceRecord
from textstyle_core.schemas.evidence import DIGEST_ID_PATTERN, exhibit_number

from .audit import canonical, sha256_hex
from .cases import (
    CaseIdPath,
    CaseStore,
    Store,
    _audit_failed,
    _get,
    artifact_entries,
    cases_router,
    exhibit_ids,
)
from .errors import ApiError, error_responses
from .evidence_events import _snapshot_changed, artifact_source, case_snapshot
from .routes import Svc
from .transport import (
    CASE_FILE_ID_PATTERN,
    DEVICE_RECORDS_PAGE_MAX,
    DeviceLogOut,
    DeviceLogSourceStatus,
    DeviceRecordsPage,
    EvidenceSourceProblem,
)


def device_log_revision(declaration_sha256: str) -> str:
    """The `device_log_csv` reader's revision for a declaration (RP01 recipe)."""
    return artifact_readers.parse_revision(
        artifact_readers.READERS["device_log_csv"], declaration_sha256
    )


def device_source(f: dict[str, Any]) -> SnapshotSource:
    """The device log's entry in the case snapshot (read as a `device_log_csv` exhibit)."""
    return artifact_source(artifact_entries({"device_logs": [f]})[0])


def check_pin(case: dict[str, Any], snapshot_id: str | None) -> CaseSnapshot:
    snapshot = case_snapshot(case)
    if snapshot_id is not None and snapshot_id != snapshot.snapshot_id:
        raise _snapshot_changed()
    return snapshot


@dataclass(frozen=True)
class LoadedLog:
    entry: dict[str, Any]
    source: SnapshotSource
    declaration: DeviceLogDeclaration
    problem: EvidenceSourceProblem | None = None
    records: tuple[DeviceRecord, ...] = ()


def load_log(store: CaseStore, case_id: str, f: dict[str, Any]) -> LoadedLog:
    """One device log's records from its kept bytes, or why they can't be read."""
    src = device_source(f)
    decl = DeviceLogDeclaration.model_validate(f["declaration"])
    try:
        data = store.file_bytes(case_id, src.file_id)
    except OSError:
        return LoadedLog(f, src, decl, "source_inaccessible")
    if data is None:
        return LoadedLog(f, src, decl, "source_missing")
    if sha256_hex(data) != src.file_sha256:
        return LoadedLog(f, src, decl, "source_changed")
    try:
        log = read_device_log(
            data,
            decl,
            case_id=case_id,
            file_id=src.file_id,
            file_sha256=src.file_sha256,
            parse_revision=src.parse_revision,
        )
    except (DeviceLogError, ValidationError):
        return LoadedLog(f, src, decl, "source_unreadable")
    return LoadedLog(f, src, decl, None, log.records)


def status_of(x: LoadedLog) -> DeviceLogSourceStatus:
    if x.problem is not None:
        return DeviceLogSourceStatus(
            file_id=x.source.file_id, status="unavailable", reason=x.problem
        )
    return DeviceLogSourceStatus(
        file_id=x.source.file_id, status="available", n_records=len(x.records)
    )


def log_out(f: dict[str, Any]) -> DeviceLogOut:
    return DeviceLogOut(
        file_id=f["file_id"],
        filename=f["filename"],
        added_at=f["added_at"],
        sha256=f["sha256"],
        n_bytes=f["n_bytes"],
        declaration=DeviceLogDeclaration.model_validate(f["declaration"]),
        n_records=f["n_records"],
        n_time_unreadable=f["n_time_unreadable"],
        n_time_absent=f["n_time_absent"],
    )


def _sorted_logs(case: dict[str, Any]) -> list[dict[str, Any]]:
    return sorted(case.get("device_logs", []), key=lambda f: exhibit_number(f["file_id"]))


@cases_router.post(
    "/{case_id}/device-logs",
    status_code=201,
    response_model=DeviceLogOut,
    responses=error_responses(400, 404, 409, 413, 415, 422, 500),
    summary="Add a device-log CSV with its declared reading (experimental; bytes kept unchanged)",
)
async def add_device_log(
    case_id: CaseIdPath,
    svc: Svc,
    store: Store,
    file: Annotated[UploadFile, File()],
    declaration: Annotated[
        str,
        Form(
            max_length=2000,
            description="JSON DeviceLogDeclaration: the time column, optional record id and "
            "label columns, the time format, resolution and rounding.",
        ),
    ],
    file_id: Annotated[
        str | None,
        Form(pattern=CASE_FILE_ID_PATTERN, description="Exhibit label; omitted = next free."),
    ] = None,
) -> DeviceLogOut:
    try:
        decl = DeviceLogDeclaration.model_validate_json(declaration)
    except ValidationError:
        raise ApiError(
            400, "invalid_declaration", "declaration: expected a DeviceLogDeclaration object."
        ) from None
    name = (file.filename or "")[-255:]
    media = (file.content_type or "").split(";")[0].strip().lower()
    if not name.lower().endswith(".csv") or media not in (
        "text/csv",
        "text/plain",
        "application/octet-stream",
        "application/vnd.ms-excel",
    ):
        raise ApiError(415, "unsupported_media_type", "file: a device log is a .csv file.")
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
    limit = svc.settings.max_file_bytes
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise ApiError(413, "payload_too_large", f"file exceeds {limit} bytes.")
    sha = sha256_hex(data)
    decl_json = decl.model_dump(mode="json")
    try:
        log = read_device_log(
            data,
            decl,
            case_id=case_id,
            file_id=file_id,
            file_sha256=sha,
            parse_revision=device_log_revision(sha256_hex(canonical(decl_json))),
        )
    except DeviceLogError as e:
        raise ApiError(422, e.code, f"file: {e.message}") from None
    except ValidationError:
        raise ApiError(422, "unusable_content", "file: a record could not be read.") from None
    meta = {
        "sha256": sha,
        "n_bytes": len(data),
        "declaration": decl_json,
        "n_records": len(log.records),
        "n_time_unreadable": log.n_time_unreadable,
        "n_time_absent": log.n_time_absent,
    }
    try:
        entry = store.add_device_log(case, file_id, name, data, meta)
    except FileExistsError:
        raise ApiError(
            409, "conflict", "That exhibit label is already used in this case."
        ) from None
    except OSError:
        raise _audit_failed() from None
    return log_out(entry)


@cases_router.get(
    "/{case_id}/device-records",
    response_model=DeviceRecordsPage,
    responses=error_responses(400, 404, 409, 422),
    summary="Device records with their source locators (experimental; metadata only)",
)
def device_records(
    case_id: CaseIdPath,
    response: Response,
    store: Store,
    file_id: Annotated[
        list[str] | None, Query(description="Device logs to include (repeat); omit for all.")
    ] = None,
    snapshot_id: Annotated[str | None, Query(pattern=DIGEST_ID_PATTERN)] = None,
    offset: Annotated[int, Query(ge=0, le=10_000_000)] = 0,
    limit: Annotated[int, Query(ge=1, le=DEVICE_RECORDS_PAGE_MAX)] = 200,
) -> DeviceRecordsPage:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot = check_pin(case, snapshot_id)
    logs = _sorted_logs(case)
    known = {f["file_id"] for f in logs}
    if any(f not in known for f in file_id or []):
        raise ApiError(422, "unknown_file", "A selected device log is not in this case.")
    chosen = [f for f in logs if not file_id or f["file_id"] in file_id]
    loaded = [load_log(store, case_id, f) for f in chosen]
    rows = [r for x in loaded for r in x.records]
    page = rows[offset : offset + limit]
    end = offset + len(page)
    return DeviceRecordsPage(
        snapshot=snapshot,
        logs=[log_out(f) for f in logs],
        sources=[status_of(x) for x in loaded],
        records=page,
        n_records=len(rows),
        offset=offset,
        next_offset=end if end < len(rows) else None,
    )
