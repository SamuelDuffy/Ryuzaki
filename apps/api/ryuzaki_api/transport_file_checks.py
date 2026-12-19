"""Wire types of the file-check routes (lane file-triage). The shared contract lives in
ryuzaki_core.schemas.file_checks; these are the response envelopes."""

from __future__ import annotations

from ryuzaki_core.schemas.evidence import CaseSnapshot
from ryuzaki_core.schemas.file_checks import FileChecksResult, HashSetInfo

from .transport import _Out


class FileChecksResponse(_Out):
    """Every exhibit and listed attachment of the case with its type check and hash matches."""

    snapshot: CaseSnapshot
    result: FileChecksResult


class HashSetsResponse(_Out):
    """The case's imported hash sets (metadata only: the hashes stay on this machine)."""

    hash_sets: list[HashSetInfo]
