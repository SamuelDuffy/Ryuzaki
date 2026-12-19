"""File triage (lane file-triage): content type by signature, claimed type, known-file hash sets.

Two deterministic checks over bytes that are already in the case:

- **Type check.** `detect_type` names a file's type from its content only: a fixed table of
  byte signatures (magic numbers at fixed offsets), refined for ZIP containers by their member
  names (Office Open XML), else "plain text" when the whole file is UTF-8 with no control
  characters, else nothing. The filename is never read. `check_type` compares that detection
  with what the file claims: its filename extension and, for an attachment, the media type the
  source declares. A claim the table does not know (`.bin`, `application/octet-stream`) is
  listed but not judged; content no signature identifies is `undetermined`, never a mismatch.
  The detector is versioned (`FILE_TYPE_DETECTOR_VERSION`): any change to the table bumps it.
- **Hash sets.** `parse_hash_set` reads a known-file hash set the examiner imports: a CSV with
  a header row holding a SHA-256 column (`sha256` or NSRL-style `SHA-256`) and optionally a
  file-name column (`file_name`, `FileName` or `name`). Other columns are ignored; `#` lines
  and blank lines are skipped. Every SHA-256 must be 64 hex digits, or the whole file is
  refused (the line number is given, never the value). Matching is by SHA-256 only, locally.

Nothing here reads a network, logs or echoes file content.
"""

from __future__ import annotations

import csv
import io
import re
import struct
import zipfile
from dataclasses import dataclass
from typing import Literal

FILE_TYPE_DETECTOR = "ryuzaki-signatures"
FILE_TYPE_DETECTOR_VERSION = "1"
HASH_SET_FORMAT = "ryuzaki-hashset-csv-v1"
HASH_SET_MAX_ENTRIES = 100_000
HASH_SET_NAME_MAX = 300

DetectionMethod = Literal["signature", "utf8_text", "none"]

# -- media types ------------------------------------------------------------------------------

PNG, JPEG, GIF, BMP, TIFF, WEBP = (
    "image/png",
    "image/jpeg",
    "image/gif",
    "image/bmp",
    "image/tiff",
    "image/webp",
)
HEIC, AVIF = "image/heic", "image/avif"
PDF, ZIP, GZIP, SEVEN_Z, RAR = (
    "application/pdf",
    "application/zip",
    "application/gzip",
    "application/x-7z-compressed",
    "application/vnd.rar",
)
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
OLE2 = "application/x-ole-storage"
SQLITE, ELF, PE = (
    "application/vnd.sqlite3",
    "application/x-elf",
    "application/vnd.microsoft.portable-executable",
)
MP3, OGG, FLAC, WAV, AVI = "audio/mpeg", "audio/ogg", "audio/flac", "audio/wav", "video/x-msvideo"
MP4, MOV, M4A = "video/mp4", "video/quicktime", "audio/mp4"
TEXT = "text/plain"

LABELS: dict[str, str] = {
    PNG: "PNG image",
    JPEG: "JPEG image",
    GIF: "GIF image",
    BMP: "BMP image",
    TIFF: "TIFF image",
    WEBP: "WebP image",
    HEIC: "HEIF/HEIC image",
    AVIF: "AVIF image",
    PDF: "PDF document",
    ZIP: "ZIP archive",
    GZIP: "gzip archive",
    SEVEN_Z: "7-Zip archive",
    RAR: "RAR archive",
    DOCX: "Word document (OOXML)",
    XLSX: "Excel workbook (OOXML)",
    PPTX: "PowerPoint deck (OOXML)",
    OLE2: "OLE2 compound file (legacy Office)",
    SQLITE: "SQLite database",
    ELF: "ELF executable",
    PE: "Windows executable (PE)",
    MP3: "MP3 audio (ID3)",
    OGG: "Ogg container",
    FLAC: "FLAC audio",
    WAV: "WAV audio",
    AVI: "AVI video",
    MP4: "MP4 video",
    MOV: "QuickTime video",
    M4A: "MPEG-4 audio",
    TEXT: "Plain text (UTF-8)",
}

_TEXT_EXT = [
    "txt",
    "csv",
    "tsv",
    "json",
    "jsonl",
    "ndjson",
    "xml",
    "html",
    "htm",
    "md",
    "log",
    "eml",
    "mbox",
    "mbx",
    "vcf",
    "ics",
    "srt",
    "yaml",
    "yml",
]
_MOVIES = frozenset({MP4, MOV})
EXTENSION_TYPES: dict[str, frozenset[str]] = {
    **{e: frozenset({PNG}) for e in ("png",)},
    **{e: frozenset({JPEG}) for e in ("jpg", "jpeg", "jpe", "jfif")},
    "gif": frozenset({GIF}),
    "bmp": frozenset({BMP}),
    **{e: frozenset({TIFF}) for e in ("tif", "tiff")},
    "webp": frozenset({WEBP}),
    **{e: frozenset({HEIC}) for e in ("heic", "heif")},
    "avif": frozenset({AVIF}),
    "pdf": frozenset({PDF}),
    "zip": frozenset({ZIP, DOCX, XLSX, PPTX}),
    **{e: frozenset({GZIP}) for e in ("gz", "tgz")},
    "7z": frozenset({SEVEN_Z}),
    "rar": frozenset({RAR}),
    "docx": frozenset({DOCX}),
    "xlsx": frozenset({XLSX}),
    "pptx": frozenset({PPTX}),
    **{e: frozenset({OLE2}) for e in ("doc", "xls", "ppt", "msg")},
    **{e: frozenset({SQLITE}) for e in ("sqlite", "sqlite3", "db")},
    **{e: frozenset({PE}) for e in ("exe", "dll")},
    "mp3": frozenset({MP3}),
    **{e: frozenset({OGG}) for e in ("ogg", "oga", "ogv", "opus")},
    "flac": frozenset({FLAC}),
    "wav": frozenset({WAV}),
    "avi": frozenset({AVI}),
    **{e: _MOVIES for e in ("mp4", "m4v", "mov")},
    "m4a": frozenset({M4A, MP4}),
    **{e: frozenset({TEXT}) for e in _TEXT_EXT},
}
"""Extension (lowercase, no dot) -> the detected media types consistent with it."""

_ALIASES = {
    "image/jpg": JPEG,
    "image/pjpeg": JPEG,
    "audio/mp3": MP3,
    "audio/x-wav": WAV,
    "audio/wave": WAV,
    "application/x-zip-compressed": ZIP,
    "application/x-pdf": PDF,
    "application/x-gzip": GZIP,
    "application/x-rar-compressed": RAR,
    "application/x-sqlite3": SQLITE,
    "image/heif": HEIC,
    "application/msword": OLE2,
    "application/vnd.ms-excel": OLE2,
    "application/vnd.ms-powerpoint": OLE2,
    "application/vnd.ms-outlook": OLE2,
}
_TEXTUAL = frozenset(
    {
        "application/json",
        "application/xml",
        "application/x-ndjson",
        "application/mbox",
        "message/rfc822",
        "application/x-yaml",
    }
)
_GENERIC = frozenset({"application/octet-stream", "binary/octet-stream", "application/unknown"})


@dataclass(frozen=True)
class Detection:
    """What the content says, by `method`: a signature (with its id), UTF-8 text, or nothing."""

    method: DetectionMethod
    media_type: str | None = None
    signature: str | None = None

    @property
    def label(self) -> str | None:
        return LABELS.get(self.media_type) if self.media_type else None


def _zip_kind(data: bytes) -> str:
    """A ZIP container refined by its member names (Office Open XML), else plain ZIP."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()
    except (zipfile.BadZipFile, OSError, ValueError, EOFError):
        return ZIP
    if "[Content_Types].xml" in names:
        for prefix, kind in (("word/", DOCX), ("xl/", XLSX), ("ppt/", PPTX)):
            if any(n.startswith(prefix) for n in names):
                return kind
    return ZIP


def _ftyp(brand: bytes) -> str:
    if brand == b"qt  ":
        return MOV
    if brand in (b"M4A ", b"M4B "):
        return M4A
    if brand in (b"heic", b"heix", b"heim", b"heis", b"mif1", b"msf1"):
        return HEIC
    if brand == b"avif":
        return AVIF
    return MP4


def _pe(data: bytes) -> bool:
    if len(data) < 0x40:
        return False
    (off,) = struct.unpack_from("<I", data, 0x3C)
    return off + 4 <= len(data) and data[off : off + 4] == b"PE\x00\x00"


_CONTROL = re.compile(rb"[\x00-\x08\x0b\x0e-\x1f\x7f]")


def _utf8_text(data: bytes) -> bool:
    body = data.removeprefix(b"\xef\xbb\xbf")
    if not body or _CONTROL.search(body):
        return False
    try:
        body.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


_RIFF = {b"WEBP": (WEBP, "riff_webp"), b"WAVE": (WAV, "riff_wave"), b"AVI ": (AVI, "riff_avi")}

_PREFIXES: tuple[tuple[tuple[bytes, ...], str, str], ...] = (
    ((b"\x89PNG\r\n\x1a\n",), PNG, "png"),
    ((b"\xff\xd8\xff",), JPEG, "jpeg_soi"),
    ((b"GIF87a", b"GIF89a"), GIF, "gif"),
    ((b"II*\x00", b"MM\x00*"), TIFF, "tiff"),
    ((b"\x1f\x8b",), GZIP, "gzip"),
    ((b"7z\xbc\xaf\x27\x1c",), SEVEN_Z, "7z"),
    ((b"Rar!\x1a\x07",), RAR, "rar"),
    ((b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",), OLE2, "ole2"),
    ((b"SQLite format 3\x00",), SQLITE, "sqlite3"),
    ((b"\x7fELF",), ELF, "elf"),
    ((b"ID3",), MP3, "id3"),
    ((b"OggS",), OGG, "ogg"),
    ((b"fLaC",), FLAC, "flac"),
)
"""Fixed leading signatures, in the order they are tried (part of the detector version)."""


def _structured(data: bytes) -> tuple[str, str] | None:
    """Signatures that need more than a fixed prefix: RIFF forms, PDF header within 1 KiB,
    ZIP (refined), PE (its `PE` header), ISO BMFF `ftyp` brands, BMP with its own size."""
    if data.startswith(b"RIFF") and data[8:12] in _RIFF:
        return _RIFF[data[8:12]]
    if b"%PDF-" in data[:1024]:
        return PDF, "pdf"
    if data.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        return _zip_kind(data), "zip"
    if data.startswith(b"MZ") and _pe(data):
        return PE, "pe"
    if len(data) >= 12 and data[4:8] == b"ftyp":
        return _ftyp(data[8:12]), "iso_bmff_ftyp"
    bmp = data.startswith(b"BM") and len(data) >= 14
    if bmp and struct.unpack_from("<I", data, 2)[0] == len(data):
        return BMP, "bmp"
    return None


def detect_type(data: bytes) -> Detection:
    """The content type from the bytes alone (module docstring). Deterministic."""
    for prefixes, media_type, sig_id in _PREFIXES:
        if data.startswith(prefixes):
            return Detection("signature", media_type, sig_id)
    found = _structured(data)
    if found is not None:
        return Detection("signature", found[0], found[1])
    if _utf8_text(data):
        return Detection("utf8_text", TEXT)
    return Detection("none")


# -- claims -----------------------------------------------------------------------------------

ClaimSource = Literal["extension", "declared_media_type"]
TypeStatus = Literal["consistent", "mismatch", "undetermined", "no_claim", "not_read"]


@dataclass(frozen=True)
class Claim:
    source: ClaimSource
    value: str
    recognised: bool
    consistent: bool | None
    """None when the claim is not recognised or the content was not identified."""


def extension_of(filename: str | None) -> str | None:
    """The filename's last extension, lowercase with its dot (`.jpg`), or None."""
    if not filename:
        return None
    base = filename.replace("\\", "/").rsplit("/", 1)[-1]
    if "." not in base.strip("."):
        return None
    ext = base.rsplit(".", 1)[-1].strip().lower()
    return f".{ext}" if ext and len(ext) <= 16 and ext.isalnum() else None


def _declared_accepts(declared: str) -> frozenset[str] | None:
    """The detected types a declared media type is consistent with; None if not recognised."""
    if declared in _GENERIC:
        return None
    if declared.startswith("text/") or declared in _TEXTUAL:
        return frozenset({TEXT})
    canon = _ALIASES.get(declared, declared)
    if canon == ZIP:
        return frozenset({ZIP, DOCX, XLSX, PPTX})
    if canon in _MOVIES:
        return _MOVIES
    if canon in LABELS:
        return frozenset({canon})
    return None


def _claim(
    source: ClaimSource, value: str, accepts: frozenset[str] | None, d: Detection | None
) -> Claim:
    if accepts is None:
        return Claim(source, value, False, None)
    if d is None or d.media_type is None:
        return Claim(source, value, True, None)
    return Claim(source, value, True, d.media_type in accepts)


def check_type(
    detection: Detection | None, filename: str | None, declared_media_type: str | None = None
) -> tuple[TypeStatus, tuple[Claim, ...]]:
    """Compare the detection (None: the bytes were not read) with what the file claims."""
    claims: list[Claim] = []
    ext = extension_of(filename)
    if ext is not None:
        claims.append(_claim("extension", ext, EXTENSION_TYPES.get(ext[1:]), detection))
    if declared_media_type:
        declared = declared_media_type.split(";", 1)[0].strip().lower()[:120]
        if declared:
            claims.append(
                _claim("declared_media_type", declared, _declared_accepts(declared), detection)
            )
    judged = [c for c in claims if c.recognised]
    status: TypeStatus
    if detection is None:
        status = "not_read"
    elif any(c.consistent is False for c in judged):
        status = "mismatch"
    elif detection.media_type is None:
        status = "undetermined"
    elif not judged:
        status = "no_claim"
    else:
        status = "consistent"
    return status, tuple(claims)


# -- hash sets --------------------------------------------------------------------------------


class HashSetError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_NAME_COLUMNS = ("filename", "name")


def _norm(col: str) -> str:
    return re.sub(r"[\s\"'_-]", "", col).lower()


def parse_hash_set(data: bytes) -> dict[str, str | None]:
    """SHA-256 (lowercase hex) -> the set's file name for it (None when it gives none)."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HashSetError("hash_set_invalid", "The hash set is not UTF-8 text.") from None
    lines = [
        (n, line)
        for n, line in enumerate(text.splitlines(), start=1)
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if not lines:
        raise HashSetError("hash_set_empty", "The hash set has no header row.")
    header_line, header_text = lines[0]
    header = [_norm(c) for c in next(csv.reader([header_text]))]
    if "sha256" not in header:
        raise HashSetError(
            "hash_set_invalid",
            f"Line {header_line}: the header has no SHA-256 column (sha256 or SHA-256).",
        )
    i_hash = header.index("sha256")
    i_name = next((header.index(c) for c in _NAME_COLUMNS if c in header), None)
    out: dict[str, str | None] = {}
    for n, row in zip((n for n, _ in lines[1:]), csv.reader(t for _, t in lines[1:]), strict=True):
        value = row[i_hash].strip().strip('"').lower() if i_hash < len(row) else ""
        if not _SHA256.fullmatch(value):
            raise HashSetError(
                "hash_set_invalid", f"Line {n}: the SHA-256 is not 64 hexadecimal digits."
            )
        name = (
            row[i_name].strip()[:HASH_SET_NAME_MAX]
            if i_name is not None and i_name < len(row)
            else ""
        )
        if value not in out or (out[value] is None and name):
            out[value] = name or None
        if len(out) > HASH_SET_MAX_ENTRIES:
            raise HashSetError(
                "hash_set_too_large", f"A hash set holds at most {HASH_SET_MAX_ENTRIES} hashes."
            )
    if not out:
        raise HashSetError("hash_set_empty", "The hash set lists no hashes.")
    return out
