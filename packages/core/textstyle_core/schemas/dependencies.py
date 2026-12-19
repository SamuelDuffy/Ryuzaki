"""Evidence dependency graph contracts (roadmap ER09).

A case's exhibits, their derivatives and the analyses run on them are nodes. Relations say how
they depend on each other, and every relation names its basis: computed (with the method and
its version) or declared by the examiner (with the declaration and its audit position).

Relation kinds and their direction (`from_node` -> `to_node`):
- `duplicate_of`: identical bytes (equal intake SHA-256). The later exhibit points to the
  earliest one with those bytes. Observed fact.
- `derived_from`: the derived node points to its source. Either a stored derivative of an
  exhibit (RP01 `DerivativeRef`: OCR, transcript, preview, redaction) or an examiner-declared
  link between two exhibits.
- `shares_content`: verified copied passages between two message exhibits (Phase 03 reuse,
  templates excluded), lower exhibit first. It is a candidate relation: it does NOT merge
  sources, because a quoted passage does not make two exports one source.
- `input_to`: an exhibit was an input of an analysis (a comparison run from the case), on one
  side.

Distinct sources: duplicates are one source; a derived node counts as the source(s) it derives
from, transitively. Counting follows the upstream roots, so two derivatives of one exhibit
count once and an unrelated exhibit stays separate. Counts are given twice, with their basis:
computed relations only, and computed plus the examiner's active declarations.

Nothing here holds message text, record values, filenames or account names: nodes are exhibit
labels, refs, digests and comparison ids.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .artifacts import ArtifactKind, ArtifactRef, WholeLocator
from .evidence import (
    DIGEST_ID_PATTERN,
    EVIDENCE_FILE_ID_PATTERN,
    AnalysisResult,
    CaseSnapshot,
    ObservationClass,
    _Frozen,
)

DEPENDENCY_FEATURE = "evidence_dependencies"
DEPENDENCIES_PAYLOAD_VERSION: Literal["dependencies-v1"] = "dependencies-v1"
DEPENDENCY_NODES_MAX = 2000
DEPENDENCY_RELATIONS_MAX = 20000
NODE_ID_MAX = 80

DependencyNodeKind = Literal["exhibit", "derivative", "analysis"]
RelationKind = Literal["duplicate_of", "derived_from", "shares_content", "input_to"]
BasisKind = Literal["computed", "examiner_declared"]
DerivedKind = Literal["text_ocr", "text_transcript", "preview", "redacted", "copy", "other"]
"""The RP01 `DerivativeRef` kinds, plus `copy` (a re-export or forwarded copy) and `other` for
examiner-declared links between exhibits."""
DeclarationBasis = Literal["acquisition_record", "case_documents", "examiner_knowledge", "other"]
"""Why the examiner declares a link (a code: free text stays out of the graph and the trail)."""
ComputedMethod = Literal["identical_sha256", "derivative_store", "text_reuse", "comparison_inputs"]
SourceCountBasis = Literal["computed_only", "computed_and_declared"]
DeclarationState = Literal["active", "stale", "withdrawn"]
DeclarationStaleReason = Literal["source_deleted", "revision_incompatible"]
AnalysisSide = Literal["questioned", "known"]


class RelationBasis(_Frozen):
    """Where a relation comes from. Computed: the method and its version. Declared: the
    examiner's declaration, its basis code and the audit position that recorded it."""

    kind: BasisKind
    observation_class: ObservationClass
    method: ComputedMethod | None = None
    method_version: str | None = Field(default=None, min_length=1, max_length=40)
    declaration_id: str | None = Field(default=None, pattern=DIGEST_ID_PATTERN)
    declared_basis: DeclarationBasis | None = None
    audit_seq: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _check(self) -> RelationBasis:
        computed = self.kind == "computed"
        if computed != (self.method is not None and self.method_version is not None):
            raise ValueError("a computed relation names its method and version, only it")
        if (not computed) != (self.declaration_id is not None and self.declared_basis is not None):
            raise ValueError("a declared relation names its declaration and basis, only it")
        if (not computed) and self.observation_class != "examiner_assertion":
            raise ValueError("a declared relation is an examiner assertion")
        return self


class DependencyNode(_Frozen):
    """One exhibit, derivative or analysis. `sources` are the upstream source ids (exhibit
    labels) the node counts as; `sources_computed` the same using computed relations only."""

    node_id: str = Field(min_length=1, max_length=NODE_ID_MAX)
    kind: DependencyNodeKind
    file_id: str | None = Field(default=None, pattern=EVIDENCE_FILE_ID_PATTERN)
    """exhibit and derivative: the exhibit (a derivative's parent)."""
    ref: ArtifactRef | None = None
    """exhibit: the whole exhibit at its current revision; derivative: the parent with its
    `DerivativeRef`. None for an analysis."""
    artifact_kind: ArtifactKind | None = None
    analysis_id: str | None = Field(default=None, min_length=1, max_length=64)
    """analysis: the comparison's job id."""
    sources: tuple[str, ...] = ()
    sources_computed: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> DependencyNode:
        if self.kind == "analysis":
            if self.analysis_id is None or self.ref is not None or self.file_id is not None:
                raise ValueError("an analysis node names its analysis only")
            return self
        if self.ref is None or self.file_id != self.ref.file_id or self.analysis_id is not None:
            raise ValueError("an exhibit or derivative node carries its exhibit's ref")
        if (self.kind == "derivative") != (self.ref.derivative is not None):
            raise ValueError("only a derivative node's ref names a derivative")
        if not self.sources or not self.sources_computed:
            raise ValueError("an exhibit or derivative counts as at least one source")
        return self


class ContentShare(_Frozen):
    """What a `shares_content` relation rests on (counts of verified reuse pairs, no text)."""

    n_pairs: int = Field(ge=1)
    n_exact: int = Field(ge=0)
    n_normalized: int = Field(ge=0)
    n_near_copy: int = Field(ge=0)
    partial_recall: bool
    """The reuse search skipped postings or hit its budget: pairs may be missing."""

    @model_validator(mode="after")
    def _check(self) -> ContentShare:
        if self.n_exact + self.n_normalized + self.n_near_copy != self.n_pairs:
            raise ValueError("the class counts add up to the pairs")
        return self


class DependencyRelation(_Frozen):
    relation_id: str = Field(pattern=DIGEST_ID_PATTERN)
    kind: RelationKind
    from_node: str = Field(min_length=1, max_length=NODE_ID_MAX)
    to_node: str = Field(min_length=1, max_length=NODE_ID_MAX)
    basis: RelationBasis
    derived_kind: DerivedKind | None = None
    """derived_from only."""
    content: ContentShare | None = None
    """shares_content only."""
    side: AnalysisSide | None = None
    """input_to only."""

    @model_validator(mode="after")
    def _check(self) -> DependencyRelation:
        if self.from_node == self.to_node:
            raise ValueError("a relation joins two nodes")
        if (self.kind == "derived_from") != (self.derived_kind is not None):
            raise ValueError("only derived_from states a derived kind")
        if (self.kind == "shares_content") != (self.content is not None):
            raise ValueError("only shares_content carries content counts")
        if (self.kind == "input_to") != (self.side is not None):
            raise ValueError("only input_to names a side")
        if self.basis.kind == "examiner_declared" and self.kind != "derived_from":
            raise ValueError("the examiner declares derived_from links only")
        return self


class SourceCount(_Frozen):
    """Distinct upstream sources among the case's exhibits, on one basis."""

    basis: SourceCountBasis
    n_exhibits: int = Field(ge=0)
    n_distinct_sources: int = Field(ge=0)
    relations_used: tuple[RelationKind, ...]
    n_declarations_used: int = Field(ge=0)

    @model_validator(mode="after")
    def _check(self) -> SourceCount:
        if self.n_distinct_sources > self.n_exhibits:
            raise ValueError("there are never more sources than exhibits")
        if self.n_exhibits and not self.n_distinct_sources:
            raise ValueError("exhibits count as at least one source")
        if self.basis == "computed_only" and self.n_declarations_used:
            raise ValueError("a computed-only count uses no declaration")
        return self


class AnalysisInputs(_Frozen):
    """One analysis's inputs and the distinct sources behind them (declarations included)."""

    node_id: str = Field(min_length=1, max_length=NODE_ID_MAX)
    analysis_id: str = Field(min_length=1, max_length=64)
    questioned: tuple[str, ...]
    known: tuple[str, ...]
    """Input exhibits per side (labels as recorded with the comparison)."""
    missing_inputs: tuple[str, ...] = ()
    """Recorded inputs that are no longer in the case."""
    n_distinct_sources: int = Field(ge=0)
    shared_sources: tuple[str, ...] = ()
    """Sources that both sides depend on (non-empty: the sides are not independent)."""


class DependencyDeclaration(_Frozen):
    """An examiner's "derived from" link between two whole exhibits, bound to their exact
    revisions. `stale` when either exhibit was deleted or changed since; it is then kept for
    the record but not used."""

    declaration_id: str = Field(pattern=DIGEST_ID_PATTERN)
    derived: ArtifactRef
    source: ArtifactRef
    derived_kind: DerivedKind
    basis: DeclarationBasis
    declared_seq: int = Field(ge=0)
    state: DeclarationState
    stale_reason: DeclarationStaleReason | None = None
    withdrawn_seq: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _check(self) -> DependencyDeclaration:
        if (self.state == "stale") != (self.stale_reason is not None):
            raise ValueError("only a stale declaration says why")
        if (self.state == "withdrawn") != (self.withdrawn_seq is not None):
            raise ValueError("only a withdrawn declaration has its withdrawal position")
        return self


class DependencyDeclarationRequest(_Frozen):
    """Declare that `derived` (a whole exhibit) was derived from `source` (a whole exhibit)."""

    derived: ArtifactRef
    source: ArtifactRef
    derived_kind: DerivedKind
    basis: DeclarationBasis

    @model_validator(mode="after")
    def _check(self) -> DependencyDeclarationRequest:
        if not (
            isinstance(self.derived.locator, WholeLocator)
            and isinstance(self.source.locator, WholeLocator)
            and self.derived.derivative is None
            and self.source.derivative is None
        ):
            raise ValueError("a declared link joins two whole exhibits")
        return self


class DependencyPayload(_Frozen):
    """The dependency feature's payload inside `AnalysisResult`."""

    payload_version: Literal["dependencies-v1"] = DEPENDENCIES_PAYLOAD_VERSION
    nodes: tuple[DependencyNode, ...] = Field(max_length=DEPENDENCY_NODES_MAX)
    relations: tuple[DependencyRelation, ...] = Field(max_length=DEPENDENCY_RELATIONS_MAX)
    source_counts: tuple[SourceCount, ...] = Field(min_length=2, max_length=2)
    """`computed_only`, then `computed_and_declared`."""
    analyses: tuple[AnalysisInputs, ...] = ()
    declarations: tuple[DependencyDeclaration, ...] = ()
    """Active and stale declarations (withdrawn ones stay in the audit trail)."""
    derivative_store: Literal["available", "not_installed"]
    """`not_installed`: this build keeps no derivative store, so no stored derivative is read."""
    reuse_status: Literal["searched", "partial", "no_message_exhibits", "unavailable"]
    limits: str

    @model_validator(mode="after")
    def _check(self) -> DependencyPayload:
        ids = [n.node_id for n in self.nodes]
        if len(set(ids)) != len(ids):
            raise ValueError("node ids are unique")
        known = set(ids)
        if any(r.from_node not in known or r.to_node not in known for r in self.relations):
            raise ValueError("a relation joins listed nodes")
        if tuple(c.basis for c in self.source_counts) != ("computed_only", "computed_and_declared"):
            raise ValueError("source counts are computed-only, then with declarations")
        return self


class DependencyResult(AnalysisResult):
    """`AnalysisResult` with the dependency payload typed (same JSON and `result_id`)."""

    payload: DependencyPayload  # type: ignore[assignment]


class CaseDependenciesResponse(_Frozen):
    snapshot: CaseSnapshot
    result: DependencyResult
