"""Versioned local reference corpus: the manifest shared by ER01 (precedents) and ER05 (method
failures), plus the ER05 failure record. New module (ER05); no hashed Phase 01 contract changes.

A corpus is a directory holding `manifest.json` and one records file. The manifest names every
source the records cite and carries a rights entry per source; the rights check lives in
`textstyle_core.reference_corpus`. Passages are quoted from published sources, never message text.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, model_validator

# What may be stored locally from a source: its metadata only, short excerpts, or the full text.
StoredForm = Literal["metadata_only", "excerpt", "full_text"]
RightsStatus = Literal["verified", "unverified"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SourceRights(_Strict):
    status: RightsStatus
    basis: str  # licence or permission that allows the stored form, in the curator's words
    stored_form: StoredForm
    verified_by: str | None = None
    verified_on: str | None = None  # ISO date

    @model_validator(mode="after")
    def _verified_needs_who_and_when(self) -> SourceRights:
        if self.status == "verified" and not (self.verified_by and self.verified_on):
            raise ValueError("verified rights need verified_by and verified_on")
        return self


class CorpusSource(_Strict):
    source_id: str
    title: str
    citation: str
    rights: SourceRights


class CorpusManifest(_Strict):
    corpus_id: str
    corpus_kind: Literal["precedents", "method_failures"]
    version: str
    records_file: str
    records_sha256: str
    synthetic: bool = False  # true for test fixtures: not real literature
    sources: list[CorpusSource]


# ---- ER05 failure record -------------------------------------------------------------------

IndependenceLabel = Literal[
    "original_study",
    "independent_replication",
    "reused_data",
    "same_investigators",
    "reused_data_and_investigators",
    "unknown",
]


class Condition(_Strict):
    factor: str  # e.g. "message_length", "topic_control"
    value: str  # e.g. "under_50_words", "same_topic"


class Passage(_Strict):
    passage_id: str
    locator: str  # section or page in the source
    text: str


class DatasetProvenance(_Strict):
    name: str
    provenance: str  # where the data came from and how it was assembled
    n_authors: int | None = None  # None = not reported by the source


class Independence(_Strict):
    label: IndependenceLabel
    original_study_id: str | None = None  # the record this one replicates
    shares_data: bool | None = None
    shares_investigators: bool | None = None
    basis: str

    @model_validator(mode="after")
    def _label_matches_flags(self) -> Independence:
        d, i = self.shares_data, self.shares_investigators
        expect: dict[str, bool] = {
            "independent_replication": d is False and i is False,
            "reused_data": d is True and i is not True,
            "same_investigators": i is True and d is not True,
            "reused_data_and_investigators": d is True and i is True,
            "unknown": d is None or i is None,
        }
        if self.label in expect and not expect[self.label]:
            raise ValueError(f"independence label {self.label!r} contradicts its flags")
        if self.label not in ("original_study", "unknown") and not self.original_study_id:
            raise ValueError("a replication label needs original_study_id")
        return self


class MethodFailure(_Strict):
    record_id: str
    kind: Literal["failure", "null_result"]
    method: str
    claim: str  # what the method was expected to do
    outcome: str  # what happened, in words; no metric values are invented here
    conditions: list[Condition]
    dataset: DatasetProvenance
    independence: Independence
    source_id: str
    passages: list[Passage]


class FailureSearchResult(_Strict):
    record: MethodFailure
    source_title: str
    source_citation: str
    rights_stored_form: StoredForm


class FailureSearchResponse(_Strict):
    corpus_id: str | None
    corpus_version: str | None
    synthetic: bool
    status: Literal["ok", "unavailable"]
    reason: str | None = None
    searched: int
    excluded_condition_mismatch: int
    excluded_condition_unstated: int
    results: list[FailureSearchResult]
