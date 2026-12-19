"""Exhibit file names on the case manifest (full-site review follow-up).

`CaseManifest` (RP01, `manifest-v1`) names each exhibit by its snapshot entry only, so a
non-message exhibit had no file name in any list built from the manifest ("E19 Video").
`NamedCaseManifest` is that manifest unchanged plus one additive, separately versioned field,
`exhibit_files`: the file name each exhibit was added with, in exhibit order. `manifest-v1`
and its fields are not changed, and the field is optional, so a reader of `manifest-v1`
ignores it.

A file name is metadata the examiner supplied at intake, never content. While a review
session is active the name is blinded to the exhibit label plus extension like every other
filename the case returns (ER07 `session_view`).
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .artifacts import CaseManifest
from .evidence import EVIDENCE_FILE_ID_PATTERN, _Frozen

EXHIBIT_FILES_VERSION: Literal["exhibit-files-v1"] = "exhibit-files-v1"
FILENAME_MAX = 255


class ExhibitFile(_Frozen):
    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    filename: str = Field(max_length=FILENAME_MAX)
    """As uploaded (its last 255 characters); empty when the upload carried none."""


class ExhibitFiles(_Frozen):
    schema_version: Literal["exhibit-files-v1"] = EXHIBIT_FILES_VERSION
    files: tuple[ExhibitFile, ...]


class NamedCaseManifest(CaseManifest):
    """`manifest-v1` plus `exhibit_files` (additive, versioned on its own)."""

    exhibit_files: ExhibitFiles | None = None
    """Every exhibit's file name, in the manifest's exhibit order."""

    @model_validator(mode="after")
    def _names_match(self) -> NamedCaseManifest:
        if self.exhibit_files is not None and tuple(
            f.file_id for f in self.exhibit_files.files
        ) != tuple(x.source.file_id for x in self.exhibits):
            raise ValueError("exhibit files must follow the manifest's exhibits, in order")
        return self
