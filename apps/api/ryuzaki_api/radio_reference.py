"""Tower and BSSID reference lookup (competitor gap 10, experimental).

- `GET /v1/radio-reference`: which offline reference is installed (its provenance), or why none
  can be used (fixed codes; rejected rows by line number only).
- `GET /v1/radio-reference/records/{line}?revision=`: one reference record replayed from the
  current file, with its CSV line as written. A revision other than the installed one is 409
  `reference_changed`, so a stored coordinate link either replays exactly or says it can't.
- `POST /v1/cases/{case_id}/radio-reference/lookup`: for each declared record exhibit
  (`device_log_csv`, RP01) and key column(s), one row per record with the reference records for
  its key and an explicit state (known, conflicting, stale, absent, key missing, key invalid).
  A `radio_reference_lookup` AnalysisResult (`observed_fact` about the REFERENCE, payload status
  `experimental`) bound to the case snapshot and to the reference's hashes; `reference_revision`
  pins it (409 `reference_changed`).

The reference is one folder on this computer (`Settings.radio_reference_dir`); nothing is fetched
online. A reference location is never a device position. Keys read from records (site, sector,
BSSID) are record metadata of the same standing as native ids, as in BT05: not audited as a
content view, never logged, and never echoed in an error.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from ryuzaki_core.ingest.device_records import DEVICE_LOG_REVISION
from ryuzaki_core.radio_reference import (
    LIMITS,
    RADIO_LOOKUP_REVISION,
    LoadedReference,
    ReferenceError,
    finish,
    load_reference,
    lookup,
)
from ryuzaki_core.schemas import CaseSnapshot, CoverageCount, EvidenceScope
from ryuzaki_core.schemas.evidence import DIGEST_ID_PATTERN
from ryuzaki_core.schemas.radio_reference import (
    LOOKUP_RECORDS_MAX,
    LOOKUP_SOURCES_MAX,
    RADIO_LOOKUP_FEATURE,
    LookupDeclaration,
    LookupRow,
    RadioLookupPayload,
    RadioLookupResult,
    ReferenceProvenance,
    ReferenceRecordReplay,
)
from ryuzaki_core.sectors import SectorError, read_columns

from .audit import canonical, sha256_hex
from .cases import CaseIdPath, Store, _get, artifact_entries, cases_router
from .device_logs import LoadedLog, check_pin, load_log, status_of
from .errors import ApiError, error_responses
from .routes import Svc
from .transport import DeviceLogSourceStatus

radio_reference_router = APIRouter(prefix="/v1/radio-reference", tags=["radio-reference"])

_CACHE: dict[tuple[str, int, int], LoadedReference] = {}


def _stamp(folder: Path) -> tuple[str, int, int]:
    """Cache key: the folder and its manifest's mtime and size (a changed file reloads, and the
    data hash is verified again on every load)."""
    try:
        st = (folder / "reference.json").stat()
    except OSError:
        return (str(folder), -1, -1)
    return (str(folder), st.st_mtime_ns, st.st_size)


def current_reference(folder: Path) -> LoadedReference:
    key = _stamp(folder)
    hit = _CACHE.get(key)
    if hit is not None:
        return hit
    ref = load_reference(folder)
    _CACHE.clear()
    _CACHE[key] = ref
    return ref


def _unavailable(e: ReferenceError) -> ApiError:
    return ApiError(409, "reference_unavailable", f"The offline reference can't be used: {e.code}.")


class ReferenceStatus(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    status: Literal["available", "unavailable"]
    reason: str | None = None
    rejected_lines: list[int] = []
    """The first rejected CSV line numbers (never their values)."""
    reference: ReferenceProvenance | None = None


@radio_reference_router.get(
    "", response_model=ReferenceStatus, summary="The installed offline tower and BSSID reference"
)
def reference_status(svc: Svc, response: Response) -> ReferenceStatus:
    response.headers["Cache-Control"] = "no-store"
    try:
        ref = current_reference(svc.settings.radio_reference_dir)
    except ReferenceError as e:
        return ReferenceStatus(status="unavailable", reason=e.code, rejected_lines=list(e.lines))
    return ReferenceStatus(status="available", reference=ref.provenance)


@radio_reference_router.get(
    "/records/{line}",
    response_model=ReferenceRecordReplay,
    responses=error_responses(404, 409, 422),
    summary="Replay one reference record from the installed reference",
)
def replay_record(
    svc: Svc,
    response: Response,
    line: int,
    revision: str = Query(min_length=1, max_length=40),
    data_sha256: str | None = Query(default=None, pattern=r"^[0-9a-f]{64}$"),
) -> ReferenceRecordReplay:
    response.headers["Cache-Control"] = "no-store"
    try:
        ref = current_reference(svc.settings.radio_reference_dir)
    except ReferenceError as e:
        raise _unavailable(e) from None
    p = ref.provenance
    if revision != p.revision or (data_sha256 is not None and data_sha256 != p.data_sha256):
        raise ApiError(409, "reference_changed", "The installed reference is another revision.")
    at = next((i for i, r in enumerate(ref.records) if r.line == line), None)
    if at is None:
        raise ApiError(404, "unknown_record", "No reference record starts on that line.")
    return ReferenceRecordReplay(reference=p, record=ref.records[at], written=ref.lines[at])


# -- the case lookup --------------------------------------------------------------------------


class RadioLookupRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    snapshot_id: str | None = Field(default=None, pattern=DIGEST_ID_PATTERN)
    reference_revision: str | None = Field(default=None, min_length=1, max_length=40)
    """Pin: the lookup refuses (409 `reference_changed`) when another revision is installed."""
    sources: list[LookupDeclaration] = Field(min_length=1, max_length=LOOKUP_SOURCES_MAX)


class CaseRadioLookupResponse(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    snapshot: CaseSnapshot
    sources: list[DeviceLogSourceStatus]
    result: RadioLookupResult


def _load(
    store: Store, case: dict[str, Any], case_id: str, file_id: str
) -> tuple[LoadedLog, bytes]:
    entry = next(
        (
            e
            for e in artifact_entries(case)
            if e["file_id"] == file_id and e.get("reader") == "device_log_csv"
        ),
        None,
    )
    if entry is None:
        raise ApiError(422, "unknown_file", "A named exhibit is not a record exhibit of this case.")
    loaded = load_log(store, case_id, entry)
    if loaded.problem is not None:
        raise ApiError(409, "source_unavailable", f"An exhibit can't be read: {loaded.problem}.")
    if len(loaded.records) > LOOKUP_RECORDS_MAX:
        raise ApiError(
            422, "too_many_records", "An exhibit has more records than one lookup holds."
        )
    try:
        data = store.file_bytes(case_id, file_id)
    except OSError:
        data = None
    if data is None or sha256_hex(data) != loaded.source.file_sha256:
        raise ApiError(409, "source_unavailable", "An exhibit can't be read now.")
    return loaded, data


def _coverage(rows: tuple[LookupRow, ...]) -> tuple[CoverageCount, ...]:
    n = len(rows)
    by: Counter[str] = Counter(r.state for r in rows)
    return tuple(
        CoverageCount(
            name=f"{s}_keys",
            count=by[s],
            unit="records",
            denominator=n,
            denominator_name="looked-up records",
        )
        for s in ("known", "conflicting", "stale", "absent", "key_missing", "key_invalid")
    )


@cases_router.post(
    "/{case_id}/radio-reference/lookup",
    response_model=CaseRadioLookupResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Look up record tower and BSSID keys in the offline reference (experimental)",
)
def lookup_radio_keys(
    case_id: CaseIdPath,
    body: RadioLookupRequest,
    response: Response,
    store: Store,
    svc: Svc,
) -> CaseRadioLookupResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot = check_pin(case, body.snapshot_id)
    try:
        ref = current_reference(svc.settings.radio_reference_dir)
    except ReferenceError as e:
        raise _unavailable(e) from None
    if body.reference_revision is not None and body.reference_revision != ref.provenance.revision:
        raise ApiError(409, "reference_changed", "The installed reference is another revision.")
    if len({(s.file_id, s.key_type) for s in body.sources}) != len(body.sources):
        raise ApiError(422, "duplicate_source", "Each exhibit and key type is declared once.")
    rows: list[LookupRow] = []
    logs: list[LoadedLog] = []
    for i, decl in enumerate(body.sources):
        log, data = _load(store, case, case_id, decl.file_id)
        logs.append(log)
        try:
            rows += lookup(
                ref=ref,
                source_index=i,
                decl=decl,
                log=log.declaration,
                records=log.records,
                cells=read_columns(data, list(decl.key_columns)),
            )
        except SectorError as e:
            raise ApiError(409 if e.code == "source_changed" else 422, e.code, e.message) from None
    done, records = finish(ref, rows)
    payload = RadioLookupPayload(
        reference=ref.provenance,
        sources=tuple(body.sources),
        rows=done,
        records=records,
        limits=LIMITS,
    )
    open_states = Counter(r.state for r in done if r.state != "known")
    status: Literal["ready", "partial", "insufficient"] = (
        "insufficient"
        if not any(r.state in ("known", "conflicting", "stale") for r in done)
        else "partial"
        if open_states
        else "ready"
    )
    unique = sorted({x.source.file_id for x in logs})
    result = RadioLookupResult.seal(
        feature=RADIO_LOOKUP_FEATURE,
        feature_revision=RADIO_LOOKUP_REVISION,
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=EvidenceScope(
            case_id=case_id, snapshot_id=snapshot.snapshot_id, file_ids=tuple(unique)
        ),
        config_sha256=sha256_hex(
            canonical(
                {
                    "lookup": RADIO_LOOKUP_REVISION,
                    "device_log": DEVICE_LOG_REVISION,
                    "request": body.model_dump(mode="json", exclude={"snapshot_id"}),
                    "reference": [
                        ref.provenance.reference_id,
                        ref.provenance.revision,
                        ref.provenance.data_sha256,
                        ref.provenance.manifest_sha256,
                    ],
                    "exhibits": [
                        [x.source.file_id, x.source.file_sha256, x.source.parse_revision]
                        for x in logs
                    ],
                }
            )
        ),
        status=status,
        reasons=tuple(sorted(open_states)),
        observation_class="observed_fact",
        coverage=_coverage(done),
        payload=payload,
    )
    statuses = {x.source.file_id: status_of(x) for x in logs}
    return CaseRadioLookupResponse(
        snapshot=snapshot, sources=list(statuses.values()), result=result
    )
