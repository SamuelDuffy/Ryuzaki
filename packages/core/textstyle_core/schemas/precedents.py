"""Corpus manifest for the published-precedent explorer (review roadmap ER01).

A corpus is a directory holding `manifest.json` plus one JSON file per decision. The manifest
records, for every decision, where it came from and under which terms it may be redistributed.
A decision is bundled (indexed, searchable, served) only when its redistribution status is
"permitted" AND its licence id is on `COMPATIBLE_LICENSES`; anything else stays out of the bundle
and its text is never read. Decision text is published law, not case evidence, and is never
mixed into a case.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

PRECEDENT_CORPUS_SCHEMA_VERSION: Literal["precedent-corpus-v1"] = "precedent-corpus-v1"
DECISION_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$"
_SHA256 = r"^[0-9a-f]{64}$"
# Licences under which published text may be bundled and shown. Anything else is excluded.
COMPATIBLE_LICENSES: frozenset[str] = frozenset(
    {"CC0-1.0", "CC-BY-4.0", "CC-BY-SA-4.0", "public-domain", "OGL-UK-3.0"}
)
_REL_FILE = re.compile(r"^[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*$")

Text = Annotated[str, StringConstraints(min_length=1, max_length=400)]


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SourceInfo(_Model):
    kind: Literal["official_publisher", "repository", "synthetic", "other"]
    description: Text
    uri: str | None = Field(default=None, max_length=1000)  # shown as text, never fetched
    retrieved_on: date


class LicenseInfo(_Model):
    license_id: Text
    redistribution: Literal["permitted", "not_permitted", "unknown"]
    terms: Text


class ManifestDecision(_Model):
    decision_id: str = Field(pattern=DECISION_ID_PATTERN)
    case_name: Text
    citation: Text
    court: Text
    jurisdiction: Text
    decided_on: date
    file: str = Field(max_length=300)  # relative to the corpus directory
    file_sha256: str = Field(pattern=_SHA256)
    source: SourceInfo
    license: LicenseInfo

    @model_validator(mode="after")
    def _relative_file(self) -> ManifestDecision:
        if not _REL_FILE.match(self.file) or ".." in self.file.split("/"):
            raise ValueError("file must be a relative path inside the corpus")
        return self


class CorpusManifest(_Model):
    schema_version: Literal["precedent-corpus-v1"]
    corpus_id: str = Field(pattern=DECISION_ID_PATTERN)
    description: Text
    decisions: tuple[ManifestDecision, ...] = Field(max_length=100_000)

    @model_validator(mode="after")
    def _unique_ids(self) -> CorpusManifest:
        ids = [d.decision_id for d in self.decisions]
        if len(ids) != len(set(ids)):
            raise ValueError("decision_id must be unique")
        return self


class DecisionParagraph(_Model):
    number: int = Field(ge=1, le=100_000)
    text: str = Field(min_length=1, max_length=20_000)


class DecisionFile(_Model):
    decision_id: str = Field(pattern=DECISION_ID_PATTERN)
    paragraphs: tuple[DecisionParagraph, ...] = Field(min_length=1, max_length=100_000)

    @model_validator(mode="after")
    def _numbers(self) -> DecisionFile:
        nums = [p.number for p in self.paragraphs]
        if len(nums) != len(set(nums)):
            raise ValueError("paragraph numbers must be unique")
        return self
