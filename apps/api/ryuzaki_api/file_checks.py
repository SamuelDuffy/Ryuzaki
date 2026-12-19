"""File triage (lane file-triage): type discrepancies and known-file hash sets of a case.

- `GET    /v1/cases/{case_id}/file-checks`: every exhibit (message or not) and every attachment
  the RP06 context readers list, each with its content type by signature, its claimed types
  (filename extension; an attachment's declared media type), whether they agree, and the
  imported hash sets that hold its SHA-256 (`FileChecksResult`, observed facts).
- `GET    /v1/cases/{case_id}/hash-sets`: the imported sets (metadata only).
- `POST   /v1/cases/{case_id}/hash-sets`: import one set (CSV, `ryuzaki_core.file_checks`
  format) with its name, version and disposition (`known_good` or `flag`).
- `DELETE /v1/cases/{case_id}/hash-sets/{set_id}`: remove one.

Storage: `<case>/hash_sets.json` (0600, written atomically under the case store's lock, so it
is deleted and expired with the case). Hashes never leave this machine: nothing is looked up
or uploaded anywhere. Imports and removals are recorded (`hash_set_imported`,
`hash_set_removed`) with the set id, disposition, hash count and the CSV's SHA-256, never the
set's name or any filename. If the trail can't be written the previous file is restored (500).

`file_check_filter` is what the artifact table (GET /artifacts) and the review range use for
the `file_check` filter: the exhibits and the messages (through their linked attachments) that
have a type mismatch, a flag-set match or a known-good match.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import File, Form, Query, Response, UploadFile
from fastapi import Path as PathParam
from ryuzaki_core.file_checks import (
    FILE_TYPE_DETECTOR,
    FILE_TYPE_DETECTOR_VERSION,
    HASH_SET_FORMAT,
    Detection,
    HashSetError,
    check_type,
    detect_type,
    parse_hash_set,
)
from ryuzaki_core.ingest import PARSER_VERSION
from ryuzaki_core.ingest.context_readers import CONTEXT_READER_VERSION
from ryuzaki_core.schemas.evidence import (
    DIGEST_ID_PATTERN,
    CaseSnapshot,
    CoverageCount,
    EvidenceScope,
    digest_id,
    exhibit_number,
)
from ryuzaki_core.schemas.file_checks import (
    FILE_CHECKS_FEATURE,
    HASH_SET_NAME_MAX,
    HASH_SET_VERSION_MAX,
    HASH_SETS_MAX,
    FileCheckAttachment,
    FileCheckFilter,
    FileCheckItem,
    FileChecksPayload,
    FileChecksResult,
    FileTypeCheck,
    HashSetDisposition,
    HashSetInfo,
    HashSetMatch,
    TypeClaim,
)

from .audit import canonical, sha256_hex
from .cases import (
    CaseIdPath,
    CaseStore,
    Store,
    _audit_failed,
    _get,
    _write_atomic,
    artifact_entries,
    cases_router,
)
from .device_logs import check_pin
from .errors import ApiError, error_responses, not_found
from .evidence_events import artifact_source, case_snapshot, snapshot_source
from .log_redaction import SafeStr
from .routes import Services, Svc
from .transport_artifacts import ArtifactRow
from .transport_file_checks import FileChecksResponse, HashSetsResponse

log = logging.getLogger("ryuzaki_api.file_checks")

FILE_CHECKS_REVISION = "1"
SetIdPath = Annotated[str, PathParam(pattern=DIGEST_ID_PATTERN)]


# -- hash-set storage -------------------------------------------------------------------------


def _path(store: CaseStore, case_id: str) -> Any:
    return store._case_dir(case_id) / "hash_sets.json"


def _read_raw(store: CaseStore, case_id: str) -> bytes | None:
    try:
        return bytes(_path(store, case_id).read_bytes())
    except FileNotFoundError:
        return None


def stored_sets(store: CaseStore, case_id: str) -> list[dict[str, Any]]:
    """The kept sets `{info, hashes}` in import order (`hashes`: SHA-256 -> entry name)."""
    raw = _read_raw(store, case_id)
    if raw is None:
        return []
    try:
        sets: list[dict[str, Any]] = json.loads(raw)["sets"]
    except (json.JSONDecodeError, KeyError, TypeError):
        log.warning("hash sets unreadable case=%s", SafeStr(case_id))
        raise ApiError(500, "internal_error", "The case's hash sets could not be read.") from None
    return sets


def _write_and_record(
    store: CaseStore, case_id: str, sets: list[dict[str, Any]], event: str, info: HashSetInfo
) -> None:
    path = _path(store, case_id)
    previous = _read_raw(store, case_id)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _write_atomic(path, json.dumps({"sets": sets}, ensure_ascii=False).encode())
    try:
        store.record(
            case_id,
            event,
            hash_set_id=info.set_id,
            hash_set_disposition=info.disposition,
            hash_set_sha256=info.file_sha256,
            n_hashes=info.n_hashes,
        )
    except OSError:
        if previous is None:
            path.unlink(missing_ok=True)
        else:
            _write_atomic(path, previous)
        raise _audit_failed() from None


# -- checking files ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Set:
    info: HashSetInfo
    hashes: dict[str, str | None]


def _sets(store: CaseStore, case_id: str) -> list[_Set]:
    return [
        _Set(HashSetInfo.model_validate(s["info"]), dict(s["hashes"]))
        for s in stored_sets(store, case_id)
    ]


def _matches(sets: list[_Set], sha256: str | None) -> tuple[HashSetMatch, ...]:
    if sha256 is None:
        return ()
    return tuple(
        HashSetMatch(
            set_id=s.info.set_id,
            name=s.info.name,
            version=s.info.version,
            disposition=s.info.disposition,
            entry_name=s.hashes[sha256],
        )
        for s in sets
        if sha256 in s.hashes
    )


def _type_check(d: Detection | None, filename: str | None, declared: str | None) -> FileTypeCheck:
    status, claims = check_type(d, filename, declared)
    return FileTypeCheck(
        detector=FILE_TYPE_DETECTOR,
        detector_version=FILE_TYPE_DETECTOR_VERSION,
        method=None if d is None else d.method,
        signature=None if d is None else d.signature,
        detected_media_type=None if d is None else d.media_type,
        detected_label=None if d is None else d.label,
        claims=tuple(
            TypeClaim(
                source=c.source, value=c.value, recognised=c.recognised, consistent=c.consistent
            )
            for c in claims
        ),
        status=status,
    )


def _kept(store: CaseStore, case_id: str, file_id: str, sha256: str) -> bytes | None:
    """The exhibit's kept bytes if they are still the ones the case recorded."""
    try:
        data = store.file_bytes(case_id, file_id)
    except OSError:
        return None
    return data if data is not None and sha256_hex(data) == sha256 else None


def _exhibit_items(store: CaseStore, case: dict[str, Any], sets: list[_Set]) -> list[FileCheckItem]:
    case_id = case["case_id"]
    entries = [(snapshot_source(f), f, int(f["preview"]["n_bytes"])) for f in case["files"]]
    entries += [(artifact_source(a), a, int(a["n_bytes"])) for a in artifact_entries(case)]
    out = []
    for src, entry, n_bytes in sorted(entries, key=lambda x: exhibit_number(x[0].file_id)):
        data = _kept(store, case_id, src.file_id, src.file_sha256)
        filename = str(entry.get("filename") or "")[-300:] or None
        out.append(
            FileCheckItem(
                item_id=digest_id(
                    {
                        "case": case_id,
                        "file": src.file_id,
                        "sha": src.file_sha256,
                        "kind": "exhibit",
                    }
                ),
                target="exhibit",
                file_id=src.file_id,
                filename=filename,
                n_bytes=n_bytes,
                sha256=src.file_sha256,
                file_type=_type_check(None if data is None else detect_type(data), filename, None),
                hash_matches=_matches(sets, src.file_sha256),
            )
        )
    return out


def _attachment_items(
    svc: Services, store: CaseStore, case: dict[str, Any], sets: list[_Set]
) -> tuple[list[FileCheckItem], list[str]]:
    """Every attachment the context readers list in the readable message exhibits, and the
    exhibits whose attachments could not be listed."""
    from .context_views import _attachment, _exhibit  # here: keeps the routers' order
    from .timeline import _cached_load

    case_id = case["case_id"]
    out: list[FileCheckItem] = []
    unreadable: list[str] = []
    for f in case["files"]:
        loaded = _cached_load(svc, store, case_id, f)
        if loaded.problem is not None:
            unreadable.append(f["file_id"])
            continue
        x = _exhibit(store, case_id, loaded)
        if x.unreadable:
            unreadable.append(f["file_id"])
        if x.context is None:
            continue
        for rec in x.context.records:
            for a in rec.attachments:
                e = _attachment(x, rec, a)
                out.append(
                    FileCheckItem(
                        item_id=e.attachment_id,
                        target="attachment",
                        file_id=e.file_id,
                        filename=e.filename,
                        n_bytes=e.n_bytes,
                        sha256=e.sha256,
                        attachment=FileCheckAttachment(
                            attachment_id=e.attachment_id,
                            source_item=e.source_item,
                            ordinal=e.ordinal,
                            link=e.link,
                            parent=e.parent,
                            content=e.content,
                            declared_media_type=e.media_type,
                        ),
                        file_type=_type_check(a.file_type, e.filename, e.media_type),
                        hash_matches=_matches(sets, e.sha256),
                    )
                )
    return out, unreadable


def build_file_checks(
    svc: Services, store: CaseStore, case: dict[str, Any], snapshot: CaseSnapshot
) -> FileChecksResult:
    case_id = case["case_id"]
    with store._lock:
        sets = _sets(store, case_id)
    exhibits = _exhibit_items(store, case, sets)
    attachments, unreadable = _attachment_items(svc, store, case, sets)
    items = exhibits + attachments
    reasons = []
    if any(i.file_type.status == "not_read" for i in exhibits):
        reasons.append("source_unavailable")
    if unreadable:
        reasons.append("context_unreadable")

    def n(pred: Any) -> int:
        return sum(1 for i in items if pred(i))

    def disp(d: str) -> Any:
        return lambda i: any(m.disposition == d for m in i.hash_matches)

    total = len(items)
    coverage = (
        CoverageCount(name="exhibits", count=len(exhibits), unit="files"),
        CoverageCount(name="attachments", count=len(attachments), unit="files"),
        CoverageCount(
            name="type_mismatch",
            count=n(lambda i: i.file_type.status == "mismatch"),
            unit="files",
            denominator=total,
            denominator_name="files",
        ),
        CoverageCount(
            name="type_not_read",
            count=n(lambda i: i.file_type.status == "not_read"),
            unit="files",
            denominator=total,
            denominator_name="files",
        ),
        CoverageCount(
            name="hash_flagged",
            count=n(disp("flag")),
            unit="files",
            denominator=total,
            denominator_name="files",
        ),
        CoverageCount(
            name="hash_known_good",
            count=n(disp("known_good")),
            unit="files",
            denominator=total,
            denominator_name="files",
        ),
    )
    payload = FileChecksPayload(
        detector=FILE_TYPE_DETECTOR,
        detector_version=FILE_TYPE_DETECTOR_VERSION,
        hash_sets=tuple(s.info for s in sets),
        items=tuple(items),
        context_unreadable=tuple(unreadable),
    )
    config = {
        "file_checks": FILE_CHECKS_REVISION,
        "detector": [FILE_TYPE_DETECTOR, FILE_TYPE_DETECTOR_VERSION],
        "context_reader": CONTEXT_READER_VERSION,
        "parser_version": PARSER_VERSION,
        "hash_sets": [[s.info.set_id, s.info.file_sha256] for s in sets],
    }
    result = FileChecksResult.seal(
        feature=FILE_CHECKS_FEATURE,
        feature_revision=FILE_CHECKS_REVISION,
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=EvidenceScope(case_id=case_id, snapshot_id=snapshot.snapshot_id),
        config_sha256=sha256_hex(canonical(config)),
        status="partial" if reasons else "ready",
        reasons=tuple(reasons),
        observation_class="observed_fact",
        coverage=coverage,
        payload=payload,
    )
    assert isinstance(result, FileChecksResult)
    return result


# -- the artifact table's filter --------------------------------------------------------------


@dataclass(frozen=True)
class FileCheckRows:
    """What the `file_check` filter admits: exhibits by file id, messages by (file, revision,
    row) of a linked attachment's parent."""

    filters: tuple[FileCheckFilter, ...]
    config_sha256: str
    mismatch_files: frozenset[str]
    mismatch_messages: frozenset[tuple[str, str, int]]
    flagged_files: frozenset[str]
    flagged_messages: frozenset[tuple[str, str, int]]
    known_good_files: frozenset[str]

    def digest(self, scope_digest: str) -> str:
        return digest_id(
            {"scope": scope_digest, "file_check": list(self.filters), "config": self.config_sha256}
        )

    def admits(self, row: ArtifactRow) -> bool:
        fid = row.ref.file_id
        if "hide_known_good" in self.filters and fid in self.known_good_files:
            return False
        wants = [f for f in self.filters if f != "hide_known_good"]
        if not wants:
            return True
        msg = (
            (fid, row.event.ref.parse_revision, row.event.ref.row_index)
            if row.event is not None
            else None
        )
        if "type_mismatch" in wants and (
            fid in self.mismatch_files or msg in self.mismatch_messages
        ):
            return True
        return "hash_flagged" in wants and (
            fid in self.flagged_files or msg in self.flagged_messages
        )


def file_check_filter(
    svc: Services, store: CaseStore, case: dict[str, Any], filters: list[FileCheckFilter] | None
) -> FileCheckRows | None:
    """The `file_check` filter of the current case, or None when no filter is asked for."""
    if not filters:
        return None
    result = build_file_checks(svc, store, case, case_snapshot(case))
    items = result.payload.items

    def files(pred: Any) -> frozenset[str]:
        return frozenset(i.file_id for i in items if i.target == "exhibit" and pred(i))

    def messages(pred: Any) -> frozenset[tuple[str, str, int]]:
        return frozenset(
            (p.file_id, p.parse_revision, p.row_index)
            for i in items
            if i.attachment is not None and (p := i.attachment.parent) is not None and pred(i)
        )

    def mismatch(i: FileCheckItem) -> bool:
        return i.file_type.status == "mismatch"

    def flagged(i: FileCheckItem) -> bool:
        return any(m.disposition == "flag" for m in i.hash_matches)

    def known(i: FileCheckItem) -> bool:
        return any(m.disposition == "known_good" for m in i.hash_matches)

    return FileCheckRows(
        filters=tuple(sorted(set(filters))),
        config_sha256=result.config_sha256,
        mismatch_files=files(mismatch),
        mismatch_messages=messages(mismatch),
        flagged_files=files(flagged),
        flagged_messages=messages(flagged),
        known_good_files=files(known),
    )


# -- routes -----------------------------------------------------------------------------------


@cases_router.get(
    "/{case_id}/file-checks",
    response_model=FileChecksResponse,
    responses=error_responses(400, 404, 409),
    summary="Every exhibit and attachment: content type vs claimed type, and hash-set matches",
)
def case_file_checks(
    case_id: CaseIdPath,
    response: Response,
    svc: Svc,
    store: Store,
    snapshot_id: Annotated[
        str | None,
        Query(
            pattern=DIGEST_ID_PATTERN,
            description="The snapshot the caller is reading; 409 snapshot_changed if the case's "
            "sources changed since.",
        ),
    ] = None,
) -> FileChecksResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot = check_pin(case, snapshot_id)
    return FileChecksResponse(
        snapshot=snapshot, result=build_file_checks(svc, store, case, snapshot)
    )


@cases_router.get(
    "/{case_id}/hash-sets",
    response_model=HashSetsResponse,
    responses=error_responses(400, 404),
    summary="The case's imported known-file hash sets (metadata only)",
)
def list_hash_sets(case_id: CaseIdPath, response: Response, store: Store) -> HashSetsResponse:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    with store._lock:
        return HashSetsResponse(hash_sets=[s.info for s in _sets(store, case_id)])


@cases_router.post(
    "/{case_id}/hash-sets",
    status_code=201,
    response_model=HashSetInfo,
    responses=error_responses(400, 404, 409, 413, 422, 500),
    summary="Import a known-file hash set (CSV of SHA-256; kept on this machine only)",
)
async def import_hash_set(
    case_id: CaseIdPath,
    response: Response,
    svc: Svc,
    store: Store,
    file: Annotated[UploadFile, File(description="CSV with a sha256 (or SHA-256) column.")],
    name: Annotated[str, Form(min_length=1, max_length=HASH_SET_NAME_MAX)],
    version: Annotated[str, Form(min_length=1, max_length=HASH_SET_VERSION_MAX)],
    disposition: Annotated[HashSetDisposition, Form()],
) -> HashSetInfo:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    name, version = name.strip(), version.strip()
    if not name or not version:
        raise ApiError(422, "validation_error", "A hash set needs a name and a version.")
    limit = svc.settings.max_file_bytes
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise ApiError(413, "payload_too_large", f"file exceeds {limit} bytes.")
    try:
        hashes = parse_hash_set(data)
    except HashSetError as e:
        raise ApiError(422, e.code, e.message) from None
    file_sha256 = sha256_hex(data)
    set_id = digest_id(
        {
            "case": case_id,
            "file_sha256": file_sha256,
            "name": name,
            "version": version,
            "disposition": disposition,
        }
    )
    info = HashSetInfo(
        set_id=set_id,
        name=name,
        version=version,
        disposition=disposition,
        format=HASH_SET_FORMAT,
        file_sha256=file_sha256,
        n_hashes=len(hashes),
        imported_at=store.now(),
    )
    with store._lock:
        sets = stored_sets(store, case_id)
        if any(s["info"]["set_id"] == set_id for s in sets):
            raise ApiError(409, "hash_set_exists", "This hash set is already imported.")
        if len(sets) >= HASH_SETS_MAX:
            raise ApiError(
                409, "too_many_hash_sets", f"A case keeps at most {HASH_SETS_MAX} hash sets."
            )
        record = {"info": info.model_dump(mode="json"), "hashes": hashes}
        _write_and_record(store, case_id, [*sets, record], "hash_set_imported", info)
    log.info("hash set imported case=%s", SafeStr(case_id))
    return info


@cases_router.delete(
    "/{case_id}/hash-sets/{set_id}",
    status_code=204,
    responses=error_responses(400, 404, 500),
    summary="Remove an imported hash set",
)
def delete_hash_set(case_id: CaseIdPath, set_id: SetIdPath, store: Store) -> Response:
    _get(store, case_id)
    with store._lock:
        sets = stored_sets(store, case_id)
        i = next((i for i, s in enumerate(sets) if s["info"]["set_id"] == set_id), None)
        if i is None:
            raise not_found()
        info = HashSetInfo.model_validate(sets[i]["info"])
        _write_and_record(store, case_id, sets[:i] + sets[i + 1 :], "hash_set_removed", info)
    log.info("hash set removed case=%s", SafeStr(case_id))
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
