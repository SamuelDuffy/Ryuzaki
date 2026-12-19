"""Decision record of a precedents corpus (review roadmap ER01).

The corpus manifest, per-source rights and loader are the shared reference-corpus tooling
(`textstyle_core.schemas.reference_corpus`, `textstyle_core.reference_corpus`, corpus_kind
"precedents"). Each decision is one record whose `record_id` equals its `source_id`, so the
manifest's rights entry for that source decides whether it may be bundled. Decision text is
published law, not case evidence, and is never mixed into a case.
"""

from __future__ import annotations

import re
from datetime import date

from pydantic import BaseModel, ConfigDict, Field, field_validator

RECORD_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$"
# Licences under which published text may be bundled and shown. Anything else is excluded.
COMPATIBLE_LICENSES: frozenset[str] = frozenset(
    {"CC0-1.0", "CC-BY-4.0", "CC-BY-SA-4.0", "public-domain", "OGL-UK-3.0"}
)
_REL_FILE = re.compile(r"^[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*$")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DecisionParagraph(_Strict):
    number: int = Field(ge=1, le=100_000)
    text: str = Field(min_length=1, max_length=20_000)


class DecisionRecord(_Strict):
    record_id: str = Field(pattern=RECORD_ID_PATTERN)
    source_id: str
    case_name: str = Field(min_length=1, max_length=400)
    citation: str = Field(min_length=1, max_length=400)
    court: str = Field(min_length=1, max_length=400)
    jurisdiction: str = Field(min_length=1, max_length=400)
    decided_on: date
    license_id: str = Field(min_length=1, max_length=100)
    source_uri: str | None = Field(default=None, max_length=1000)  # shown as text, never fetched
    source_pointer: str = Field(max_length=300)  # path of the original decision file, in the corpus
    retrieved_on: date
    paragraphs: tuple[DecisionParagraph, ...] = Field(min_length=1, max_length=100_000)

    @field_validator("source_pointer")
    @classmethod
    def _relative(cls, v: str) -> str:
        if not _REL_FILE.match(v) or ".." in v.split("/"):
            raise ValueError("source_pointer must be a relative path inside the corpus")
        return v

    @field_validator("paragraphs")
    @classmethod
    def _unique(cls, v: tuple[DecisionParagraph, ...]) -> tuple[DecisionParagraph, ...]:
        if len({p.number for p in v}) != len(v):
            raise ValueError("paragraph numbers must be unique")
        return v
