"""Wire types of the case manifest and artifact routes (RP01). The shared contracts
(`ArtifactRef`, `ManifestExhibit`, `CaseManifest`) live in textstyle_core.schemas.artifacts;
these are only the request and response envelopes."""

from __future__ import annotations

from typing import Literal

from textstyle_core.schemas.artifacts import ArtifactRef, ManifestExhibit

from .transport import _In, _Out


class ArtifactResolveRequest(_In):
    ref: ArtifactRef


class ArtifactResolveResponse(_Out):
    """A ref that resolved in this case against the exhibit's current revision. Metadata only:
    no content is returned, so nothing is audited as viewed."""

    status: Literal["ok"]
    exhibit: ManifestExhibit
    artifact_id: str
