"""Mixed-source artifact contracts (review platform RP01).

A case holds message exhibits (chat, email, mapped records: Phase 01) and non-message
exhibits (images, device logs, files no reader supports). Every exhibit is one entry of one
case snapshot (`CaseSnapshot`, unchanged), and anything inside an exhibit is named by an
`ArtifactRef`: the exhibit's exact bytes and reader revision plus a typed `SourceLocator`.

The Phase 01 hashed contracts (`SnapshotSource`, `EvidenceScope`, `AnalysisResult`,
`MessageRef`) are not changed: they are wrapped here. A message exhibit keeps its Phase 01
`parse_revision`, so every existing `MessageRef` and message-only `snapshot_id` is unchanged,
and `MessageRef` <-> `ArtifactRef(locator=MessageLocator)` is lossless both ways.

A ref resolves only in its own case and only against its exact `(file_sha256,
parse_revision)`; another reader version or declaration gives another revision, so old refs
fail instead of being migrated. Nothing here holds message text, record values or pixels:
locators are positions, and regions are polygons on the original pixel grid.
"""

from __future__ import annotations

from typing import Annotated, Literal, Protocol

from pydantic import Field, model_validator

from .evidence import (
    DIGEST_ID_PATTERN,
    EVIDENCE_CASE_ID_PATTERN,
    EVIDENCE_FILE_ID_PATTERN,
    SHA256_PATTERN,
    CaseSnapshot,
    MessageRef,
    SnapshotSource,
    _Frozen,
    digest_id,
)

MANIFEST_SCHEMA_VERSION: Literal["manifest-v1"] = "manifest-v1"
POLYGON_POINTS_MAX = 64
LOCATOR_INDEX_MAX = 10_000_000

ArtifactKind = Literal["message", "record", "image", "document", "video", "audio", "unsupported"]
LocatorKind = Literal["whole", "message", "record", "page", "image", "video_frame", "audio_range"]

# -- locators ---------------------------------------------------------------------------------


class Point(_Frozen):
    """A vertex on the original pixel grid (origin top-left, x right, y down). A vertex may lie
    on the far edge (`x == width`), so a polygon can cover the whole image."""

    x: int = Field(ge=0)
    y: int = Field(ge=0)


class Polygon(_Frozen):
    """A region in original pixels. Its bounds are checked against the exhibit's dimensions
    when a ref resolves (the contract alone does not know them)."""

    points: tuple[Point, ...] = Field(min_length=3, max_length=POLYGON_POINTS_MAX)

    def within(self, width: int, height: int) -> bool:
        return all(p.x <= width and p.y <= height for p in self.points)


class WholeLocator(_Frozen):
    """The exhibit itself (an unsupported file, a file-level note)."""

    kind: Literal["whole"] = "whole"


class MessageLocator(_Frozen):
    """One parsed message: `row_index` is `MessageRef.row_index` (the importer's ordinal)."""

    kind: Literal["message"] = "message"
    row_index: int = Field(ge=0, le=LOCATOR_INDEX_MAX)


class RecordLocator(_Frozen):
    """One record of a record-reading exhibit (a device log). `record_index` (the reader's
    0-based ordinal) is the identity; the other fields are what the source says about the
    record and must match it when the ref resolves."""

    kind: Literal["record"] = "record"
    record_index: int = Field(ge=0, le=LOCATOR_INDEX_MAX)
    source_line: int | None = Field(default=None, ge=1, le=LOCATOR_INDEX_MAX)
    """1-based line in the original bytes where the record starts (line formats)."""
    native_record_id: str | None = Field(default=None, max_length=300)
    native_time: str | None = Field(default=None, max_length=64)
    """The native time cell exactly as written (never converted)."""


class PageLocator(_Frozen):
    kind: Literal["page"] = "page"
    page_index: int = Field(ge=0, le=LOCATOR_INDEX_MAX)
    region: Polygon | None = None


class ImageLocator(_Frozen):
    """An image, or a region of it (`region=None`: the whole image)."""

    kind: Literal["image"] = "image"
    region: Polygon | None = None


class VideoFrameLocator(_Frozen):
    """One frame by its presentation timestamp in its stream's time base."""

    kind: Literal["video_frame"] = "video_frame"
    stream_index: int = Field(ge=0, le=99)
    pts: int
    time_base_num: int = Field(gt=0)
    time_base_den: int = Field(gt=0)
    region: Polygon | None = None


class AudioRangeLocator(_Frozen):
    """A half-open sample range `[sample_start, sample_end)` of one stream."""

    kind: Literal["audio_range"] = "audio_range"
    stream_index: int = Field(ge=0, le=99)
    sample_start: int = Field(ge=0)
    sample_end: int
    sample_rate: int = Field(gt=0)

    @model_validator(mode="after")
    def _range(self) -> AudioRangeLocator:
        if self.sample_start >= self.sample_end:
            raise ValueError("sample_start must be before sample_end")
        return self


SourceLocator = Annotated[
    WholeLocator
    | MessageLocator
    | RecordLocator
    | PageLocator
    | ImageLocator
    | VideoFrameLocator
    | AudioRangeLocator,
    Field(discriminator="kind"),
]


class DerivativeRef(_Frozen):
    """A derivative of the original (OCR text, transcript, preview, redaction). A ref with a
    derivative names a position inside the derivative, never inside the original."""

    derivative_id: str = Field(pattern=DIGEST_ID_PATTERN)
    kind: Literal["text_ocr", "text_transcript", "preview", "redacted"]
    derivative_sha256: str = Field(pattern=SHA256_PATTERN)


class DeviceRecordRefLike(Protocol):
    """The BT01 `DeviceRecordRef` shape (case, exhibit, revision, ordinal, source row, native
    id, native time as written), mapped losslessly to a `RecordLocator`."""

    @property
    def case_id(self) -> str: ...
    @property
    def file_id(self) -> str: ...
    @property
    def file_sha256(self) -> str: ...
    @property
    def parse_revision(self) -> str: ...
    @property
    def record_index(self) -> int: ...
    @property
    def source_row(self) -> int: ...
    @property
    def native_record_id(self) -> str | None: ...
    @property
    def native_time(self) -> str: ...


class ArtifactRef(_Frozen):
    """One artifact of one exact exhibit revision in one case."""

    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    file_sha256: str = Field(pattern=SHA256_PATTERN)
    parse_revision: str = Field(pattern=DIGEST_ID_PATTERN)
    """The reader's content revision (same meaning as `MessageRef.parse_revision`)."""
    locator: SourceLocator
    derivative: DerivativeRef | None = None

    def artifact_id(self) -> str:
        return digest_id(self.model_dump(mode="json"))

    @classmethod
    def from_message_ref(cls, r: MessageRef) -> ArtifactRef:
        return cls(
            case_id=r.case_id,
            file_id=r.file_id,
            file_sha256=r.file_sha256,
            parse_revision=r.parse_revision,
            locator=MessageLocator(row_index=r.row_index),
        )

    def as_message_ref(self) -> MessageRef | None:
        """The Phase 01 ref, for a message locator on the original only."""
        if not isinstance(self.locator, MessageLocator) or self.derivative is not None:
            return None
        return MessageRef(
            case_id=self.case_id,
            file_id=self.file_id,
            file_sha256=self.file_sha256,
            parse_revision=self.parse_revision,
            row_index=self.locator.row_index,
        )

    @classmethod
    def from_device_record_ref(cls, r: DeviceRecordRefLike) -> ArtifactRef:
        return cls(
            case_id=r.case_id,
            file_id=r.file_id,
            file_sha256=r.file_sha256,
            parse_revision=r.parse_revision,
            locator=RecordLocator(
                record_index=r.record_index,
                source_line=r.source_row,
                native_record_id=r.native_record_id,
                native_time=r.native_time,
            ),
        )

    def device_record_fields(self) -> dict[str, object] | None:
        """The fields of a BT01 `DeviceRecordRef` (validate them with that model), for a record
        locator on the original that carries its source line and native time."""
        loc = self.locator
        if (
            not isinstance(loc, RecordLocator)
            or self.derivative is not None
            or loc.source_line is None
            or loc.native_time is None
        ):
            return None
        return {
            "case_id": self.case_id,
            "file_id": self.file_id,
            "file_sha256": self.file_sha256,
            "parse_revision": self.parse_revision,
            "record_index": loc.record_index,
            "source_row": loc.source_line,
            "native_record_id": loc.native_record_id,
            "native_time": loc.native_time,
        }

    def locator_key(self) -> str:
        """The locator's URL form (`m7`, `r12`, `p3`, `i`, `w`, `v0.9000`, `a0.0-48000`).
        Regions are never put in a URL: they are resolved from stored anchors."""
        loc = self.locator
        if isinstance(loc, MessageLocator):
            return f"m{loc.row_index}"
        if isinstance(loc, RecordLocator):
            return f"r{loc.record_index}"
        if isinstance(loc, PageLocator):
            return f"p{loc.page_index}"
        if isinstance(loc, ImageLocator):
            return "i"
        if isinstance(loc, VideoFrameLocator):
            return f"v{loc.stream_index}.{loc.pts}"
        if isinstance(loc, AudioRangeLocator):
            return f"a{loc.stream_index}.{loc.sample_start}-{loc.sample_end}"
        return "w"


# -- capabilities and the manifest ------------------------------------------------------------

FieldStatus = Literal["provided", "absent_in_source", "unsupported_by_reader", "unknown"]
"""`provided`: the reader reads it and the exhibit has it; `absent_in_source`: the reader
reads it but this exhibit has none; `unsupported_by_reader`: the reader can't read it;
`unknown`: not established (e.g. the exhibit could not be read)."""
FieldName = Literal[
    "time",
    "account",
    "conversation",
    "native_id",
    "reply",
    "text",
    "dimensions",
    "location",
    "pages",
    "streams",
]


class FieldCapability(_Frozen):
    name: FieldName
    status: FieldStatus


class ReaderCapabilities(_Frozen):
    reader: str = Field(min_length=1, max_length=64)
    reader_version: str = Field(min_length=1, max_length=40)
    locator_kinds: tuple[LocatorKind, ...] = Field(min_length=1)
    fields: tuple[FieldCapability, ...]


ExhibitState = Literal[
    "readable",
    "unsupported",
    "source_missing",
    "source_inaccessible",
    "source_changed",
    "source_unreadable",
]


class ImageDimensions(_Frozen):
    width: int = Field(gt=0)
    height: int = Field(gt=0)


class ManifestExhibit(_Frozen):
    """One exhibit as the manifest reads it. `source` is the exhibit's snapshot entry
    (`importer` = the reader name); `n_artifacts` is None unless the exhibit is readable."""

    source: SnapshotSource
    artifact_kind: ArtifactKind
    media_type: str | None = Field(default=None, max_length=100)
    n_bytes: int = Field(ge=0)
    state: ExhibitState
    capabilities: ReaderCapabilities
    n_artifacts: int | None = Field(default=None, ge=0)
    dimensions: ImageDimensions | None = None
    """Images only: the original pixel grid that regions are drawn on."""
    native_namespace: str = Field(min_length=1, max_length=80)
    """`exhibit:E7`: native ids are only meaningful inside their exhibit (Phase 01 rule)."""

    @model_validator(mode="after")
    def _check(self) -> ManifestExhibit:
        if (self.state == "readable") != (self.n_artifacts is not None):
            raise ValueError("only a readable exhibit counts its artifacts")
        return self


class CaseManifest(_Frozen):
    """Every exhibit of one case, message or not, in one snapshot."""

    schema_version: Literal["manifest-v1"] = MANIFEST_SCHEMA_VERSION
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    snapshot: CaseSnapshot
    exhibits: tuple[ManifestExhibit, ...]

    @model_validator(mode="after")
    def _check(self) -> CaseManifest:
        if self.snapshot.case_id != self.case_id:
            raise ValueError("the snapshot belongs to another case")
        if tuple(x.source for x in self.exhibits) != self.snapshot.sources:
            raise ValueError("the exhibits must be the snapshot's sources, in order")
        return self


ResolveStatus = Literal[
    "ok",
    "ref_other_case",
    "source_deleted",
    "revision_incompatible",
    "source_unavailable",
    "locator_unsupported",
    "locator_out_of_range",
]
"""The resolve outcomes, in check order. `locator_out_of_range` is reported over HTTP as 404
`ref_not_found` (the Phase 01 message-view code)."""


# -- review anchors (consumed by RP05, RP09, RP10) --------------------------------------------


class TextSpan(_Frozen):
    """A half-open UTF-16 range of one audited message view, bound to that view's hash."""

    view_sha256: str = Field(pattern=SHA256_PATTERN)
    start: int = Field(ge=0)
    end: int = Field(gt=0)

    @model_validator(mode="after")
    def _range(self) -> TextSpan:
        if self.start >= self.end:
            raise ValueError("start must be before end")
        return self


class ReviewAnchor(_Frozen):
    """Where an examiner note or bookmark points: an artifact (a region or page through its
    locator) and, for a message, optionally a span of its viewed text."""

    ref: ArtifactRef
    span: TextSpan | None = None

    @model_validator(mode="after")
    def _check(self) -> ReviewAnchor:
        if self.span is not None and not isinstance(self.ref.locator, MessageLocator):
            raise ValueError("a text span anchors a message only")
        return self
