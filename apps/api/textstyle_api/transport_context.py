"""Wire types of the context routes (RP06). The contracts (`ThreadResult`, `ContactsResult`)
live in textstyle_core.schemas.context; these are only the request and response envelopes."""

from __future__ import annotations

from pydantic import Field
from textstyle_core.schemas import CaseSnapshot
from textstyle_core.schemas.context import ContactsResult, ThreadResult
from textstyle_core.schemas.evidence import DIGEST_ID_PATTERN, MessageRef

from .transport import EvidenceSourceStatus, _In, _Out


class ThreadRequest(_In):
    ref: MessageRef
    snapshot_id: str = Field(pattern=DIGEST_ID_PATTERN)
    """The snapshot the selection was made in (409 `snapshot_changed` if it moved on)."""


class CaseThreadResponse(_Out):
    """The selected message's thread inside its exhibit (metadata only, never message text)."""

    snapshot: CaseSnapshot
    sources: list[EvidenceSourceStatus]
    result: ThreadResult


class CaseContactsResponse(_Out):
    """Exhibit-scoped contact records and explicit call records of the scoped exhibits."""

    snapshot: CaseSnapshot
    sources: list[EvidenceSourceStatus]
    result: ContactsResult
