"""Source citations of assisted output (foundation lane "Citations and release gate").

Every assisted feature (the investigator's lead drafts, lead review, cited Q&A, exports) cites
originals with RP01 `ArtifactRef`s. A citation is resolved on the server, in its own case,
against the exhibit's exact `(file_sha256, parse_revision)` and the locator's position (message
row, record, page, image region, video frame PTS, audio sample range) and, for a derivative
(OCR, transcript, preview, redacted copy), against the derivative store's current record.

A citation that does not resolve is `unavailable` with one fixed reason, in check order:

- `ref_malformed`: not a valid `ArtifactRef` (a fabricated or truncated ref);
- `ref_other_case`: another case's ref;
- `source_deleted`: the exhibit is no longer in the case;
- `revision_incompatible`: another revision of the exhibit (a stale ref);
- `source_unavailable`: the exhibit can't be read now;
- `locator_unsupported`: the exhibit's reader has no locator of that kind;
- `locator_out_of_range`: no such position in the exhibit (a fabricated position);
- `derivative_not_found`, `derivative_changed`, `derivative_not_approved`,
  `derivative_revoked`: the cited derivative is unknown, has other bytes, is not yet approved
  by the examiner, or was revoked.

The gate (`CitationGate`): assisted interpretation is shown only when every citation is
available and its original was opened through an audited content view (`opens_with`) after the
feature's own start event. A citation with `opens_with = None` has no audited view yet, so it
can never satisfy the gate. Nothing here holds message text, record values or pixels.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .artifacts import ArtifactRef
from .evidence import _Frozen

CITATION_SCHEMA_VERSION: Literal["citation-v1"] = "citation-v1"
CITATIONS_MAX = 200

CitationStatus = Literal["available", "unavailable"]

CitationUnavailableReason = Literal[
    "ref_malformed",
    "ref_other_case",
    "source_deleted",
    "revision_incompatible",
    "source_unavailable",
    "locator_unsupported",
    "locator_out_of_range",
    "derivative_not_found",
    "derivative_changed",
    "derivative_not_approved",
    "derivative_revoked",
]

CitationOpenKind = Literal[
    "evidence_message", "artifact_record", "artifact_image", "artifact_audio"
]
"""The audited `content_viewed` kind that shows a citation's original."""

CitationGateBlock = Literal[
    "no_citations", "citation_unavailable", "not_openable", "originals_not_opened"
]


class ResolvedCitation(_Frozen):
    """One citation as the server resolved it now."""

    schema_version: Literal["citation-v1"] = CITATION_SCHEMA_VERSION
    index: int = Field(ge=0)
    """Position in the request (a malformed citation has no artifact id)."""
    artifact_id: str | None
    ref: ArtifactRef | None
    status: CitationStatus
    reason: CitationUnavailableReason | None = None
    detail: str | None = None
    """A fixed sentence for the reason (never echoes the ref's content)."""
    artifact_kind: str | None = None
    """The exhibit's artifact kind when it resolved (message, record, image, audio, ...)."""
    opens_with: CitationOpenKind | None = None
    """The audited view that opens the original; None: no audited view exists for it."""
    opened: bool | None = None
    """Whether that view was recorded after the gate's start; None when no gate was asked."""


class CitationGate(_Frozen):
    """Whether assisted interpretation that rests on these citations may be shown now."""

    schema_version: Literal["citation-v1"] = CITATION_SCHEMA_VERSION
    satisfied: bool
    blocked_by: CitationGateBlock | None
    n_cited: int = Field(ge=0)
    n_available: int = Field(ge=0)
    n_opened: int = Field(ge=0)
    citations: list[ResolvedCitation]
