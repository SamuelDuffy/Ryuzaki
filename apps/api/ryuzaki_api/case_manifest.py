"""The mixed-source case manifest and artifact references (review platform RP01).

- `GET /v1/cases/{case_id}/manifest`: every exhibit of the case (message or not) in the one
  case snapshot, with its reader, state, capabilities and artifact count, plus each exhibit's
  file name (`exhibit_files`, `exhibit-files-v1`, additive). Metadata only.
- `POST /v1/cases/{case_id}/artifacts/resolve`: check an `ArtifactRef` against the case and
  the exhibit's current revision (`resolve_ref`, the one resolve function every ref-taking
  route uses). Metadata only, so nothing is recorded as viewed.
- `POST /v1/cases/{case_id}/exhibits`: add one non-message file (an image, a device log with
  its declaration, or any other file as `unsupported`). Its bytes are kept unchanged and
  written once; the audit records `case_file_added` with the reader and kind.

`resolve_ref` checks, in this fixed order:
1. the ref names another case -> 422 `ref_other_case` (the other case is not looked up);
2. the exhibit is no longer in the case -> 409 `source_deleted`;
3. `(file_sha256, parse_revision)` differ from the exhibit's current ones -> 409
   `revision_incompatible`;
4. the kept bytes can't be read (missing, inaccessible, changed, unparseable) -> 409
   `source_unavailable`;
5. the reader has no such locator kind -> 422 `locator_unsupported`;
6. no such message, record or derivative, or a region outside the image -> 404
   `ref_not_found`.

Errors use the repository envelope with fixed codes; no filename, value or text is echoed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import File, Form, Response, UploadFile
from pydantic import ValidationError
from ryuzaki_core.documents import DocumentRead
from ryuzaki_core.ingest import PARSER_VERSION, artifact_readers
from ryuzaki_core.ingest.artifact_readers import ArtifactReadError, ReaderName, RecordEntry
from ryuzaki_core.ingest.image_metadata import ImageMetadata
from ryuzaki_core.schemas.artifacts import (
    ArtifactRef,
    AudioRangeLocator,
    CaseManifest,
    FieldCapability,
    FieldStatus,
    ImageDimensions,
    ImageLocator,
    ManifestExhibit,
    MessageLocator,
    PageLocator,
    ReaderCapabilities,
    RecordLocator,
    VideoFrameLocator,
    WholeLocator,
)
from ryuzaki_core.schemas.evidence import EvidenceEvent, exhibit_number
from ryuzaki_core.schemas.exhibit_files import ExhibitFile, ExhibitFiles, NamedCaseManifest

from . import artifact_cache
from .audit import sha256_hex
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
from .evidence_events import _Loaded, artifact_source, case_snapshot, snapshot_source
from .routes import Services, Svc
from .transport import CASE_FILE_ID_PATTERN
from .transport_artifacts import ArtifactResolveRequest, ArtifactResolveResponse

DECLARATION_MAX_CHARS = 4000
_MESSAGE_LOCATORS = ("whole", "message")


@dataclass(frozen=True)
class ExhibitRead:
    """One exhibit as read now: its manifest entry and what refs resolve against."""

    exhibit: ManifestExhibit
    rows: frozenset[int] = frozenset()
    records: tuple[RecordEntry, ...] = ()
    frames: frozenset[tuple[int, int, int, int]] = frozenset()
    image: ImageMetadata | None = None
    """An image's own metadata, the reading its `time` and `location` capabilities state."""
    audio: tuple[int, int, int] | None = None
    """BT03: (stream_index, sample_rate, n_frames) of a decoded WAV recording."""
    document: DocumentRead | None = None
    """FF04: a document's units and statuses (no text)."""


# -- reading exhibits -------------------------------------------------------------------------


def _message_fields(
    events: tuple[EvidenceEvent, ...] | None,
) -> tuple[FieldCapability, ...]:
    """What a message exhibit provides, observed on its events (never assumed); all unknown
    when it can't be read (`events` None)."""
    if events is None:
        return artifact_readers.field_table(
            time="unknown",
            account="unknown",
            conversation="unknown",
            native_id="unknown",
            reply="unknown",
            text="unknown",
        )

    def seen(found: bool) -> FieldStatus:
        return "provided" if found else "absent_in_source"

    return artifact_readers.field_table(
        time=seen(any(e.timestamp.status != "unknown" for e in events)),
        account="provided",
        conversation=seen(any(e.conversation is not None for e in events)),
        native_id=seen(any(e.native_message_id is not None for e in events)),
        reply=seen(any(e.reply is not None for e in events)),
        text="provided",
    )


def _message_read(loaded: _Loaded, n_bytes: int) -> ExhibitRead:
    readable = loaded.problem is None
    caps = ReaderCapabilities(
        reader=loaded.source.importer,
        reader_version=PARSER_VERSION,
        locator_kinds=_MESSAGE_LOCATORS,
        fields=_message_fields(loaded.events if readable else None),
    )
    exhibit = ManifestExhibit(
        source=loaded.source,
        artifact_kind="message",
        media_type=None,
        n_bytes=n_bytes,
        state="readable" if readable else (loaded.problem or "source_unreadable"),
        capabilities=caps,
        n_artifacts=len(loaded.events) if readable else None,
        native_namespace=f"exhibit:{loaded.source.file_id}",
    )
    return ExhibitRead(exhibit, frozenset(e.ref.row_index for e in loaded.events))


def read_message_exhibit(
    svc: Services, store: CaseStore, case_id: str, f: dict[str, Any]
) -> ExhibitRead:
    """A message exhibit's manifest entry from its projected events (the projection cache,
    hash-checked against the kept bytes on every call; perf-artifacts-search)."""
    from .timeline import _cached_load  # here: keeps the routers' registration order

    loaded = _cached_load(svc, store, case_id, f)
    n_bytes = int(f["preview"]["n_bytes"])
    if loaded.problem is not None:
        return _message_read(loaded, n_bytes)
    src = loaded.source
    key = ("message-read", case_id, src.file_id, src.file_sha256, src.parse_revision, n_bytes)
    return artifact_cache.derived(
        store, key, loaded.events, lambda: _message_read(loaded, n_bytes), len(loaded.events)
    )


def artifact_key(case_id: str, entry: dict[str, Any]) -> tuple[Any, ...]:
    """The exact revision of a non-message exhibit as read: case, exhibit, bytes, reader
    revision (reader and declaration) and the entry fields the manifest entry shows."""
    src = artifact_source(entry)
    return (
        case_id,
        src.file_id,
        src.file_sha256,
        src.parse_revision,
        entry["reader"],
        entry.get("media_type"),
        int(entry["n_bytes"]),
    )


def read_artifact_exhibit(store: CaseStore, case_id: str, entry: dict[str, Any]) -> ExhibitRead:
    """A non-message exhibit as read now. A readable (or unsupported) read is kept per exact
    revision and served again only after the kept bytes are re-read and their hash checked;
    any other outcome is read again in full (perf-artifacts-search)."""
    key = ("artifact-read", *artifact_key(case_id, entry))
    cache = artifact_cache.exhibit_cache(store)
    hit = cache.get(key)
    if isinstance(hit, ExhibitRead):
        if (
            artifact_cache.kept_bytes_problem(
                store, case_id, hit.exhibit.source.file_id, hit.exhibit.source.file_sha256
            )
            is None
        ):
            return hit
        cache.discard(key)
    read = _read_artifact_exhibit(store, case_id, entry)
    if read.exhibit.state in ("readable", "unsupported"):
        cache.put(key, read, len(read.records))
    return read


def _read_artifact_exhibit(store: CaseStore, case_id: str, entry: dict[str, Any]) -> ExhibitRead:
    src = artifact_source(entry)
    reader = artifact_readers.READERS[entry["reader"]]

    def exhibit(
        state: Any,
        fields: tuple[FieldCapability, ...],
        n: int | None = None,
        dims: ImageDimensions | None = None,
    ) -> ManifestExhibit:
        return ManifestExhibit(
            source=src,
            artifact_kind=reader.artifact_kind,
            media_type=entry.get("media_type"),
            n_bytes=int(entry["n_bytes"]),
            state=state,
            capabilities=reader.capabilities(fields),
            n_artifacts=n,
            dimensions=dims,
            native_namespace=f"exhibit:{src.file_id}",
        )

    unknown = artifact_readers.unknown_fields(reader)
    try:
        data = store.file_bytes(case_id, src.file_id)
    except OSError:
        return ExhibitRead(exhibit("source_inaccessible", unknown))
    if data is None:
        return ExhibitRead(exhibit("source_missing", unknown))
    if sha256_hex(data) != src.file_sha256:
        return ExhibitRead(exhibit("source_changed", unknown))
    try:
        got = artifact_readers.read(reader, data, entry.get("declaration"))
    except (ArtifactReadError, ValidationError):
        return ExhibitRead(exhibit("source_unreadable", unknown))
    if reader.name == "unsupported":
        return ExhibitRead(exhibit("unsupported", got.fields))
    return ExhibitRead(
        exhibit("readable", got.fields, got.n_artifacts, got.dimensions),
        records=got.records,
        frames=got.frames,
        image=got.image,
        audio=got.audio,
        document=got.document,
    )


def read_exhibits(svc: Services, store: CaseStore, case: dict[str, Any]) -> list[ExhibitRead]:
    """Every exhibit of the case, in exhibit order."""
    out = [read_message_exhibit(svc, store, case["case_id"], f) for f in case["files"]]
    out += [read_artifact_exhibit(store, case["case_id"], a) for a in artifact_entries(case)]
    return sorted(out, key=lambda x: exhibit_number(x.exhibit.source.file_id))


def build_manifest(svc: Services, store: CaseStore, case: dict[str, Any]) -> CaseManifest:
    return CaseManifest(
        case_id=case["case_id"],
        snapshot=case_snapshot(case),
        exhibits=tuple(x.exhibit for x in read_exhibits(svc, store, case)),
    )


def build_named_manifest(
    svc: Services, store: CaseStore, case: dict[str, Any]
) -> NamedCaseManifest:
    """The manifest plus every exhibit's file name (`exhibit-files-v1`), as the case holds
    it: blinded to label + extension while a review session is active (`session_view`)."""
    manifest = build_manifest(svc, store, case)
    names = {f["file_id"]: f.get("filename") or "" for f in case["files"]}
    names |= {a["file_id"]: a.get("filename") or "" for a in artifact_entries(case)}
    files = tuple(
        ExhibitFile(file_id=x.source.file_id, filename=names.get(x.source.file_id, "")[-255:])
        for x in manifest.exhibits
    )
    return NamedCaseManifest(**dict(manifest), exhibit_files=ExhibitFiles(files=files))


# -- resolving a ref --------------------------------------------------------------------------


def _not_found() -> ApiError:
    return ApiError(404, "ref_not_found", "No artifact has that reference.")


def _in_range(read: ExhibitRead, ref: ArtifactRef) -> bool:
    loc = ref.locator
    if ref.derivative is not None:
        return False  # no derivative is kept yet (RP04 adds the derivative store)
    if isinstance(loc, WholeLocator):
        return True
    if read.document is not None:
        return document_in_range(read.document, loc)
    if isinstance(loc, MessageLocator):
        return loc.row_index in read.rows
    if isinstance(loc, RecordLocator):
        if loc.record_index >= len(read.records):
            return False
        r = read.records[loc.record_index]
        given = (loc.source_line, loc.native_record_id, loc.native_time)
        actual = (r.source_line, r.native_record_id, r.native_time)
        return all(g is None or g == a for g, a in zip(given, actual, strict=True))
    if isinstance(loc, ImageLocator):
        dims = read.exhibit.dimensions
        return dims is not None and (
            loc.region is None or loc.region.within(dims.width, dims.height)
        )
    if isinstance(loc, VideoFrameLocator):
        # BT02: a frame of an available timing map, in its stream's own time base. No frame
        # pixel grid is read yet, so a frame with a region does not resolve.
        key = (loc.stream_index, loc.pts, loc.time_base_num, loc.time_base_den)
        return loc.region is None and key in read.frames
    if isinstance(loc, AudioRangeLocator):
        # BT03: a half-open sample range of a decoded recording, at the file's own sample rate.
        a = read.audio
        return (
            a is not None
            and (loc.stream_index, loc.sample_rate) == a[:2]
            and loc.sample_end <= a[2]
        )
    return False


def document_in_range(doc: DocumentRead, loc: Any) -> bool:
    """FF04: a page or slide by its index (a region lies on the page's primary image grid, the
    one its OCR derivative is made on), or a paragraph or cell by its ordinal (with its
    `sheet!A1` id when given)."""
    if isinstance(loc, PageLocator):
        u = doc.unit(loc.page_index)
        if u is None or u.kind not in ("page", "slide"):
            return False
        if loc.region is None:
            return True
        img = u.primary_image()
        return img is not None and loc.region.within(img.width, img.height)
    if isinstance(loc, RecordLocator):
        u = doc.unit(loc.record_index)
        if u is None or u.kind not in ("paragraph", "cell"):
            return False
        return loc.native_record_id is None or loc.native_record_id == unit_native_id(u)
    return False


def unit_native_id(u: Any) -> str | None:
    """A cell's `sheet!A1` id (sheet by its 1-based position), a paragraph's `p<n>`."""
    if u.kind == "cell":
        return f"{u.number}!{u.address}"
    if u.kind == "paragraph":
        return f"p{u.number}"
    return None


def resolve_ref(
    svc: Services, store: CaseStore, case: dict[str, Any], ref: ArtifactRef
) -> ExhibitRead:
    """The exhibit a ref resolves in, or the first failing check's error (module docstring)."""
    if ref.case_id != case["case_id"]:
        raise ApiError(422, "ref_other_case", "The reference belongs to another case.")
    f = next((x for x in case["files"] if x["file_id"] == ref.file_id), None)
    a = next((x for x in artifact_entries(case) if x["file_id"] == ref.file_id), None)
    if f is None and a is None:
        raise ApiError(409, "source_deleted", "The referenced exhibit is no longer in the case.")
    src = snapshot_source(f) if f is not None else artifact_source(a or {})
    if (ref.file_sha256, ref.parse_revision) != (src.file_sha256, src.parse_revision):
        raise ApiError(
            409,
            "revision_incompatible",
            "The reference names another revision of this exhibit (its bytes or reading differ).",
        )
    read = (
        read_message_exhibit(svc, store, case["case_id"], f)
        if f is not None
        else read_artifact_exhibit(store, case["case_id"], a or {})
    )
    state = read.exhibit.state
    if state not in ("readable", "unsupported"):
        raise ApiError(
            409, "source_unavailable", f"The referenced exhibit can't be read ({state})."
        )
    if ref.locator.kind not in read.exhibit.capabilities.locator_kinds:
        raise ApiError(
            422, "locator_unsupported", "This exhibit's reader has no locator of that kind."
        )
    if not _in_range(read, ref):
        raise _not_found()
    return read


# -- routes -----------------------------------------------------------------------------------


@cases_router.get(
    "/{case_id}/manifest",
    response_model=NamedCaseManifest,
    responses=error_responses(400, 404),
    summary="Every exhibit of the case (message or not) in one snapshot, with its file name",
)
def case_manifest(
    case_id: CaseIdPath, response: Response, svc: Svc, store: Store
) -> NamedCaseManifest:
    response.headers["Cache-Control"] = "no-store"
    return build_named_manifest(svc, store, _get(store, case_id))


@cases_router.post(
    "/{case_id}/artifacts/resolve",
    response_model=ArtifactResolveResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Check an artifact reference against this case and its exhibit's current revision",
)
def resolve_artifact(
    case_id: CaseIdPath, body: ArtifactResolveRequest, response: Response, svc: Svc, store: Store
) -> ArtifactResolveResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    read = resolve_ref(svc, store, case, body.ref)
    return ArtifactResolveResponse(
        status="ok", exhibit=read.exhibit, artifact_id=body.ref.artifact_id()
    )


def _declaration_form(raw: str | None) -> Any:
    if raw is None or not raw.strip():
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        raise ApiError(400, "invalid_declaration", "declaration: expected a JSON object.") from None


@cases_router.post(
    "/{case_id}/exhibits",
    status_code=201,
    response_model=ManifestExhibit,
    responses=error_responses(400, 404, 409, 413, 422, 500),
    summary="Add one non-message exhibit (image, device log or unsupported file), kept unchanged",
)
async def add_case_exhibit(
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
    reader: Annotated[
        ReaderName | None,
        Form(
            description="How to read the file. Omitted = from its magic bytes (PNG), else "
            "`unsupported`. A device log needs `device_log_csv` and a declaration."
        ),
    ] = None,
    declaration: Annotated[
        str | None,
        Form(
            max_length=DECLARATION_MAX_CHARS,
            description="device_log_csv: the examiner's declaration as JSON (time and record id "
            "columns, time format, resolution, rounding). Kept with the exhibit.",
        ),
    ] = None,
) -> ManifestExhibit:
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
    chosen = artifact_readers.READERS[reader] if reader else artifact_readers.detect_reader(data)
    try:
        kept = artifact_readers.check_declaration(chosen, _declaration_form(declaration))
        artifact_readers.read(chosen, data, kept)
    except ArtifactReadError as e:
        raise ApiError(422, e.code, e.message) from None
    try:
        entry = store.add_artifact(
            case,
            file_id,
            (file.filename or "")[-255:],
            data,
            chosen.name,
            chosen.artifact_kind,
            artifact_readers.MEDIA_TYPES[chosen.name],
            kept,
        )
    except FileExistsError:
        raise ApiError(
            409, "conflict", "That exhibit label is already used in this case."
        ) from None
    except OSError:
        raise _audit_failed() from None
    return read_artifact_exhibit(store, case_id, entry).exhibit
