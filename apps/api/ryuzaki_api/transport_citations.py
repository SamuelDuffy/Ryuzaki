"""Wire type of the shared citation resolver route (`citations.py`). The response is the
`CitationGate` contract (ryuzaki_core.schemas.citations)."""

from __future__ import annotations

from typing import Any

from pydantic import Field
from ryuzaki_core.schemas.citations import CITATIONS_MAX

from .transport import _In


class CitationResolveIn(_In):
    citations: list[Any] = Field(min_length=1, max_length=CITATIONS_MAX)
    """Cited refs as the feature holds them (`ArtifactRef` JSON). A malformed one is answered
    `unavailable` (`ref_malformed`), not refused, so a fabricated citation is reported."""
    opened_since_seq: int | None = Field(default=None, ge=0)
    """A trail position (the feature's start event): count the originals opened after it."""
