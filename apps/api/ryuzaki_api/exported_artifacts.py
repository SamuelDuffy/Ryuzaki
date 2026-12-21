"""Read-only parsing of exported Windows and Apple artifacts (competitor gap 6, experimental).

- `POST /v1/cases/{case_id}/exhibits/{file_id}/artifact-parse` reads one kept exhibit whose
  magic bytes are a binary or XML property list, a registry hive (`regf`) or an NTFS `$MFT`
  export, with the versioned parser for that format, and returns an
  `exported_artifact_parse` AnalysisResult (`observed_fact`, payload `experimental`) bound to
  the case snapshot: header fields, every entry with its byte span, typed values and time
  basis, and every parse error with its offset. Text and data values are withheld (byte count
  and digest).
- `POST /v1/cases/{case_id}/exhibits/{file_id}/artifact-bytes` returns one bounded window of
  the file's bytes as stored, around an entry, a parse error or an offset, with that entry's
  decoded value. Recorded as viewed (`content_viewed`, kind `exported_artifact_bytes`, ids,
  hashes and offsets only) before it is returned.

The bytes are read from the case store and checked against the hash recorded when the exhibit
was added; the parsers take an immutable copy and nothing is written to the exhibit. Errors use
the repository envelope with fixed codes; nothing from the file is echoed or logged.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Response
from pydantic import BaseModel, ConfigDict, Field
from ryuzaki_core.ingest.exported_artifacts import parse, window
from ryuzaki_core.ingest.exported_common import Parsed
from ryuzaki_core.schemas import CoverageCount, EvidenceScope
from ryuzaki_core.schemas.evidence import CaseSnapshot
from ryuzaki_core.schemas.exported_artifacts import (
    ENTRY_MAX,
    ERROR_MAX,
    EXPORTED_ARTIFACT_FEATURE,
    CaseExportedArtifactResponse,
    ExportedArtifactBytes,
    ExportedArtifactPayload,
    ExportedArtifactResult,
)

from .audit import canonical, sha256_hex
from .cases import CaseIdPath, FileIdPath, Store, _audit_failed, _get, cases_router
from .errors import ApiError, error_responses
from .evidence_events import _snapshot_changed, case_snapshot
from .sqlite_inspect import _kept

_SNAPSHOT = r"^[0-9a-f]{32}$"
FEATURE_REVISION = "exported-artifacts-1"


class ArtifactParseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snapshot_id: Annotated[str | None, Field(pattern=_SNAPSHOT)] = None


class ArtifactBytesRequest(BaseModel):
    """Exactly one of `entry`, `error` or `offset` names what the window is opened for."""

    model_config = ConfigDict(extra="forbid")

    snapshot_id: Annotated[str | None, Field(pattern=_SNAPSHOT)] = None
    entry: Annotated[int | None, Field(ge=0)] = None
    error: Annotated[int | None, Field(ge=0)] = None
    """Position of the parse error in the result's `errors` list."""
    offset: Annotated[int | None, Field(ge=0)] = None


def _load(
    store: Store, case_id: str, file_id: str, snapshot_id: str | None
) -> tuple[CaseSnapshot, bytes, Parsed]:
    case = _get(store, case_id)
    snapshot = case_snapshot(case)
    if snapshot_id is not None and snapshot_id != snapshot.snapshot_id:
        raise _snapshot_changed()
    _, data = _kept(store, case, file_id)
    parsed = parse(data)
    if parsed is None:
        raise ApiError(
            422,
            "unsupported_format",
            "The file is not a property list, registry hive or $MFT export (checked by its first bytes).",
        )
    return snapshot, data, parsed


@cases_router.post(
    "/{case_id}/exhibits/{file_id}/artifact-parse",
    response_model=CaseExportedArtifactResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Parse one exported plist, registry hive or $MFT exhibit from its bytes (experimental)",
)
def artifact_parse(
    case_id: CaseIdPath,
    file_id: FileIdPath,
    body: ArtifactParseRequest,
    response: Response,
    store: Store,
) -> CaseExportedArtifactResponse:
    response.headers["Cache-Control"] = "no-store"
    snapshot, data, p = _load(store, case_id, file_id, body.snapshot_id)
    payload = ExportedArtifactPayload(
        format=p.format,
        parser=p.parser,
        parser_version=p.parser_version,
        file_sha256=sha256_hex(data),
        n_bytes=len(data),
        header=tuple(p.header),
        header_times=tuple(p.header_times),
        n_entries=p.n_entries_seen,
        entries_truncated=p.n_entries_seen > len(p.entries),
        entries=tuple(p.entries),
        n_errors=len(p.errors),
        errors_truncated=len(p.errors) > ERROR_MAX,
        errors=tuple(p.errors[:ERROR_MAX]),
        budget_exhausted=p.budget_exhausted,
    )
    reasons: list[str] = []
    if p.errors:
        reasons.append("parse_errors")
    if p.budget_exhausted:
        reasons.append("budget_exhausted")
    if payload.entries_truncated or payload.errors_truncated:
        reasons.append("list_truncated")
    scope = EvidenceScope(case_id=case_id, snapshot_id=snapshot.snapshot_id, file_ids=(file_id,))
    result = ExportedArtifactResult.seal(
        feature=EXPORTED_ARTIFACT_FEATURE,
        feature_revision=FEATURE_REVISION,
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        config_sha256=sha256_hex(
            canonical(
                {
                    "feature": EXPORTED_ARTIFACT_FEATURE,
                    "parser": p.parser,
                    "parser_version": p.parser_version,
                }
            )
        ),
        status="partial" if reasons else "ready",
        reasons=tuple(reasons),
        observation_class="observed_fact",
        coverage=(
            CoverageCount(
                name="entries_listed",
                count=len(p.entries),
                unit="entries",
                denominator=p.n_entries_seen,
                denominator_name="entries_found",
            ),
            CoverageCount(name="parse_errors", count=len(p.errors), unit="errors"),
        ),
        payload=payload,
    )
    return CaseExportedArtifactResponse(snapshot=snapshot, result=result)  # type: ignore[arg-type]


@cases_router.post(
    "/{case_id}/exhibits/{file_id}/artifact-bytes",
    response_model=ExportedArtifactBytes,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="A window of an exported artifact's bytes with an entry's decoded value (audited first)",
)
def artifact_bytes(
    case_id: CaseIdPath,
    file_id: FileIdPath,
    body: ArtifactBytesRequest,
    response: Response,
    store: Store,
) -> ExportedArtifactBytes:
    response.headers["Cache-Control"] = "no-store"
    if sum(x is not None for x in (body.entry, body.error, body.offset)) != 1:
        raise ApiError(422, "target_required", "Name one entry, parse error or offset.")
    _, data, p = _load(store, case_id, file_id, body.snapshot_id)
    entry = None
    if body.entry is not None:
        if body.entry >= len(p.entries):
            raise ApiError(404, "entry_not_found", "The parse lists no such entry.")
        entry = p.entries[body.entry]
        hl_off, hl_len = entry.offset, entry.length
    elif body.error is not None:
        if body.error >= min(len(p.errors), ERROR_MAX):
            raise ApiError(404, "error_not_found", "The parse lists no such error.")
        issue = p.errors[body.error]
        hl_off, hl_len = issue.offset, issue.length or 1
        if issue.entry is not None and issue.entry < min(len(p.entries), ENTRY_MAX):
            entry = p.entries[issue.entry]
    else:
        assert body.offset is not None
        if body.offset >= len(data):
            raise ApiError(404, "offset_not_found", "The offset is past the end of the file.")
        hl_off, hl_len = body.offset, 1
    hl_off = min(hl_off, len(data))
    start, end = window(len(data), hl_off, hl_len)
    decoded = p.decoded.get(entry.index) if entry is not None else None
    # Recorded before the bytes are returned: no unrecorded viewing (500 and no bytes on failure).
    try:
        store.record(
            case_id,
            "content_viewed",
            kind="exported_artifact_bytes",
            file_id=file_id,
            file_sha256=sha256_hex(data),
            parser_version=p.parser_version,
            entry=entry.index if entry is not None else None,
            window_offset=start,
            n_bytes=end - start,
        )
    except OSError:
        raise _audit_failed() from None
    return ExportedArtifactBytes(
        file_id=file_id,
        file_sha256=sha256_hex(data),
        format=p.format,
        parser_version=p.parser_version,
        window_offset=start,
        bytes_hex=data[start:end].hex(),
        highlight_offset=hl_off,
        highlight_length=max(0, min(hl_len, end - hl_off)) if hl_off < end else 0,
        entry=entry,
        decoded=decoded[0] if decoded else None,
        decoded_kind=decoded[1] if decoded else None,
        decoded_note=decoded[2] if decoded else None,
    )
