"""Wire types of the exhibit builder and its offline review package (review platform RP09).

An exhibit package is a ZIP of:

- `manifest.json`: an `ExhibitPackageManifest` as canonical JSON (sorted keys, compact, UTF-8:
  the audit trail's form). It embeds the Phase 01 case export of the selected messages and
  analysis results (`CaseExportDocument`, unchanged) and lists every payload file by hash.
- `viewer.html`: a static, read-only page rendered from the manifest, with inline styles and
  images, no script and a Content-Security-Policy that forbids any network request.
- `originals/…` and `derivatives/…`: only the bytes the examiner opted in to, per item.
- `SHA256SUMS`: the SHA-256 of every other file (`sha256sum` format), checked offline by
  `python -m textstyle_api.exhibit_verify`.

Message text is never copied into the manifest or viewer. It reaches a package only inside an
original exhibit's bytes that the examiner opted in to for that item, and the manifest says
so. Note text and search query text are included only with their own opt-ins; otherwise the
package carries their SHA-256 and length.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, model_validator
from textstyle_core.schemas import CaseSnapshot, SnapshotSource
from textstyle_core.schemas.artifacts import ArtifactKind, ArtifactRef, ReviewAnchor
from textstyle_core.schemas.discovery import SearchFilters, SearchScope, SearchSort
from textstyle_core.schemas.evidence import DIGEST_ID_PATTERN

from .transport import (
    CaseExportDocument,
    ExportAuditRef,
    ExportCoverageIn,
    ExportMethod,
    ExportTimelineIn,
    _In,
    _Out,
)
from .transport_review import ReviewRangeIn, ReviewState

EXHIBIT_PACKAGE_VERSION: Literal["exhibit-package-v1"] = "exhibit-package-v1"
EXHIBIT_ITEMS_MAX = 200
"""Most artifacts one exhibit package holds."""
EXHIBIT_RESULTS_MAX = 10
"""Most analysis results (coverage, timeline) one package holds."""

ExhibitItemReason = Literal[
    "ref_other_case",
    "source_deleted",
    "revision_incompatible",
    "source_unavailable",
    "locator_unsupported",
    "ref_not_found",
]
"""Why a selected artifact is unavailable: RP01's `resolve_ref` codes, in its fixed order."""

ExhibitInclude = Literal["note_text", "tag_labels", "query_text"]
"""Examiner text that goes into a package only when the examiner opts in."""

ExclusionWhat = Literal[
    "message_text",
    "original_bytes",
    "previews",
    "ocr_text",
    "note_text",
    "tag_labels",
    "query_text",
    "display_labels",
]

ExportResultIn = Annotated[ExportCoverageIn | ExportTimelineIn, Field(discriminator="kind")]


class ExhibitSelectionIn(_In):
    """The artifacts of an exhibit: listed refs (as the Evidence table lists them) or a
    Shift-range resolved on the server exactly as RP05 resolves it."""

    snapshot_id: str = Field(pattern=DIGEST_ID_PATTERN)
    """The snapshot the selection was made on."""
    items: list[ArtifactRef] | None = Field(default=None, max_length=EXHIBIT_ITEMS_MAX)
    range: ReviewRangeIn | None = None

    @model_validator(mode="after")
    def _one_selection(self) -> ExhibitSelectionIn:
        if (self.items is None) == (self.range is None):
            raise ValueError("give either items or range")
        if self.items is not None and not self.items:
            raise ValueError("items is empty")
        return self


class ExhibitPackageRequest(ExhibitSelectionIn):
    """What goes into the package. Nothing beyond metadata is included unless named here."""

    include_originals: list[str] = Field(default_factory=list, max_length=EXHIBIT_ITEMS_MAX)
    """Artifact ids whose original exhibit bytes go into the package (explicit, per item)."""
    include_previews: list[str] = Field(default_factory=list, max_length=EXHIBIT_ITEMS_MAX)
    """Image artifact ids whose preview derivative (RP07) goes into the package."""
    include: list[ExhibitInclude] = Field(default_factory=list, max_length=3)
    """Examiner text to include: note bodies, tag labels, search query text."""
    include_redacted: list[str] = Field(default_factory=list, max_length=EXHIBIT_ITEMS_MAX)
    """Derivative ids of approved redacted copies (RP10) to include, in place of the original:
    each is checked again at build and a failed check blocks the build (409)."""
    results: list[ExportResultIn] = Field(default_factory=list, max_length=EXHIBIT_RESULTS_MAX)
    """Analysis results (coverage, timeline) exported through the Phase 01 case export."""

    @model_validator(mode="after")
    def _ids(self) -> ExhibitPackageRequest:
        for x in (*self.include_originals, *self.include_previews, *self.include_redacted):
            if len(x) != 32 or any(c not in "0123456789abcdef" for c in x):
                raise ValueError("artifact ids are 32 hex characters")
        return self


# -- the builder's plan (what the panel lists before "Create package") -------------------------


class PlanRedactedCopy(_Out):
    """An approved redacted copy of the item (RP10) that the package can include."""

    derivative_id: str
    target: Literal["message", "record", "image"]
    media_type: str
    n_bytes: int
    approved_seq: int | None = None


class ExhibitPlanItem(_Out):
    index: int
    artifact_id: str
    ref: ArtifactRef
    kind: ArtifactKind | None
    """None when the ref no longer resolves."""
    status: Literal["available", "unavailable"]
    reason: ExhibitItemReason | None = None
    original_bytes: int | None = None
    """Size of the original exhibit (the whole file the item is in)."""
    original_has_message_text: bool = False
    """The original is a message exhibit: including it includes message text."""
    media_type: str | None = None
    preview_possible: bool = False
    """An image: its RP07 preview can be included as a labelled derivative."""
    review_state: ReviewState | None = None
    bookmarked: bool = False
    has_breadcrumb: bool = False
    n_notes: int = 0
    n_tags: int = 0
    redacted_copies: list[PlanRedactedCopy] = Field(default_factory=list)
    """Approved, still-kept redacted copies of this artifact (their checks run again at build)."""


class ExhibitPlan(_Out):
    snapshot_id: str
    """The case's current snapshot."""
    selection_sha256: str
    """SHA-256 of the resolved artifact ids, in order (the same as RP05's)."""
    items: list[ExhibitPlanItem]
    n_available: int
    n_unavailable: int


# -- the package manifest ---------------------------------------------------------------------


class PackageExclusion(_Out):
    what: ExclusionWhat
    n_items: int
    """How many of the package's items this exclusion applies to."""
    rule: str
    """A fixed sentence (never case content)."""


class PackagePolicy(_Out):
    contains_message_text: bool
    """True only when an included original is a message exhibit (its bytes hold the text)."""
    included: list[ExhibitInclude]
    n_originals: int
    n_previews: int
    n_redacted: int = 0
    excluded: list[PackageExclusion]


class PackageFile(_Out):
    path: str
    sha256: str
    n_bytes: int
    role: Literal["original", "derivative"]
    label: str
    file_id: str
    derivative_id: str | None = None
    contains_message_text: bool = False


class PackageOriginal(_Out):
    """The item's original exhibit: included (with its path), not requested, or requested but
    unavailable. An unavailable original stays as an explicit reference by exhibit and hash."""

    status: Literal["included", "not_requested", "unavailable"]
    reason: ExhibitItemReason | None = None
    file_id: str
    file_sha256: str
    """The exhibit revision the item names (the original's expected hash)."""
    n_bytes: int | None = None
    media_type: str | None = None
    path: str | None = None
    label: Literal["original"] = "original"


class PackageRedaction(_Out):
    """A redacted copy (RP10) included in place of the original: what it was made from, the
    leakage report it passed at build, and where the full instructions and report are
    (`sidecar_path`). The copy's bytes are `PackageDerivative.path`."""

    label: str
    """Fixed: "Redacted copy — not the original"."""
    target: Literal["message", "record", "image"]
    original_file_id: str
    original_file_sha256: str
    n_instructions: int
    report_sha256: str
    check_revision: str
    n_checks: int
    passed: bool
    sidecar_path: str
    sidecar_sha256: str
    approved_seq: int | None = None
    approval_audit: ExportAuditRef | None = None
    """The `derivative_approved` trail entry."""


class PackageDerivative(_Out):
    """A derivative of the item, never the original: an RP07 preview (bytes only with the
    preview opt-in) or an RP04 OCR text derivative (metadata only: its text is not copied)."""

    derivative_id: str
    kind: Literal["preview", "text_ocr", "redacted"]
    derivative_sha256: str
    status: Literal["ready", "pending", "approved", "revoked"]
    included: bool
    path: str | None = None
    label: str
    method: str | None = None
    engine: str | None = None
    engine_version: str | None = None
    audit: list[ExportAuditRef] = Field(default_factory=list)
    redaction: PackageRedaction | None = None


class PackageBreadcrumb(_Out):
    """A bookmark's DiscoveryBreadcrumb. `query` is set only with the `query_text` opt-in; the
    run can be reproduced in the case by its `search_id`, or anywhere with the query."""

    search_id: str
    query: str | None = None
    query_sha256: str
    query_length: int
    scope: SearchScope
    filters: SearchFilters
    sort: SearchSort
    snapshot_id: str
    index_revision: str
    derivatives: list[str]
    rank: int | None = None
    artifact_id: str | None = None
    created_at: datetime
    audit: list[ExportAuditRef] = Field(default_factory=list)
    """The run's `search_run` entries (hash and length of the query only)."""


class PackageTag(_Out):
    tag_id: str
    tag: str | None = None
    """Only with the `tag_labels` opt-in."""


class PackageNote(_Out):
    note_id: str
    anchor: ReviewAnchor
    rev: int
    created: datetime
    updated: datetime
    stale: bool
    body_sha256: str
    body_length: int
    body: str | None = None
    """Only with the `note_text` opt-in."""


class PackageReview(_Out):
    state: ReviewState | None = None
    rev: int = 0
    bookmarked: bool = False
    tags: list[PackageTag] = Field(default_factory=list)
    breadcrumb: PackageBreadcrumb | None = None
    notes: list[PackageNote] = Field(default_factory=list)


class PackageExhibit(_Out):
    """The exhibit the item is in, as the case holds it now (None: no longer in the case), and
    the trail entries that added or deleted it."""

    file_id: str
    in_snapshot: SnapshotSource | None
    artifact_kind: ArtifactKind | None = None
    media_type: str | None = None
    n_bytes: int | None = None
    added: list[ExportAuditRef]
    deleted: list[ExportAuditRef]


class PackageItem(_Out):
    index: int
    artifact_id: str
    ref: ArtifactRef
    kind: ArtifactKind | None
    status: Literal["available", "unavailable"]
    reason: ExhibitItemReason | None = None
    exhibit: PackageExhibit
    export_index: int | None = None
    """A message: its entry in the embedded case export (metadata, never text)."""
    review: PackageReview
    audit: list[ExportAuditRef]
    """Viewings of the item's content, review operations and note events, in trail order."""
    original: PackageOriginal
    derivatives: list[PackageDerivative]


class PackageSelection(_Out):
    """How the items were selected, so the selection can be made again in the case."""

    mode: Literal["items", "range"]
    snapshot_id: str
    range: dict[str, object] | None = None
    """The Shift-range (its anchor, focus and table query), without revisions."""
    artifact_ids: list[str]
    selection_sha256: str


class PackageMethod(_Out):
    package_version: Literal["exhibit-package-v1"] = EXHIBIT_PACKAGE_VERSION
    export: ExportMethod
    preview_revision: str
    viewer_revision: str


class ExhibitPackageManifest(_Out):
    """The package's content: a fixed function of the case state and the request (no package
    time, no examiner), so the same request on the same case gives the same bytes."""

    package_version: Literal["exhibit-package-v1"] = EXHIBIT_PACKAGE_VERSION
    case_id: str
    snapshot: CaseSnapshot
    selection: PackageSelection
    method: PackageMethod
    policy: PackagePolicy
    items: list[PackageItem]
    export: CaseExportDocument | None
    """The Phase 01 export of the selected messages and analysis results (None: neither)."""
    export_sha256: str | None
    files: list[PackageFile]
    limits: str


class PackageCheck(_Out):
    name: str
    ok: bool
    detail: str


class ExhibitPackageResponse(_Out):
    """The package ZIP (base64) with its hashes, the offline check run on it before it was
    returned, and the `exhibit_package_created` trail entry that recorded it."""

    file_name: str
    manifest_sha256: str
    package_sha256: str
    n_bytes: int
    n_items: int
    contains_message_text: bool
    checks: list[PackageCheck]
    audit: ExportAuditRef
    package_base64: str
