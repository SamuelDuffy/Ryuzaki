"""Read-only parsing of exported Windows and Apple artifacts (experimental, competitor gap 6).

Three byte parsers in `ryuzaki_core.ingest`, one format each:

- `plist_parse`: an Apple property list, binary (`bplist00`) or XML;
- `regf_parse`: one exported Windows registry hive file (`regf` base block and hive bins);
- `mft_parse`: an exported NTFS `$MFT` file (the raw MFT entries, as a forensic tool exports the
  `$MFT` metadata file).

Each parser works on an in-memory copy of the verified exhibit and never writes to it. Every
entry keeps its absolute byte span in the file, its typed value next to the raw field it was
read from, and, for times, the stored integer or float with its time basis named (the parser
never applies a time zone or a clock correction). Text and opaque data values are not carried
in the listing: they appear as a byte count and a short digest, and the decoded text is shown
only by the audited byte view. Names that are the format's own structure (plist dictionary
keys, registry key and value names, MFT file names) are listed.

A parse error is data, not a failure: it carries a fixed code, the byte offset it was found at
and the entry it belongs to, and the rest of the file is still read where the format allows.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .evidence import AnalysisResult, CaseSnapshot, _Frozen

EXPORTED_ARTIFACT_FEATURE = "exported_artifact_parse"
EXPORTED_ARTIFACT_PAYLOAD_VERSION: Literal["exported-artifact-v1"] = "exported-artifact-v1"
ENTRY_MAX = 5000
"""Entries listed at most; the full count and a truncation flag travel with the list."""
ERROR_MAX = 500
BYTES_WINDOW_MAX = 4096
"""Bytes returned by one audited byte view at most."""

EXPORTED_ARTIFACT_NOTICE = (
    "Experimental. Read from the exported file's bytes by a versioned parser; the file is not "
    "changed. Times are the stored values with their basis named: no time zone or clock "
    "correction is applied. Text values are shown only in the audited byte view. Records that "
    "are not in use are listed as the format marks them, never as deleted or recovered."
)

ArtifactFormat = Literal["plist_binary", "plist_xml", "registry_hive", "ntfs_mft"]
ParserName = Literal["plist_parse", "regf_parse", "mft_parse"]
TimeBasis = Literal["apple_absolute_2001_utc", "iso8601_utc_as_written", "windows_filetime_utc"]
"""`apple_absolute_2001_utc`: binary plist date, seconds (IEEE-754 double) since
2001-01-01T00:00:00Z. `iso8601_utc_as_written`: XML plist <date>, the ISO 8601 text as written,
read as UTC (the format's `Z`). `windows_filetime_utc`: FILETIME, 100-nanosecond intervals since
1601-01-01T00:00:00Z."""
ValueKind = Literal["none", "boolean", "integer", "real", "time", "text", "bytes", "container"]
"""`text` and `bytes` values are withheld from the listing (length and digest only)."""
Scalar = str | int | float | bool | None


class TimeField(_Frozen):
    name: str
    raw: int | float | str
    """The stored value exactly as read (FILETIME integer, plist double, XML date text)."""
    basis: TimeBasis
    utc: str | None
    """ISO 8601 UTC instant from `raw` under `basis`; null when it is outside the representable
    range or zero (the format's "not set")."""
    offset: int = Field(ge=0)
    length: int = Field(ge=0)


class RawField(_Frozen):
    """A header or record field as stored: offset, width and the value read from it."""

    name: str
    offset: int = Field(ge=0)
    length: int = Field(ge=0)
    value: Scalar
    raw_hex: str | None = None
    """The field's bytes in hex, for numeric and flag fields only (never text)."""


class ParsedEntry(_Frozen):
    index: int = Field(ge=0)
    parent: int | None = None
    path: str
    """plist: key path from the root (`/key/0/name`); hive: key path, then `:value name`;
    MFT: `#<entry number>` and the attribute (`#5/$FILE_NAME[1]`)."""
    kind: str
    """The format's structure word: plist `dict`/`array`/`string`/...; hive `key`/`value`;
    MFT `entry` or the attribute type name."""
    type_name: str
    """plist object type, registry value type (`REG_SZ`), or MFT attribute type code."""
    offset: int = Field(ge=0)
    length: int = Field(ge=0)
    """Absolute byte span of the entry in the exported file."""
    data_offset: int | None = None
    data_length: int | None = None
    """Where the entry's value bytes are, when they lie elsewhere (registry value data)."""
    value_kind: ValueKind
    value: Scalar = None
    """The typed value for none/boolean/integer/real; null for text, bytes and containers."""
    value_bytes: int | None = None
    value_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{16}$")
    """First 16 hex of the SHA-256 of the value's raw bytes (text and bytes values)."""
    n_children: int | None = None
    state: str | None = None
    """As the format marks it: MFT `in_use` / `not_in_use` / `unused_zero` / `bad_signature`;
    hive `allocated`; plist none."""
    times: tuple[TimeField, ...] = ()
    fields: tuple[RawField, ...] = ()


class ParseIssue(_Frozen):
    code: str
    message: str
    offset: int = Field(ge=0)
    length: int | None = None
    entry: int | None = None


class ExportedArtifactPayload(_Frozen):
    version: Literal["exported-artifact-v1"] = EXPORTED_ARTIFACT_PAYLOAD_VERSION
    status: Literal["experimental"] = "experimental"
    notice: str = EXPORTED_ARTIFACT_NOTICE
    format: ArtifactFormat
    parser: ParserName
    parser_version: str
    source_written: Literal[False] = False
    file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    n_bytes: int = Field(ge=0)
    header: tuple[RawField, ...]
    header_times: tuple[TimeField, ...] = ()
    n_entries: int = Field(ge=0)
    entries_truncated: bool
    entries: tuple[ParsedEntry, ...] = Field(max_length=ENTRY_MAX)
    n_errors: int = Field(ge=0)
    errors_truncated: bool
    errors: tuple[ParseIssue, ...] = Field(max_length=ERROR_MAX)
    budget_exhausted: bool = False
    """True when a work budget (entries, depth or steps) stopped the parse early."""


class ExportedArtifactResult(AnalysisResult):
    """`AnalysisResult` with the exported-artifact payload typed (same JSON and `result_id`)."""

    payload: ExportedArtifactPayload  # type: ignore[assignment]


class CaseExportedArtifactResponse(_Frozen):
    snapshot: CaseSnapshot
    result: ExportedArtifactResult


class ExportedArtifactBytes(_Frozen):
    """One window of the exported file's bytes as stored (audited as viewed before it is
    returned), with the entry or error it was opened for and that entry's decoded value."""

    file_id: str
    file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    format: ArtifactFormat
    parser_version: str
    window_offset: int = Field(ge=0)
    bytes_hex: str = Field(max_length=2 * BYTES_WINDOW_MAX)
    highlight_offset: int = Field(ge=0)
    highlight_length: int = Field(ge=0)
    entry: ParsedEntry | None = None
    decoded: Scalar = None
    """The entry's full typed value, text included (`decoded_kind` names it)."""
    decoded_kind: ValueKind | None = None
    decoded_note: str | None = None
    """How the value was decoded (encoding, fixups applied), or why it could not be."""
