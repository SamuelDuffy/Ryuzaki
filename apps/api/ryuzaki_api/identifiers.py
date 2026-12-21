"""Parsed phone numbers and device ids of a case's exhibits (lane XCASE-PHONE, parser `ident-v1`).

- `GET`, `PUT` and `DELETE /v1/cases/{case_id}/exhibits/{file_id}/identifier-columns`: the
  examiner's declaration of which header columns of a record exhibit (a device log or a
  cell-sector CSV, reader `device_log_csv`) hold phone numbers or device ids, and of which type.
  Audited `identifier_columns_declared` / `identifier_columns_cleared` with the declaration's
  SHA-256 only. Stored in `<case_id>/identifier_columns.json`, bound to the exhibit's SHA-256.
- `POST /v1/cases/{case_id}/identifiers {ref}`: the parsed identifiers one artifact carries
  (`ArtifactIdentifiersResponse`). Values are shown, so a response that lists any is recorded
  first as `content_viewed` (kind `artifact_identifiers`, ids and counts only).

Sources (`ryuzaki_core.identifiers`): an SMS-backup XML's row addresses (whole exhibit), a
Telegram export's shared contact cards (whole exhibit), and a record's declared identifier
columns (one record, or every record for the whole exhibit). The cross-case correlation route
reads the same per-exhibit parse (`exhibit_identifiers`). Nothing is logged or echoed beyond ids.
"""

from __future__ import annotations

import json
import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

from fastapi import Response
from ryuzaki_core.identifiers import (
    IdentifierColumnsError,
    check_columns,
    record_identifiers,
    sms_backup_identifiers,
    telegram_contact_identifiers,
)
from ryuzaki_core.ingest.cdr_records import CdrReadError, read_cdr
from ryuzaki_core.number_links import cdr_identifiers
from ryuzaki_core.schemas.artifacts import ArtifactRef
from ryuzaki_core.schemas.cdr import CdrDeclaration
from ryuzaki_core.schemas.evidence import SnapshotSource
from ryuzaki_core.schemas.identifiers import (
    IDENTIFIER_PARSER_VERSION,
    IDENTIFIERS_SHOWN_MAX,
    ArtifactIdentifiersRequest,
    ArtifactIdentifiersResponse,
    ArtifactIdentifiersStatus,
    IdentifierColumnsDeclaration,
    IdentifierColumnsState,
    ParsedIdentifier,
)

from .audit import canonical, sha256_hex
from .case_manifest import resolve_ref
from .cases import (
    CaseIdPath,
    CaseStore,
    FileIdPath,
    Store,
    _audit_failed,
    _get,
    _write_atomic,
    artifact_entries,
    cases_router,
)
from .errors import ApiError, error_responses
from .evidence_events import artifact_source, case_snapshot, snapshot_source
from .routes import Svc

_COLUMNS_FILE = "identifier_columns.json"


# -- declarations -----------------------------------------------------------------------------


def _read_columns(store: CaseStore, case_id: str) -> dict[str, Any]:
    try:
        raw = (store._case_dir(case_id) / _COLUMNS_FILE).read_bytes()
    except FileNotFoundError:
        return {}
    out: dict[str, Any] = json.loads(raw)
    return out


def declared_columns(
    store: CaseStore, case_id: str, file_id: str, file_sha256: str
) -> tuple[IdentifierColumnsDeclaration, str] | None:
    """The exhibit's declaration and its SHA-256, if one was declared for these bytes."""
    entry = _read_columns(store, case_id).get(file_id)
    if entry is None or entry.get("file_sha256") != file_sha256:
        return None
    decl = IdentifierColumnsDeclaration.model_validate(entry["declaration"])
    return decl, _decl_sha(decl)


def _decl_sha(decl: IdentifierColumnsDeclaration) -> str:
    return sha256_hex(canonical(decl.model_dump(mode="json")))


def _record_entry(case: dict[str, Any], file_id: str) -> dict[str, Any]:
    entry = next(
        (a for a in artifact_entries(case) if a["file_id"] == file_id),
        None,
    )
    if entry is None or entry["reader"] != "device_log_csv":
        raise ApiError(404, "exhibit_not_found", "This case has no such record exhibit.")
    return entry


# -- one exhibit's identifiers ----------------------------------------------------------------


@dataclass(frozen=True)
class ExhibitIdentifiers:
    """What `ident-v1` reads from one exhibit revision. `kind`: `message` (Telegram contacts),
    `sms_backup`, `record` (declared columns), `cdr` (a carrier CDR export's served and other-party
    numbers, gap 11) or `none` (no reader parses identifiers here)."""

    source: SnapshotSource
    kind: str
    status: ArtifactIdentifiersStatus
    identifiers: tuple[ParsedIdentifier, ...] = ()
    declaration: IdentifierColumnsDeclaration | None = None
    declaration_sha256: str | None = None


_CACHE_MAX = 256
_cache: OrderedDict[tuple[str | None, ...], ExhibitIdentifiers] = OrderedDict()
_cache_lock = threading.Lock()


def _bytes(store: CaseStore, case_id: str, src: SnapshotSource) -> bytes | None:
    try:
        data = store.file_bytes(case_id, src.file_id)
    except (OSError, ApiError):
        return None
    if data is None or sha256_hex(data) != src.file_sha256:
        return None
    return data


def _source_kind(entry: dict[str, Any], src: SnapshotSource, *, message: bool) -> str:
    if message:
        return "message" if src.importer == "telegram" else "none"
    if entry["reader"] == "device_log_csv":
        return "record"
    if entry["reader"] == "carrier_cdr_csv":
        return "cdr"
    if entry["reader"] == "unsupported" and entry.get("filename", "").lower().endswith(".xml"):
        return "sms_backup"
    return "none"


def exhibit_identifiers(
    store: CaseStore, case_id: str, entry: dict[str, Any], *, message: bool
) -> ExhibitIdentifiers:
    """One exhibit's parsed identifiers (message file or non-message entry), by exact revision
    and declaration. Exhibits no reader parses identifiers from are `not_parsed` without a read."""
    src = snapshot_source(entry) if message else artifact_source(entry)
    kind = _source_kind(entry, src, message=message)
    if kind == "none":
        return ExhibitIdentifiers(src, kind, "not_parsed")
    declared = (
        declared_columns(store, case_id, src.file_id, src.file_sha256) if kind == "record" else None
    )
    if kind == "record" and declared is None:
        return ExhibitIdentifiers(src, kind, "not_declared")
    decl, decl_sha = declared if declared is not None else (None, None)
    if kind == "cdr":  # the profile declaration is part of the reading
        decl_sha = sha256_hex(canonical(entry.get("declaration")))
    key = (
        case_id,
        src.file_id,
        src.file_sha256,
        src.parse_revision,
        decl_sha,
        IDENTIFIER_PARSER_VERSION,
    )
    with _cache_lock:
        hit = _cache.get(key)
        if hit is not None:
            _cache.move_to_end(key)
            return hit
    data = _bytes(store, case_id, src)
    if data is None:
        return ExhibitIdentifiers(src, kind, "unavailable", (), decl, decl_sha)
    if kind == "message":
        found = telegram_contact_identifiers(data)
    elif kind == "sms_backup":
        found = sms_backup_identifiers(data)
    elif kind == "cdr":
        try:
            found = cdr_identifiers(
                read_cdr(data, CdrDeclaration.model_validate(entry.get("declaration"))).records
            )
        except CdrReadError:
            return ExhibitIdentifiers(src, kind, "unavailable")
    else:
        assert decl is not None
        try:
            found = record_identifiers(data, decl)
        except IdentifierColumnsError:
            return ExhibitIdentifiers(src, kind, "unavailable", (), decl, decl_sha)
    out = ExhibitIdentifiers(src, kind, "parsed" if found else "none", tuple(found), decl, decl_sha)
    with _cache_lock:
        _cache[key] = out
        while len(_cache) > _CACHE_MAX:
            _cache.popitem(last=False)
    return out


def ref_identifiers(
    store: CaseStore, case: dict[str, Any], ref: ArtifactRef
) -> tuple[ExhibitIdentifiers, tuple[ParsedIdentifier, ...]]:
    """The identifiers of one resolved ref: a whole exhibit carries all of its exhibit's, a
    record those of its own index; other locators carry none (`not_parsed`)."""
    f = next((x for x in case["files"] if x["file_id"] == ref.file_id), None)
    entry = f if f is not None else _record_or_any(case, ref.file_id)
    ex = exhibit_identifiers(store, case["case_id"], entry, message=f is not None)
    loc = ref.locator
    if ref.derivative is not None or loc.kind not in ("whole", "record"):
        return ExhibitIdentifiers(ex.source, "none", "not_parsed"), ()
    if loc.kind == "whole":
        return ex, ex.identifiers
    if ex.kind not in ("record", "cdr"):
        return ExhibitIdentifiers(ex.source, "none", "not_parsed"), ()
    return ex, tuple(i for i in ex.identifiers if i.item == loc.record_index)


def _record_or_any(case: dict[str, Any], file_id: str) -> dict[str, Any]:
    return next(a for a in artifact_entries(case) if a["file_id"] == file_id)


# -- routes -----------------------------------------------------------------------------------


@cases_router.get(
    "/{case_id}/exhibits/{file_id}/identifier-columns",
    response_model=IdentifierColumnsState,
    responses=error_responses(400, 404),
    summary="A record exhibit's declared identifier columns (XCASE-PHONE)",
)
def get_identifier_columns(
    case_id: CaseIdPath, file_id: FileIdPath, response: Response, store: Store
) -> IdentifierColumnsState:
    response.headers["Cache-Control"] = "no-store"
    entry = _record_entry(_get(store, case_id), file_id)
    declared = declared_columns(store, case_id, file_id, entry["sha256"])
    if declared is None:
        return IdentifierColumnsState(file_id=file_id)
    return IdentifierColumnsState(
        file_id=file_id, declaration=declared[0], declaration_sha256=declared[1]
    )


@cases_router.put(
    "/{case_id}/exhibits/{file_id}/identifier-columns",
    response_model=IdentifierColumnsState,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Declare which columns of a record exhibit hold phone numbers or device ids (audited)",
)
def put_identifier_columns(
    case_id: CaseIdPath,
    file_id: FileIdPath,
    body: IdentifierColumnsDeclaration,
    store: Store,
) -> IdentifierColumnsState:
    case = _get(store, case_id)
    entry = _record_entry(case, file_id)
    src = artifact_source(entry)
    data = _bytes(store, case_id, src)
    if data is None:
        raise ApiError(409, "source_unavailable", "The exhibit can't be read as it was added.")
    try:
        check_columns(data, body)
    except IdentifierColumnsError as e:
        raise ApiError(
            422, e.code, "A declared column is not in the file's header, or it can't be read."
        ) from None
    decl_sha = _decl_sha(body)
    with store._lock:
        current = _read_columns(store, case_id)
        try:
            store.record(
                case_id,
                "identifier_columns_declared",
                file_id=file_id,
                file_sha256=src.file_sha256,
                declaration_sha256=decl_sha,
            )
        except OSError:
            raise _audit_failed() from None
        current[file_id] = {
            "file_sha256": src.file_sha256,
            "declaration": body.model_dump(mode="json"),
        }
        _write_atomic(store._case_dir(case_id) / _COLUMNS_FILE, json.dumps(current).encode())
    return IdentifierColumnsState(file_id=file_id, declaration=body, declaration_sha256=decl_sha)


@cases_router.delete(
    "/{case_id}/exhibits/{file_id}/identifier-columns",
    status_code=204,
    responses=error_responses(400, 404, 500),
    summary="Withdraw a record exhibit's identifier-column declaration (audited)",
)
def delete_identifier_columns(case_id: CaseIdPath, file_id: FileIdPath, store: Store) -> Response:
    _record_entry(_get(store, case_id), file_id)
    with store._lock:
        current = _read_columns(store, case_id)
        if file_id in current:
            try:
                store.record(case_id, "identifier_columns_cleared", file_id=file_id)
            except OSError:
                raise _audit_failed() from None
            del current[file_id]
            _write_atomic(store._case_dir(case_id) / _COLUMNS_FILE, json.dumps(current).encode())
    return Response(status_code=204)


@cases_router.post(
    "/{case_id}/identifiers",
    response_model=ArtifactIdentifiersResponse,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="The phone numbers and device ids one artifact carries, parsed (recorded as viewed)",
)
def artifact_identifiers(
    case_id: CaseIdPath,
    body: ArtifactIdentifiersRequest,
    response: Response,
    svc: Svc,
    store: Store,
) -> ArtifactIdentifiersResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    resolve_ref(svc, store, case, body.ref)
    ex, found = ref_identifiers(store, case, body.ref)
    status: ArtifactIdentifiersStatus = (
        ex.status if ex.status != "parsed" else ("parsed" if found else "none")
    )
    shown = found[:IDENTIFIERS_SHOWN_MAX]
    if shown:
        try:
            store.record(
                case_id,
                "content_viewed",
                kind="artifact_identifiers",
                file_id=body.ref.file_id,
                file_sha256=body.ref.file_sha256,
                parse_revision=body.ref.parse_revision,
                artifact_id=body.ref.artifact_id(),
                n_shown=len(shown),
            )
        except OSError:
            raise _audit_failed() from None
    return ArtifactIdentifiersResponse(
        ref=body.ref,
        snapshot_id=case_snapshot(case).snapshot_id,
        status=status,
        declaration=ex.declaration,
        declaration_sha256=ex.declaration_sha256,
        identifiers=shown,
        n_identifiers=len(found),
    )
