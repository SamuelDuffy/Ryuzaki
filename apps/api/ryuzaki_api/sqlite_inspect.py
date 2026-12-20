"""Read-only SQLite inspection of one exhibit (lane LOWLEVEL, experimental).

- `POST /v1/cases/{case_id}/exhibits/{file_id}/sqlite-inspect` parses one kept exhibit whose
  bytes start with the SQLite magic (and, when named, a second exhibit as its write-ahead log)
  with the versioned byte parser `ryuzaki_core.ingest.sqlite_pages`, and returns a
  `sqlite_inspection` AnalysisResult (`observed_fact`, payload status `experimental`) bound to
  the case snapshot: schema, pages, rows with exact offsets, WAL frames, unallocated space and
  freelist pages. Metadata only: values appear as storage classes, a length and a digest.
- `POST /v1/cases/{case_id}/exhibits/{file_id}/sqlite-page` returns one page's bytes (from the
  database or from one WAL frame) with its region map, recorded as viewed (`content_viewed`,
  kind `sqlite_page`, ids and hashes only) before it is returned.

The evidence is never opened with the SQLite library and no SQL from it is run: the bytes are
read from the case store and checked against the hash recorded when the exhibit was added (the
verified copy), then parsed. Nothing is written to the exhibit. Errors use the repository
envelope with fixed codes; nothing from the file is echoed or logged.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import Response
from pydantic import BaseModel, ConfigDict, Field
from ryuzaki_core.ingest.sqlite_pages import (
    SQLITE_PAGES_VERSION,
    Inspection,
    SqliteFormatError,
    capped,
    inspect,
    is_sqlite,
    page_regions,
    page_role,
)
from ryuzaki_core.schemas import CoverageCount, EvidenceScope
from ryuzaki_core.schemas.sqlite_inspect import (
    SQLITE_INSPECT_FEATURE,
    CaseSqliteInspectResponse,
    SqliteInspectPayload,
    SqliteInspectResult,
    SqlitePageView,
    WalInfo,
)

from .audit import canonical, sha256_hex
from .cases import (
    CaseIdPath,
    CaseStore,
    FileIdPath,
    Store,
    _audit_failed,
    _get,
    artifact_entries,
    cases_router,
)
from .errors import ApiError, error_responses
from .evidence_events import _snapshot_changed, case_snapshot

_FILE_ID = r"^E[1-9][0-9]{0,5}$"
_SNAPSHOT = r"^[0-9a-f]{32}$"


class SqliteInspectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snapshot_id: Annotated[str | None, Field(pattern=_SNAPSHOT)] = None
    wal_file_id: Annotated[str | None, Field(pattern=_FILE_ID)] = None
    """The exhibit the examiner names as this database's write-ahead log (never inferred)."""


class SqlitePageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snapshot_id: Annotated[str | None, Field(pattern=_SNAPSHOT)] = None
    wal_file_id: Annotated[str | None, Field(pattern=_FILE_ID)] = None
    source: Literal["db", "wal"]
    page: Annotated[int | None, Field(ge=1, le=2**32)] = None
    """source db: the page number."""
    frame: Annotated[int | None, Field(ge=1, le=2**32)] = None
    """source wal: the frame number."""


def _unavailable() -> ApiError:
    return ApiError(409, "source_unavailable", "The exhibit can't be read as it was added.")


def _kept(store: CaseStore, case: dict[str, Any], file_id: str) -> tuple[dict[str, Any], bytes]:
    """The exhibit's entry and its bytes, verified against the hash kept when it was added."""
    entry = next((e for e in artifact_entries(case) if e["file_id"] == file_id), None)
    if entry is None:
        raise ApiError(404, "exhibit_not_found", "This case has no such non-message exhibit.")
    try:
        data = store.file_bytes(case["case_id"], file_id)
    except OSError:
        data = None
    if data is None or sha256_hex(data) != entry["sha256"]:
        raise _unavailable()
    return entry, data


def _load(
    store: CaseStore, case_id: str, file_id: str, snapshot_id: str | None, wal_file_id: str | None
) -> tuple[Any, bytes, tuple[str, bytes] | None, Inspection]:
    case = _get(store, case_id)
    snapshot = case_snapshot(case)
    if snapshot_id is not None and snapshot_id != snapshot.snapshot_id:
        raise _snapshot_changed()
    _, db = _kept(store, case, file_id)
    if not is_sqlite(db):
        raise ApiError(422, "not_sqlite", "The exhibit is not a SQLite database.")
    wal: tuple[str, bytes] | None = None
    if wal_file_id is not None:
        if wal_file_id == file_id:
            raise ApiError(422, "wal_is_database", "Name another exhibit as the WAL.")
        _, wal_data = _kept(store, case, wal_file_id)
        wal = (wal_file_id, wal_data)
    try:
        insp = inspect(db, wal[1] if wal else None)
    except SqliteFormatError as e:
        raise ApiError(422, e.code, e.message) from None
    return snapshot, db, wal, insp


@cases_router.post(
    "/{case_id}/exhibits/{file_id}/sqlite-inspect",
    response_model=CaseSqliteInspectResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Inspect one SQLite database exhibit and its WAL from the bytes (experimental)",
)
def sqlite_inspect(
    case_id: CaseIdPath,
    file_id: FileIdPath,
    body: SqliteInspectRequest,
    response: Response,
    store: Store,
) -> CaseSqliteInspectResponse:
    response.headers["Cache-Control"] = "no-store"
    snapshot, db, wal, insp = _load(store, case_id, file_id, body.snapshot_id, body.wal_file_id)
    pages, pages_cut = capped(insp.pages)
    rows, rows_cut = capped(insp.rows)
    free, free_cut = capped(insp.free)
    freelist, freelist_cut = capped(insp.freelist)
    wal_info = None
    if wal is not None and insp.wal is not None:
        frames, frames_cut = capped(insp.frames)
        wal_info = WalInfo(
            file_id=wal[0],
            file_sha256=sha256_hex(wal[1]),
            n_bytes=len(wal[1]),
            usable=insp.wal.usable,
            unusable_reason=insp.wal.reason,
            header=insp.wal.header,
            n_frames=len(insp.frames),
            frames_truncated=frames_cut,
            frames=frames,
        )
    payload = SqliteInspectPayload(
        parser_version=SQLITE_PAGES_VERSION,
        file_sha256=sha256_hex(db),
        n_bytes=len(db),
        header=insp.header,
        wal=wal_info,
        tables=tuple(insp.tables[:2000]),
        n_pages=len(insp.pages),
        pages_truncated=pages_cut,
        pages=pages,
        n_rows=len(insp.rows),
        rows_truncated=rows_cut,
        rows=rows,
        n_free_space=len(insp.free),
        free_space_truncated=free_cut,
        free_space=free,
        n_freelist=len(insp.freelist),
        freelist_truncated=freelist_cut,
        freelist=freelist,
        unreadable_pages=tuple(insp.unreadable[:2000]),
    )
    reasons: list[str] = []
    if insp.unreadable:
        reasons.append("pages_unreadable")
    if not insp.freelist_ok:
        reasons.append("freelist_damaged")
    if wal_info is not None and not wal_info.usable:
        reasons.append("wal_unusable")
    if any((pages_cut, rows_cut, free_cut, freelist_cut)) or (
        wal_info and wal_info.frames_truncated
    ):
        reasons.append("list_truncated")
    status = "partial" if reasons else "ready"
    file_ids = (file_id, wal[0]) if wal else (file_id,)
    scope = EvidenceScope(case_id=case_id, snapshot_id=snapshot.snapshot_id, file_ids=file_ids)
    result = SqliteInspectResult.seal(
        feature=SQLITE_INSPECT_FEATURE,
        feature_revision=SQLITE_PAGES_VERSION,
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        config_sha256=sha256_hex(
            canonical(
                {
                    "feature": SQLITE_INSPECT_FEATURE,
                    "parser_version": SQLITE_PAGES_VERSION,
                    "wal_file_id": wal[0] if wal else None,
                }
            )
        ),
        status=status,
        reasons=tuple(reasons),
        observation_class="observed_fact",
        coverage=(
            CoverageCount(name="pages", count=len(insp.pages), unit="pages"),
            CoverageCount(
                name="rows_listed",
                count=len(rows),
                unit="rows",
                denominator=len(insp.rows),
                denominator_name="rows_found",
            ),
        ),
        payload=payload,
    )
    return CaseSqliteInspectResponse(snapshot=snapshot, result=result)


@cases_router.post(
    "/{case_id}/exhibits/{file_id}/sqlite-page",
    response_model=SqlitePageView,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="One SQLite page's bytes with its region map (recorded as viewed first)",
)
def sqlite_page(
    case_id: CaseIdPath,
    file_id: FileIdPath,
    body: SqlitePageRequest,
    response: Response,
    store: Store,
) -> SqlitePageView:
    response.headers["Cache-Control"] = "no-store"
    _, db, wal, insp = _load(store, case_id, file_id, body.snapshot_id, body.wal_file_id)
    ps = insp.header.page_size
    usable = ps - insp.header.reserved_bytes
    if body.source == "db":
        if body.page is None or body.frame is not None:
            raise ApiError(422, "page_required", "Name a page number for the database.")
        if body.page > insp.header.page_count_file:
            raise ApiError(404, "page_not_found", "The database has no such page.")
        pgno, frame = body.page, None
        offset = (pgno - 1) * ps
        buf, viewed_id, viewed = db[offset : offset + ps], file_id, db
    else:
        if wal is None or insp.wal is None or not insp.wal.usable:
            raise ApiError(422, "wal_required", "Name a readable WAL exhibit.")
        if body.frame is None or body.page is not None:
            raise ApiError(422, "frame_required", "Name a frame number for the WAL.")
        f = next((x for x in insp.wal.frames if x.n == body.frame), None)
        if f is None:
            raise ApiError(404, "frame_not_found", "The WAL has no such frame.")
        pgno, frame, offset = f.page, f.n, f.page_offset
        buf, viewed_id, viewed = insp.wal.page(f), wal[0], wal[1]
    if pgno < 1:
        raise ApiError(404, "page_not_found", "The frame names no page.")
    role = page_role(insp, body.source, pgno)
    regions = page_regions(buf, pgno, role, usable)
    # Recorded before the bytes are returned: no unrecorded viewing (500 and no bytes on failure).
    try:
        store.record(
            case_id,
            "content_viewed",
            kind="sqlite_page",
            file_id=viewed_id,
            file_sha256=sha256_hex(viewed),
            parser_version=SQLITE_PAGES_VERSION,
            page=pgno,
            frame=frame,
            n_shown=1,
        )
    except OSError:
        raise _audit_failed() from None
    return SqlitePageView(
        file_id=viewed_id,
        file_sha256=sha256_hex(viewed),
        source=body.source,
        page=pgno,
        frame=frame,
        file_offset=offset,
        page_size=ps,
        role=role,
        bytes_hex=buf.hex(),
        regions=tuple(regions),
        parser_version=SQLITE_PAGES_VERSION,
    )
