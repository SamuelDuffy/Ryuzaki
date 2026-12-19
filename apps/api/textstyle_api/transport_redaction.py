"""Wire types of redacted derivatives and their leakage checks (review platform RP10). The
shared contracts (`ArtifactRef`, `TextSpan`, `Polygon`) live in textstyle_core.schemas.artifacts;
these are only the request and response envelopes. Nothing here carries a redacted value: the
instructions are offsets, column names and polygons, and the report holds counts and fixed text.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field
from textstyle_core.schemas.artifacts import ArtifactRef, Polygon, TextSpan

from .transport import _In, _Out
from .transport_search import DerivativeRecord

REDACTION_SPANS_MAX = 200
REDACTION_FIELDS_MAX = 100
REDACTION_REGIONS_MAX = 32

RedactionTarget = Literal["message", "record", "image"]
CheckStatus = Literal["pass", "fail", "not_applicable"]


class RedactionRequest(_In):
    """Redact one artifact. A message takes `spans` (UTF-16 ranges of its audited view, bound
    to that view's hash), a record `fields` (column names), a whole image `regions` (polygons
    in original pixels). Exactly the list that fits the artifact's kind may be given."""

    ref: ArtifactRef
    spans: list[TextSpan] = Field(default_factory=list, max_length=REDACTION_SPANS_MAX)
    fields: list[str] = Field(default_factory=list, max_length=REDACTION_FIELDS_MAX)
    regions: list[Polygon] = Field(default_factory=list, max_length=REDACTION_REGIONS_MAX)


class RedactionInstructions(_Out):
    """What was redacted, as positions only (never the removed text)."""

    spans: list[TextSpan]
    fields: list[str]
    regions: list[Polygon]


class LeakageCheck(_Out):
    """One check of the report: what was looked at, and how many redacted values (or covered
    pixels, or chunks) were found there. Fixed text only."""

    check_id: str
    target: str
    """What was checked, in plain words."""
    status: CheckStatus
    n_checked: int
    """Values looked for (or pixels, words, chunks or rows examined)."""
    n_found: int
    """Values found (or pixels not overwritten, words partly covered, extra chunks or rows)."""
    detail: str


class LeakageReport(_Out):
    """The deterministic leakage report of one redacted derivative: the same derivative,
    original and instructions always give the same report and `report_sha256`."""

    check_revision: str
    derivative_id: str
    derivative_sha256: str
    source_file_sha256: str
    n_values: int
    """Distinct redacted values looked for (text and record values; OCR words for an image)."""
    checks: list[LeakageCheck]
    passed: bool
    report_sha256: str
    """SHA-256 of the report's canonical JSON without this field."""


class Redaction(_Out):
    """One redacted derivative: its derivative-store record, the artifact it was made from,
    the instructions and the latest leakage report."""

    derivative: DerivativeRecord
    source: ArtifactRef
    source_artifact_id: str
    target: RedactionTarget
    instructions: RedactionInstructions
    media_type: str
    n_bytes: int
    available: bool
    """The sanitized bytes are kept (False once revoked, or when its exhibit was removed)."""
    alt_text: str
    """The text a viewer shows for the copy (checked like everything else)."""
    report: LeakageReport


class RedactionList(_Out):
    redactions: list[Redaction]


class RedactedCell(_Out):
    column: str
    value: str


class RedactedContent(_Out):
    """The redacted copy's content (text or cells; an image comes as bytes from the same
    route). Shown only after the viewing was recorded."""

    derivative_id: str
    target: RedactionTarget
    text: str | None = None
    cells: list[RedactedCell] | None = None
    alt_text: str
