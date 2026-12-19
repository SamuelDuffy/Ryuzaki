"""Two-parser comparison of one mobile export (BT07, experimental).

One documented format: an "SMS Backup & Restore"-style XML (`<smses>` holding `<sms>` and
`<mms>` elements, attributes as written by the app). Two independent parsers read the same
bytes: a streaming one (expat events, byte offsets) and a DOM one (ElementTree, rows). The
comparison reports record presence, field-value disagreements, declared conversions, unreadable
rows, source-level normalization and links back to the original (byte offset and line where a
parser knows them, the row ordinal always).

Parser agreement says nothing about completeness: both read the same bytes through the same XML
library. The fixed statement of that is `PARSER_AGREEMENT_NOTICE` and it travels with every
result. No message text, name or address is carried: free-text and identifier fields appear as
a short digest and a length only.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .evidence import AnalysisResult, CaseSnapshot, _Frozen

PARSER_COMPARE_FEATURE = "parser_comparison"
PARSER_COMPARE_PAYLOAD_VERSION: Literal["parser-compare-v1"] = "parser-compare-v1"
EXPORT_FORMAT: Literal["sms_backup_xml"] = "sms_backup_xml"
FINDINGS_MAX = 400

PARSER_AGREEMENT_NOTICE = (
    "Experimental. Agreement between the two parsers does not show the export is complete or "
    "faithful: both read the same bytes with the same XML library, so a loss they share is "
    "invisible to a comparison between them. Only the listed findings are known."
)

ParserId = Literal["stream", "dom"]
FindingKind = Literal[
    "only_in_one_parser",
    "field_disagreement",
    "conversion",
    "unreadable_row",
    "field_unreadable",
    "unplaced_time",
    "unparsed_remainder",
    "unknown_field",
    "unknown_element",
    "unread_attachment",
    "duplicate_id",
    "source_normalization",
    "count_mismatch",
    "unterminated_document",
]
FieldStatus = Literal["ok", "absent", "unreadable", "unplaced"]
"""`unplaced`: the value is read but is not on the UTC clock (a time written with no zone)."""


class FieldView(_Frozen):
    """One parser's reading of one field of one row. Free text and identifiers are shown as a
    digest and a length only; numbers (time in epoch ms, direction code, read flag) as written."""

    status: FieldStatus
    shown: str | None = Field(default=None, max_length=40)
    digest: str | None = Field(default=None, max_length=16)
    length: int | None = Field(default=None, ge=0)


class SourceLink(_Frozen):
    """Where the row sits in the original: its ordinal among the root's children (both parsers
    use this coordinate), and the byte offset and line of its start tag when the streaming
    parser, which can know them, did."""

    ordinal: int | None = Field(default=None, ge=0)
    """None for a problem of the whole document (where a parser stopped)."""
    byte_offset: int | None = Field(default=None, ge=0)
    line: int | None = Field(default=None, ge=1)


class Finding(_Frozen):
    kind: FindingKind
    link: SourceLink | None = None
    parser: ParserId | Literal["both"] | None = None
    field: str | None = Field(default=None, max_length=40)
    code: str | None = Field(default=None, max_length=80)
    """A fixed rule or error name (never source text)."""
    stream: FieldView | None = None
    dom: FieldView | None = None
    ordinals: tuple[int, ...] = Field(default=(), max_length=50)
    """duplicate_id: every row that carries the id."""


class ParserSummary(_Frozen):
    parser: ParserId
    approach: str = Field(max_length=200)
    records_read: int = Field(ge=0)
    unreadable_rows: int = Field(ge=0)
    not_read_but_other_did: int = Field(ge=0)
    rows_with_conversions: int = Field(ge=0)
    unplaced_times: int = Field(ge=0)
    unknown_field_rows: int = Field(ge=0)
    unread_attachment_rows: int = Field(ge=0)
    stopped_early: bool


class KindCount(_Frozen):
    kind: FindingKind
    parser: ParserId | Literal["both"] | None = None
    count: int = Field(ge=0)


class ParserComparePayload(_Frozen):
    version: Literal["parser-compare-v1"] = PARSER_COMPARE_PAYLOAD_VERSION
    status: Literal["experimental"] = "experimental"
    format: Literal["sms_backup_xml"] = EXPORT_FORMAT
    notice: str = PARSER_AGREEMENT_NOTICE
    shared_library: str = "libexpat (through the Python standard library, in both parsers)"
    file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    n_bytes: int = Field(ge=0)
    declared_count: int | None = None
    parsers: tuple[ParserSummary, ParserSummary]
    counts: tuple[KindCount, ...]
    n_findings: int = Field(ge=0)
    findings_truncated: bool
    findings: tuple[Finding, ...] = Field(max_length=FINDINGS_MAX)


class ParserCompareResult(AnalysisResult):
    """`AnalysisResult` with the parser-comparison payload typed (same JSON and `result_id`)."""

    payload: ParserComparePayload  # type: ignore[assignment]


class CaseParserCompareResponse(_Frozen):
    """The comparison of one exhibit, bound to the case snapshot it was read in."""

    snapshot: CaseSnapshot
    result: ParserCompareResult
