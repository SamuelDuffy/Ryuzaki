"""Readers for non-message exhibits (review platform RP01): read-only, metadata only.

Each reader has a name, a version and a probe. Its content revision (`parse_revision`) is the
digest of reader, reader version, declaration digest and `ARTIFACT_PROJECTION_REVISION`, the
same recipe as `projection.parse_revision`: other bytes, another reader version or another
declaration give another revision, so refs to the old one stop resolving.

- `image_png` (version 2): the PNG signature and IHDR chunk (width, height, CRC), stdlib only,
  and the `eXIf` metadata through the one image-metadata reader (`ingest.image_metadata`):
  the `time` field is the EXIF capture time, the `location` field the GPS IFD, each
  `provided`, `absent_in_source` or (present but unreadable) `unknown`. No pixel is decoded.
  A ref names the image or a polygon on its original pixel grid.
- `device_log_csv`: a device-log CSV read with the examiner's declaration (which header
  columns hold the native time and record id, how the time is written). Each record keeps its
  ordinal, the line where it starts and its native time and id exactly as written; nothing is
  converted to UTC. The reading is BT01's `read_device_log` (`ingest.device_records`).
- `mp4_timing` (BT02, experimental): an MP4 container's boxes, read-only (`ingest.mp4_timing`);
  no frame is decoded. A ref names the exhibit or one frame of a video stream by its PTS in that
  stream's time base, and only frames of an `available` timing map resolve. An optional
  declaration names the exhibit it is a transcode of (examiner-declared link).
- `audio_wav` (BT03): a RIFF/WAVE file's chunks, read-only (`ingest.wav_audio`): codec, sample
  rate, channels, bit depth. A ref names the exhibit or a half-open sample range of stream 0
  at the file's own sample rate, inside the frames of a decoded (PCM or float) recording.
- `location_csv` (RP08): a location-point CSV with a fixed header (`ingest.location_records`).
  Each record is a point with its coordinates, accuracy, source, datum and time as written.
  Location points are records with the `location` field, not a locator kind.
- `image_jpeg`, `image_webp`, `image_tiff`, `image_heic` (FF02, version 1): the container header
  through `ingest.image_formats` (stored grid, codec, orientation, TIFF pages), stdlib only, and
  the EXIF through the same image-metadata reader as PNG (`read_exif`). No pixel is decoded. A
  ref names the image, a polygon on its original (stored, unturned) grid, or (TIFF) one page by
  its 0-based index in IFD order. A BigTIFF is kept as `unsupported`.
- `unsupported`: any other file. Only the whole exhibit can be named; its hash and size are
  kept.

Nothing a reader reads is logged or put in an error: codes are fixed text.
"""

from __future__ import annotations

import struct
import zlib
from collections import Counter
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import ValidationError

from ..schemas.artifacts import (
    ArtifactKind,
    FieldCapability,
    FieldName,
    FieldStatus,
    ImageDimensions,
    LocatorKind,
    ReaderCapabilities,
)
from ..schemas.clocks import DeviceLogDeclaration, NativeTimeStatus
from ..schemas.evidence import digest_id
from ..schemas.image_formats import ImageFormatFacts, ImagePage, OrientationSource
from ..schemas.video_timing import VideoLinkDeclaration
from .device_records import DeviceLogError, read_device_log
from .image_formats import (
    ImageFormat,
    ImageHeader,
    ImageHeaderError,
    read_header,
    sniff,
)
from .image_metadata import (
    IMAGE_METADATA_VERSION,
    ImageMetadata,
    ReadStatus,
    TimeReading,
    read_exif,
    read_image_metadata,
)
from .image_metadata import PNG_SIGNATURE as PNG_SIGNATURE
from .location_records import LocationReadError, read_location_csv
from .mp4_timing import MP4_TIMING_VERSION, Mp4Error, is_mp4_video, read_timing
from .wav_audio import WAV_READER_VERSION, WavError, is_wav, read_wav

ARTIFACT_PROJECTION_REVISION = "1"
"""Bump when what a reader derives from the same bytes changes (ordinals, locators)."""
PNG_MAX_SIDE = 1 << 31

ReaderName = Literal[
    "image_png",
    "image_jpeg",
    "image_webp",
    "image_tiff",
    "image_heic",
    "device_log_csv",
    "location_csv",
    "mp4_timing",
    "audio_wav",
    "unsupported",
]
IMAGE_FORMAT_READERS: dict[str, ImageFormat] = {
    "image_jpeg": "jpeg",
    "image_webp": "webp",
    "image_tiff": "tiff",
    "image_heic": "heic",
}
"""FF02: the header-read image readers and the format each one reads."""
IMAGE_READER_VERSION = "1"


class ArtifactReadError(ValueError):
    """The bytes can't be read with this reader (and declaration). `code` is fixed text."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# -- read results -----------------------------------------------------------------------------


@dataclass(frozen=True)
class RecordEntry:
    """One record's locator facts. The label cell is content and is not kept here."""

    record_index: int
    source_line: int
    native_record_id: str | None
    native_time: str
    time_status: NativeTimeStatus
    has_location: bool = False
    """The record states a readable coordinate (location records only)."""


@dataclass(frozen=True)
class ArtifactRead:
    n_artifacts: int
    fields: tuple[FieldCapability, ...]
    dimensions: ImageDimensions | None = None
    records: tuple[RecordEntry, ...] = ()
    frames: frozenset[tuple[int, int, int, int]] = frozenset()
    """mp4_timing: (stream_index, pts, time_base_num, time_base_den) a frame locator can name."""
    image: ImageMetadata | None = None
    """An image's own metadata (time, location), as the field table states it."""
    audio: tuple[int, int, int] | None = None
    """audio_wav: (stream_index, sample_rate, n_frames) an audio range locator can name inside;
    None when the samples are not decoded (no range resolves)."""
    header: ImageHeader | None = None
    """FF02 image readers: the container header (grid, codec, pages, declared orientation)."""


@dataclass(frozen=True)
class Reader:
    name: ReaderName
    version: str
    artifact_kind: ArtifactKind
    locator_kinds: tuple[LocatorKind, ...]
    needs_declaration: bool

    def capabilities(self, fields: tuple[FieldCapability, ...]) -> ReaderCapabilities:
        return ReaderCapabilities(
            reader=self.name,
            reader_version=self.version,
            locator_kinds=self.locator_kinds,
            fields=fields,
        )


READERS: dict[ReaderName, Reader] = {
    "image_png": Reader("image_png", IMAGE_METADATA_VERSION, "image", ("whole", "image"), False),
    "image_jpeg": Reader("image_jpeg", IMAGE_READER_VERSION, "image", ("whole", "image"), False),
    "image_webp": Reader("image_webp", IMAGE_READER_VERSION, "image", ("whole", "image"), False),
    "image_tiff": Reader(
        "image_tiff", IMAGE_READER_VERSION, "image", ("whole", "image", "page"), False
    ),
    "image_heic": Reader("image_heic", IMAGE_READER_VERSION, "image", ("whole", "image"), False),
    "device_log_csv": Reader("device_log_csv", "1", "record", ("whole", "record"), True),
    "mp4_timing": Reader(
        "mp4_timing", MP4_TIMING_VERSION, "video", ("whole", "video_frame"), False
    ),
    "location_csv": Reader("location_csv", "1", "record", ("whole", "record"), False),
    "audio_wav": Reader("audio_wav", WAV_READER_VERSION, "audio", ("whole", "audio_range"), False),
    "unsupported": Reader("unsupported", "1", "unsupported", ("whole",), False),
}
MEDIA_TYPES: dict[ReaderName, str | None] = {
    "image_png": "image/png",
    "image_jpeg": "image/jpeg",
    "image_webp": "image/webp",
    "image_tiff": "image/tiff",
    "image_heic": "image/heic",
    "device_log_csv": "text/csv",
    "mp4_timing": "video/mp4",
    "location_csv": "text/csv",
    "audio_wav": "audio/wav",
    "unsupported": None,
}

_ALL_FIELDS: tuple[FieldName, ...] = (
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
)


def field_table(**known: FieldStatus) -> tuple[FieldCapability, ...]:
    """Every field, `unsupported_by_reader` unless given."""
    return tuple(
        FieldCapability(name=n, status=known.get(n, "unsupported_by_reader")) for n in _ALL_FIELDS
    )


def unknown_fields(reader: Reader) -> tuple[FieldCapability, ...]:
    """The fields of an exhibit that could not be read: what the reader can read is unknown."""
    readable = {f.name for f in _static_fields(reader) if f.status != "unsupported_by_reader"}
    known: dict[str, FieldStatus] = {n: "unknown" for n in readable}
    return field_table(**known)


def _static_fields(reader: Reader) -> tuple[FieldCapability, ...]:
    if reader.name == "image_png":
        return field_table(dimensions="provided", time="unknown", location="unknown")
    if reader.name == "image_tiff":
        return field_table(
            dimensions="provided", time="unknown", location="unknown", pages="provided"
        )
    if reader.name in IMAGE_FORMAT_READERS:
        return field_table(dimensions="provided", time="unknown", location="unknown")
    if reader.name == "device_log_csv":
        return field_table(time="unknown", native_id="unknown")
    if reader.name in ("mp4_timing", "audio_wav"):
        return field_table(streams="provided")
    if reader.name == "location_csv":
        return field_table(time="unknown", native_id="unknown", location="unknown")
    return field_table()


def parse_revision(reader: Reader, declaration_sha256: str | None) -> str:
    return digest_id(
        {
            "reader": reader.name,
            "reader_version": reader.version,
            "declaration_sha256": declaration_sha256,
            "artifact_projection_revision": ARTIFACT_PROJECTION_REVISION,
        }
    )


def detect_reader(data: bytes) -> Reader:
    """The reader a file gets with no reader named: magic bytes only (never the filename).
    A device log needs a declaration, so it is never detected."""
    if data.startswith(PNG_SIGNATURE):
        return READERS["image_png"]
    fmt = sniff(data)
    if fmt is not None:
        try:
            read_header(fmt, data)
        except ImageHeaderError as e:
            if e.code == "bigtiff_unsupported":
                return READERS["unsupported"]
        return READERS[f"image_{fmt}"]  # type: ignore[index]
    if is_wav(data):
        return READERS["audio_wav"]
    return READERS["mp4_timing" if is_mp4_video(data) else "unsupported"]


def check_declaration(reader: Reader, declaration: Any) -> dict[str, Any] | None:
    """The declaration as kept (canonical model dump), or ArtifactReadError."""
    if reader.name == "mp4_timing":
        if declaration is None:
            return None
        try:
            return VideoLinkDeclaration.model_validate(declaration).model_dump(mode="json")
        except ValidationError:
            raise ArtifactReadError(
                "invalid_declaration", "The declaration is not a valid video link declaration."
            ) from None
    if not reader.needs_declaration:
        if declaration is not None:
            raise ArtifactReadError(
                "declaration_not_applicable", "This reader does not take a declaration."
            )
        return None
    if declaration is None:
        raise ArtifactReadError("declaration_required", "This reader needs a declaration.")
    try:
        return DeviceLogDeclaration.model_validate(declaration).model_dump(mode="json")
    except ValidationError:
        raise ArtifactReadError(
            "invalid_declaration", "The declaration is not a valid device-log declaration."
        ) from None


def read(reader: Reader, data: bytes, declaration: dict[str, Any] | None) -> ArtifactRead:
    if reader.name == "image_png":
        dims = png_dimensions(data)
        meta = read_image_metadata(data)
        fields = field_table(
            dimensions="provided", time=meta.time.field, location=meta.location_field
        )
        return ArtifactRead(1, fields, dimensions=dims, image=meta)
    if reader.name in IMAGE_FORMAT_READERS:
        return read_image(reader, data)
    if reader.name == "location_csv":
        records = read_location_records(data)
        return ArtifactRead(len(records), _location_fields(records), records=records)
    if reader.name == "device_log_csv":
        decl = DeviceLogDeclaration.model_validate(declaration)
        records = read_device_records(data, decl)
        return ArtifactRead(len(records), _record_fields(records, decl), records=records)
    if reader.name == "mp4_timing":
        try:
            timing = read_timing(data)
        except Mp4Error as e:
            raise ArtifactReadError(e.code, e.message) from None
        if not timing.video():
            raise ArtifactReadError("unusable_content", "The MP4 file has no video track.")
        return ArtifactRead(1, _static_fields(reader), frames=timing.locatable_frames())
    if reader.name == "audio_wav":
        try:
            fmt = read_wav(data).format
        except WavError as e:
            raise ArtifactReadError(e.code, e.message) from None
        audio = (
            (fmt.stream_index, fmt.sample_rate, fmt.n_frames)
            if fmt.waveform == "available" and fmt.n_frames
            else None
        )
        return ArtifactRead(1, _static_fields(reader), audio=audio)
    return ArtifactRead(1, _static_fields(reader))


# -- image_png --------------------------------------------------------------------------------


def png_dimensions(data: bytes) -> ImageDimensions:
    """Width and height from the IHDR chunk, which must be the first chunk and pass its CRC."""
    if not data.startswith(PNG_SIGNATURE) or len(data) < 33:
        raise ArtifactReadError("unusable_content", "The file is not a PNG image.")
    length, ctype = struct.unpack(">I4s", data[8:16])
    body = data[16:29]
    (crc,) = struct.unpack(">I", data[29:33])
    if length != 13 or ctype != b"IHDR" or zlib.crc32(ctype + body) != crc:
        raise ArtifactReadError("unusable_content", "The PNG header chunk is not valid.")
    width, height = struct.unpack(">II", body[:8])
    if not (0 < width < PNG_MAX_SIDE and 0 < height < PNG_MAX_SIDE):
        raise ArtifactReadError("unusable_content", "The PNG dimensions are not valid.")
    return ImageDimensions(width=width, height=height)


# -- image_jpeg, image_webp, image_tiff, image_heic (FF02) ------------------------------------

NO_EXIF = ImageMetadata(TimeReading("absent"), None)


def image_header(fmt: ImageFormat, data: bytes) -> ImageHeader:
    """The header of an image of format `fmt` (ArtifactReadError when it does not read)."""
    if sniff(data) != fmt:
        raise ArtifactReadError("unusable_content", f"The file is not a {fmt.upper()} image.")
    try:
        return read_header(fmt, data)
    except ImageHeaderError as e:
        raise ArtifactReadError(
            "unusable_content" if e.code == "corrupt" else e.code,
            "The image header is not valid or not supported.",
        ) from None


def read_image(reader: Reader, data: bytes) -> ArtifactRead:
    header = image_header(IMAGE_FORMAT_READERS[reader.name], data)
    meta = NO_EXIF if header.exif is None else read_exif(header.exif)
    fields = field_table(
        dimensions="provided",
        time=meta.time.field,
        location=meta.location_field,
        pages="provided" if header.format == "tiff" else "unsupported_by_reader",
    )
    dims = ImageDimensions(width=header.width, height=header.height)
    return ArtifactRead(1, fields, dimensions=dims, image=meta, header=header)


# -- device_log_csv ---------------------------------------------------------------------------

_PLACEHOLDER = {
    "case_id": "0" * 32,
    "file_id": "E1",
    "file_sha256": "0" * 64,
    "parse_revision": "0" * 32,
}
"""`read_device_log` builds BT01 refs; the reader keeps only their positions (the caller binds
case, exhibit and revision through `ArtifactRef`), so its identity fields are placeholders."""


def read_device_records(data: bytes, decl: DeviceLogDeclaration) -> tuple[RecordEntry, ...]:
    """Every record of a device-log CSV in file order (BT01's `read_device_log`): ordinal, the
    1-based line where it starts, native id and native time as written, time status."""
    try:
        log = read_device_log(data, decl, **_PLACEHOLDER)
    except DeviceLogError as e:
        raise ArtifactReadError(e.code, e.message) from None
    except ValidationError:
        raise ArtifactReadError("unusable_content", "A record could not be read.") from None
    return tuple(
        RecordEntry(
            r.ref.record_index,
            r.ref.source_row,
            r.ref.native_record_id,
            r.ref.native_time,
            r.native_time_status,
        )
        for r in log.records
    )


def duplicate_native_ids(records: tuple[RecordEntry, ...]) -> int:
    """How many records share their native id with another record of the exhibit."""
    n = Counter(r.native_record_id for r in records if r.native_record_id is not None)
    return sum(c for c in n.values() if c > 1)


def _record_fields(
    records: tuple[RecordEntry, ...], decl: DeviceLogDeclaration
) -> tuple[FieldCapability, ...]:
    any_time = any(r.time_status != "absent" for r in records)
    any_id = any(r.native_record_id is not None for r in records)
    return field_table(
        time="provided" if any_time else "absent_in_source",
        native_id="unknown"
        if decl.record_id_column is None
        else "provided"
        if any_id
        else "absent_in_source",
    )


# -- location_csv -----------------------------------------------------------------------------

_LOCATION_TIME: dict[str, NativeTimeStatus] = {
    "explicit_offset": "read",
    "no_offset": "read",
    "utc_by_format": "read",
    "absent": "absent",
    "unreadable": "unreadable",
}


def read_location_records(data: bytes) -> tuple[RecordEntry, ...]:
    """Every point of a location CSV as a record: ordinal, start line, point id and time as
    written, whether the time is readable and whether a coordinate is."""
    try:
        points = read_location_csv(data)
    except LocationReadError as e:
        raise ArtifactReadError(e.code, e.message) from None
    return tuple(
        RecordEntry(
            p.record_index,
            p.source_line,
            p.native_record_id,
            p.reading.time_written or "",
            _LOCATION_TIME[p.reading.time_status],
            p.reading.coordinate_status == "read",
        )
        for p in points
    )


def _location_fields(records: tuple[RecordEntry, ...]) -> tuple[FieldCapability, ...]:
    def seen(found: bool) -> FieldStatus:
        return "provided" if found else "absent_in_source"

    return field_table(
        time=seen(any(r.time_status != "absent" for r in records)),
        native_id=seen(any(r.native_record_id is not None for r in records)),
        location=seen(any(r.has_location for r in records)),
    )


# -- image facts (FF02) -----------------------------------------------------------------------


def image_facts(
    reader: str, header: ImageHeader | None, meta: ImageMetadata | None
) -> ImageFormatFacts | None:
    """What an image reader read from the header: format, codec, declared orientation, pages.
    A HEIC's orientation is its HEIF transform; every other format's is the EXIF tag."""
    if reader == "image_png":
        m = meta or NO_EXIF
        return ImageFormatFacts(
            format="png",
            codec="deflate",
            orientation=m.orientation,
            orientation_status=m.orientation_status,
            orientation_source="exif" if m.orientation_status != "absent" else None,
            n_pages=1,
        )
    if header is None or reader not in IMAGE_FORMAT_READERS:
        return None
    orientation: int | None
    status: ReadStatus
    source: OrientationSource | None
    if header.format == "heic":
        orientation, status, source = header.heif_orientation, "read", "heif_transform"
    else:
        m = meta or NO_EXIF
        orientation, status = m.orientation, m.orientation_status
        source = "exif" if status != "absent" else None
    pages = (
        tuple(
            ImagePage(
                page_index=i,
                width=p.width,
                height=p.height,
                codec=p.codec,
                reduced_resolution=p.reduced_resolution,
            )
            for i, p in enumerate(header.pages)
        )
        if header.format == "tiff"
        else ()
    )
    return ImageFormatFacts(
        format=header.format,
        codec=header.codec,
        orientation=orientation,
        orientation_status=status,
        orientation_source=source,
        animated=header.animated,
        n_pages=len(header.pages),
        pages=pages,
    )
