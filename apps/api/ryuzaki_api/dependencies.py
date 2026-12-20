"""Evidence dependency graph (roadmap ER09): sources, derivatives, duplicates and shared inputs.

- `GET /v1/cases/{case_id}/dependencies`: the case's exhibits, their stored derivatives and the
  comparisons run on them, with every relation's basis, and the distinct-source counts (computed
  only, and with the examiner's declarations), as an `AnalysisResult`
  (`evidence_dependencies`, `derived_measurement`) whose payload is a `DependencyPayload`.
- `POST /v1/cases/{case_id}/dependencies/declarations`: the examiner declares that one whole
  exhibit was derived from another. Both refs go through `resolve_ref` (a ref from another
  case is 422 `ref_other_case`; a deleted or changed exhibit 409). Audited
  `dependency_declared` with labels, ids and codes only.
- `DELETE .../declarations/{declaration_id}`: withdraw it (audited `dependency_withdrawn`).

Relations and their basis:
- duplicates: equal intake SHA-256 (`identical_sha256`, observed fact);
- derivatives: the RP04 derivative store (`derivative_store`, observed fact; revoked
  derivatives and those of an older exhibit revision are left out);
- copied content: verified Phase 03 reuse pairs across exhibits, templates excluded
  (`text_reuse` at its revision, algorithmic candidate); it never merges sources;
- comparison inputs: the exhibits recorded with each comparison run from the case
  (`comparison_inputs`, observed fact);
- examiner links: `examiner_declared`, examiner assertion. These are the links declared here,
  and the `transcode_of` declaration made when a video exhibit was added (BT02): a
  `derived_from` link of kind `copy` with basis code `other`. It belongs to the video's
  revision, so it is withdrawn only by replacing that exhibit, and it is not listed under
  `declarations`. A transcode whose original is not a video exhibit of the case is left out.

Declarations live in `<case_id>/dependencies.json` next to `case.json` (deleted with the case).
Message text is read only inside the request for the reuse search and dropped; no text, file
name or account name is returned, logged or audited.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Path as PathParam
from fastapi import Response
from ryuzaki_core.dependencies import DEPENDENCY_REVISION, upstream_sources
from ryuzaki_core.ingest import PARSER_VERSION, artifact_readers
from ryuzaki_core.ingest.projection import PROJECTION_REVISION
from ryuzaki_core.reuse import REUSE_REVISION, find_reuse
from ryuzaki_core.schemas.artifacts import (
    ArtifactKind,
    ArtifactRef,
    DerivativeRef,
    ImageLocator,
    WholeLocator,
)
from ryuzaki_core.schemas.dependencies import (
    DEPENDENCY_FEATURE,
    AnalysisInputs,
    CaseDependenciesResponse,
    ContentShare,
    DependencyDeclaration,
    DependencyDeclarationRequest,
    DependencyNode,
    DependencyPayload,
    DependencyRelation,
    DependencyResult,
    RelationBasis,
    RelationKind,
    SourceCount,
)
from ryuzaki_core.schemas.evidence import (
    DIGEST_ID_PATTERN,
    CaseSnapshot,
    CoverageCount,
    SnapshotSource,
    digest_id,
    exhibit_number,
)

from .audit import canonical, sha256_hex
from .case_manifest import resolve_ref
from .cases import (
    CASE_VERSION,
    CaseIdPath,
    CaseStore,
    Store,
    _audit_failed,
    _get,
    _write_atomic,
    artifact_entries,
    cases_router,
)
from .derivatives import records as derivative_records
from .errors import ApiError, error_responses
from .evidence_events import case_snapshot, load_scope, resolve_scope
from .reuse import REUSE_PARAMS, _scoped_messages, reuse_config
from .routes import Services, Svc

DeclarationIdPath = Annotated[str, PathParam(pattern=DIGEST_ID_PATTERN)]
DECLARATIONS_MAX = 500
METHOD_VERSIONS = {
    "identical_sha256": "sha256-v1",
    "derivative_store": "derivative-record-v1",
    "text_reuse": REUSE_REVISION,
    "comparison_inputs": CASE_VERSION,
}
LIMITS = (
    "Relations show how exhibits depend on each other, each with its basis. Identical bytes and "
    "stored derivatives are observed; copied passages are verified reuse candidates and do not "
    "merge sources; declared links are the examiner's statement. Distinct sources follow "
    "duplicates and derivations upstream only: a dependency not recorded here (an unrecorded "
    "copy, a common origin outside the case) is not detected. Comparison inputs are the "
    "exhibit labels recorded with each comparison, not their revisions. None of this is "
    "evidence of authorship or of who made a copy."
)


# -- the derivative store (RP04) --------------------------------------------------------------


@dataclass(frozen=True)
class StoredDerivative:
    derivative_id: str
    kind: str
    derivative_sha256: str
    file_id: str
    file_sha256: str
    parse_revision: str
    status: str


def stored_derivatives(store: CaseStore, case_id: str) -> list[StoredDerivative]:
    """The case's stored derivatives (RP04's store, read through its `records` only)."""
    return [
        StoredDerivative(
            r.derivative_id,
            r.kind,
            r.derivative_sha256,
            r.file_id,
            r.file_sha256,
            r.parse_revision,
            r.status,
        )
        for r in derivative_records(store, case_id)
    ]


# -- declarations -----------------------------------------------------------------------------


def _declarations_path(store: CaseStore, case_id: str) -> Path:
    return store._case_dir(case_id) / "dependencies.json"


def read_declarations(store: CaseStore, case_id: str) -> list[dict[str, Any]]:
    try:
        raw = _declarations_path(store, case_id).read_bytes()
    except FileNotFoundError:
        return []
    out: list[dict[str, Any]] = json.loads(raw)
    return out


def _write_declarations(store: CaseStore, case_id: str, entries: list[dict[str, Any]]) -> None:
    _write_atomic(_declarations_path(store, case_id), json.dumps(entries).encode())


def _declaration(
    entry: dict[str, Any], current: dict[str, SnapshotSource]
) -> DependencyDeclaration:
    """A stored declaration with its state against the current snapshot."""
    derived = ArtifactRef.model_validate(entry["derived"])
    source = ArtifactRef.model_validate(entry["source"])
    state: Literal["active", "stale", "withdrawn"] = "active"
    reason: Literal["source_deleted", "revision_incompatible"] | None = None
    if entry.get("withdrawn_seq") is not None:
        state = "withdrawn"
    else:
        for ref in (derived, source):
            src = current.get(ref.file_id)
            if src is None:
                state, reason = "stale", "source_deleted"
                break
            if (src.file_sha256, src.parse_revision) != (ref.file_sha256, ref.parse_revision):
                state, reason = "stale", "revision_incompatible"
                break
    return DependencyDeclaration(
        declaration_id=entry["declaration_id"],
        derived=derived,
        source=source,
        derived_kind=entry["derived_kind"],
        basis=entry["basis"],
        declared_seq=entry["declared_seq"],
        state=state,
        stale_reason=reason,
        withdrawn_seq=entry.get("withdrawn_seq"),
    )


# -- building the graph -----------------------------------------------------------------------


def _basis(method: str, observation_class: Any) -> RelationBasis:
    return RelationBasis(
        kind="computed",
        observation_class=observation_class,
        method=method,
        method_version=METHOD_VERSIONS[method],
    )


def _relation(
    kind: RelationKind, a: str, b: str, basis: RelationBasis, **extra: Any
) -> DependencyRelation:
    rel = DependencyRelation(
        relation_id="0" * 32, kind=kind, from_node=a, to_node=b, basis=basis, **extra
    )
    rid = digest_id(rel.model_dump(mode="json", exclude={"relation_id"}))
    return rel.model_copy(update={"relation_id": rid})


def _node_key(node_id: str) -> tuple[int, str]:
    return exhibit_number(node_id.split(":", 1)[0]), node_id


def _kinds(case: dict[str, Any]) -> dict[str, ArtifactKind]:
    out: dict[str, ArtifactKind] = {f["file_id"]: "message" for f in case["files"]}
    for a in artifact_entries(case):
        out[a["file_id"]] = artifact_readers.READERS[a["reader"]].artifact_kind
    return out


@dataclass
class _Reuse:
    status: Literal["searched", "partial", "no_message_exhibits", "unavailable"]
    pairs: dict[tuple[str, str], dict[str, int]]
    partial_recall: bool = False


def _reuse(svc: Services, store: CaseStore, case: dict[str, Any]) -> _Reuse:
    """Cross-exhibit verified reuse pairs (templates excluded), counted per exhibit pair."""
    if not case["files"]:
        return _Reuse("no_message_exhibits", {})
    _, scope = resolve_scope(case, None, None, None, start=None, end=None, undated="include")
    try:
        loaded, available = load_scope(svc, store, case, scope)
    except ApiError:
        return _Reuse("unavailable", {})
    events, texts, _ = _scoped_messages(available, lambda _e: True)
    f = find_reuse(texts, REUSE_PARAMS, None)
    del texts  # text stays inside the request
    pairs: dict[tuple[str, str], dict[str, int]] = defaultdict(
        lambda: {"exact": 0, "normalized": 0, "near_copy": 0}
    )
    for x, h in enumerate(f.hits):
        gx = f.hit_groups.get(x)
        if gx is not None and f.groups[gx].template:
            continue
        a, b = events[h.a].ref.file_id, events[h.b].ref.file_id
        if a == b:
            continue
        key = (a, b) if exhibit_number(a) < exhibit_number(b) else (b, a)
        pairs[key][h.match_class] += 1
    partial = bool(f.work.partial_reasons)
    status: Literal["searched", "partial"] = (
        "partial" if partial or len(available) < len(loaded) else "searched"
    )
    return _Reuse(status, dict(pairs), partial)


@dataclass
class _Graph:
    """The graph as it is built: nodes waiting for their sources, relations, and the upstream
    edges (computed and declared) that source counting follows."""

    case_id: str
    current: dict[str, SnapshotSource]
    kinds: dict[str, ArtifactKind]
    refs: dict[str, ArtifactRef] = field(default_factory=dict)
    pending: dict[str, dict[str, Any]] = field(default_factory=dict)
    relations: list[DependencyRelation] = field(default_factory=list)
    computed_edges: list[tuple[str, str]] = field(default_factory=list)
    declared_edges: list[tuple[str, str]] = field(default_factory=list)
    computed_kinds: set[RelationKind] = field(default_factory=set)

    def add_exhibits(self, snapshot: CaseSnapshot) -> None:
        for s in snapshot.sources:
            ref = ArtifactRef(
                case_id=self.case_id,
                file_id=s.file_id,
                file_sha256=s.file_sha256,
                parse_revision=s.parse_revision,
                locator=WholeLocator(),
            )
            self.refs[s.file_id] = ref
            self._node(s.file_id, "exhibit", s.file_id, ref)

    def _node(self, nid: str, kind: str, file_id: str, ref: ArtifactRef) -> None:
        self.pending[nid] = {
            "node_id": nid,
            "kind": kind,
            "file_id": file_id,
            "ref": ref,
            "artifact_kind": self.kinds.get(file_id),
        }

    def add_duplicates(self, snapshot: CaseSnapshot) -> None:
        """Identical bytes: every later exhibit points to the earliest with the same digest."""
        by_sha: dict[str, list[str]] = defaultdict(list)
        for s in snapshot.sources:
            by_sha[s.file_sha256].append(s.file_id)
        basis = _basis("identical_sha256", "observed_fact")
        for first, *rest in by_sha.values():
            for later in rest:
                self.relations.append(_relation("duplicate_of", later, first, basis))
                self.computed_edges += [(later, first), (first, later)]
                self.computed_kinds.add("duplicate_of")

    def add_derivatives(self, stored: Sequence[StoredDerivative]) -> None:
        """Stored derivatives of an exhibit's current revision (revoked ones left out)."""
        for d in stored:
            src = self.current.get(d.file_id)
            if (
                d.status == "revoked"
                or src is None
                or (src.file_sha256, src.parse_revision) != (d.file_sha256, d.parse_revision)
                or d.kind not in _DERIVATIVE_KINDS
            ):
                continue
            nid = f"{d.file_id}:d:{d.derivative_id}"
            image = self.kinds.get(d.file_id) == "image"
            ref = self.refs[d.file_id].model_copy(
                update={
                    "locator": ImageLocator() if image else WholeLocator(),
                    "derivative": DerivativeRef(
                        derivative_id=d.derivative_id,
                        kind=d.kind,
                        derivative_sha256=d.derivative_sha256,
                    ),
                }
            )
            self._node(nid, "derivative", d.file_id, ref)
            basis = _basis("derivative_store", "observed_fact")
            self.relations.append(
                _relation("derived_from", nid, d.file_id, basis, derived_kind=d.kind)
            )
            self.computed_edges.append((nid, d.file_id))
            self.computed_kinds.add("derived_from")

    def add_declarations(self, active: Sequence[DependencyDeclaration]) -> None:
        for x in active:
            basis = RelationBasis(
                kind="examiner_declared",
                observation_class="examiner_assertion",
                declaration_id=x.declaration_id,
                declared_basis=x.basis,
                audit_seq=x.declared_seq,
            )
            a, b = x.derived.file_id, x.source.file_id
            self.relations.append(
                _relation("derived_from", a, b, basis, derived_kind=x.derived_kind)
            )
            self.declared_edges.append((a, b))

    def add_transcodes(self, links: Sequence[tuple[str, str]]) -> None:
        """Intake `transcode_of` declarations (derived video, its original)."""
        for a, b in links:
            declaration_id = digest_id(
                {
                    "intake_declaration": "transcode_of",
                    "derived": self.refs[a].model_dump(mode="json"),
                    "source": self.refs[b].model_dump(mode="json"),
                }
            )
            basis = RelationBasis(
                kind="examiner_declared",
                observation_class="examiner_assertion",
                declaration_id=declaration_id,
                declared_basis="other",
            )
            self.relations.append(_relation("derived_from", a, b, basis, derived_kind="copy"))
            self.declared_edges.append((a, b))

    def add_reuse(self, reuse: _Reuse) -> None:
        """Copied content (Phase 03 reuse) between exhibits: never merges sources."""
        basis = _basis("text_reuse", "algorithmic_candidate")
        for (a, b), counts in sorted(
            reuse.pairs.items(), key=lambda t: (_node_key(t[0][0]), _node_key(t[0][1]))
        ):
            content = ContentShare(
                n_pairs=sum(counts.values()),
                n_exact=counts["exact"],
                n_normalized=counts["normalized"],
                n_near_copy=counts["near_copy"],
                partial_recall=reuse.partial_recall,
            )
            self.relations.append(_relation("shares_content", a, b, basis, content=content))

    def nodes(self) -> tuple[dict[str, DependencyNode], dict[str, tuple[str, ...]], int]:
        """Exhibit and derivative nodes with their sources, the with-declarations source table,
        and the computed-only distinct-source count."""
        order = sorted(self.pending, key=_node_key)
        computed = upstream_sources(order, self.computed_edges, _node_key)
        declared = upstream_sources(order, self.computed_edges + self.declared_edges, _node_key)
        nodes = {
            nid: DependencyNode(
                **self.pending[nid], sources=declared[nid], sources_computed=computed[nid]
            )
            for nid in order
        }
        return nodes, declared, len({r for fid in self.current for r in computed[fid]})

    def add_analyses(
        self, comparisons: Sequence[dict[str, Any]], sources: dict[str, tuple[str, ...]]
    ) -> tuple[list[DependencyNode], list[AnalysisInputs]]:
        """Comparisons run from the case: their recorded input exhibits per side."""
        nodes: dict[str, DependencyNode] = {}
        out: list[AnalysisInputs] = []
        basis = _basis("comparison_inputs", "observed_fact")
        for c in comparisons:
            aid = f"C:{c['job_id']}"
            if aid in nodes:
                continue
            nodes[aid] = DependencyNode(node_id=aid, kind="analysis", analysis_id=c["job_id"])
            questioned = (c["questioned"]["file_id"],)
            known = tuple(dict.fromkeys(k["file_id"] for k in c["known"]))
            got: dict[str, set[str]] = {}
            for side, fids in (("questioned", questioned), ("known", known)):
                present = [f for f in fids if f in self.current]
                for fid in present:
                    self.relations.append(_relation("input_to", fid, aid, basis, side=side))
                got[side] = {r for f in present for r in sources[f]}
            missing = {f for f in (*questioned, *known) if f not in self.current}
            out.append(
                AnalysisInputs(
                    node_id=aid,
                    analysis_id=c["job_id"],
                    questioned=questioned,
                    known=known,
                    missing_inputs=tuple(sorted(missing, key=exhibit_number)),
                    n_distinct_sources=len(got["questioned"] | got["known"]),
                    shared_sources=tuple(
                        sorted(got["questioned"] & got["known"], key=exhibit_number)
                    ),
                )
            )
        return list(nodes.values()), out


_DERIVATIVE_KINDS = ("text_ocr", "text_transcript", "preview", "redacted")
_VIDEO_READER = "mp4_timing"


def intake_transcodes(
    case: dict[str, Any], current: dict[str, SnapshotSource]
) -> list[tuple[str, str]]:
    """(transcode, original) for every video exhibit declared at intake as a transcode of
    another video exhibit still in the case, in exhibit order."""
    videos = {a["file_id"]: a for a in artifact_entries(case) if a.get("reader") == _VIDEO_READER}
    out: list[tuple[str, str]] = []
    for fid, a in videos.items():
        original = (a.get("declaration") or {}).get("transcode_of")
        if fid in current and original in videos and original in current and original != fid:
            out.append((fid, original))
    return sorted(out, key=lambda t: _node_key(t[0]))


def _config_sha256() -> str:
    return sha256_hex(
        canonical(
            {
                "dependencies": DEPENDENCY_REVISION,
                "methods": METHOD_VERSIONS,
                "reuse": reuse_config().model_dump(mode="json"),
                "projection": PROJECTION_REVISION,
                "parser_version": PARSER_VERSION,
            }
        )
    )


def build_dependencies(
    svc: Services, store: CaseStore, case: dict[str, Any], snapshot: CaseSnapshot
) -> DependencyResult:
    """The case's dependency graph on its current snapshot (no side effects)."""
    case_id = case["case_id"]
    g = _Graph(case_id, {s.file_id: s for s in snapshot.sources}, _kinds(case))
    g.add_exhibits(snapshot)
    g.add_duplicates(snapshot)
    stored = stored_derivatives(store, case_id)
    g.add_derivatives(stored)
    declarations = [_declaration(e, g.current) for e in read_declarations(store, case_id)]
    shown = [x for x in declarations if x.state != "withdrawn"]
    active = [x for x in shown if x.state == "active"]
    g.add_declarations(active)
    transcodes = intake_transcodes(case, g.current)
    g.add_transcodes(transcodes)
    reuse = _reuse(svc, store, case)
    g.add_reuse(reuse)
    nodes, sources, n_computed = g.nodes()
    analysis_nodes, analyses = g.add_analyses(case.get("comparisons", []), sources)
    n_exhibits = len(snapshot.sources)
    n_declared = len(active) + len(transcodes)
    declared_kinds: set[RelationKind] = {"derived_from"} if n_declared else set()
    payload = DependencyPayload(
        nodes=(*nodes.values(), *analysis_nodes),
        relations=tuple(g.relations),
        source_counts=(
            SourceCount(
                basis="computed_only",
                n_exhibits=n_exhibits,
                n_distinct_sources=n_computed,
                relations_used=tuple(sorted(g.computed_kinds)),
                n_declarations_used=0,
            ),
            SourceCount(
                basis="computed_and_declared",
                n_exhibits=n_exhibits,
                n_distinct_sources=len({r for fid in g.current for r in sources[fid]}),
                relations_used=tuple(sorted(g.computed_kinds | declared_kinds)),
                n_declarations_used=n_declared,
            ),
        ),
        analyses=tuple(analyses),
        declarations=tuple(shown),
        reuse_status=reuse.status,
        limits=LIMITS,
    )
    reasons = {"partial": ["reuse_partial"], "unavailable": ["reuse_unavailable"]}.get(
        reuse.status, []
    )
    status: Any = "partial" if reasons else "ready"
    if not n_exhibits:
        status, reasons = "insufficient", ["no_exhibits"]
    n_derivatives = sum(n.kind == "derivative" for n in nodes.values())
    return DependencyResult.seal(  # type: ignore[return-value]
        feature=DEPENDENCY_FEATURE,
        feature_revision=DEPENDENCY_REVISION,
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=resolve_scope(case, None, None, None, start=None, end=None, undated="include")[1],
        config_sha256=_config_sha256(),
        status=status,
        reasons=tuple(reasons),
        observation_class="derived_measurement",
        coverage=(
            CoverageCount(name="exhibits", count=n_exhibits, unit="exhibits"),
            CoverageCount(name="derivatives", count=n_derivatives, unit="derivatives"),
            CoverageCount(name="declarations_active", count=len(active), unit="declarations"),
            CoverageCount(
                name="declarations_stale", count=len(shown) - len(active), unit="declarations"
            ),
            CoverageCount(name="analyses", count=len(analyses), unit="comparisons"),
        ),
        payload=payload,
    )


def exhibit_sources(
    store: CaseStore, case: dict[str, Any], snapshot: CaseSnapshot
) -> dict[str, tuple[str, ...]]:
    """Each exhibit's distinct upstream sources (computed relations plus the examiner's active
    declarations), as the graph counts them. Copied content never merges sources, so the reuse
    search is not run (Phase 08 reads this per exhibit)."""
    g = _Graph(case["case_id"], {s.file_id: s for s in snapshot.sources}, _kinds(case))
    g.add_exhibits(snapshot)
    g.add_duplicates(snapshot)
    g.add_derivatives(stored_derivatives(store, case["case_id"]))
    declared = [_declaration(e, g.current) for e in read_declarations(store, case["case_id"])]
    g.add_declarations([x for x in declared if x.state == "active"])
    _, sources, _ = g.nodes()
    return {fid: sources[fid] for fid in g.current}


# -- routes -----------------------------------------------------------------------------------


@cases_router.get(
    "/{case_id}/dependencies",
    response_model=CaseDependenciesResponse,
    responses=error_responses(400, 404),
    summary="Sources, derivatives, duplicates and shared inputs, with distinct-source counts",
)
def case_dependencies(
    case_id: CaseIdPath, response: Response, svc: Svc, store: Store
) -> CaseDependenciesResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot = case_snapshot(case)
    return CaseDependenciesResponse(
        snapshot=snapshot, result=build_dependencies(svc, store, case, snapshot)
    )


def _storage_failed() -> ApiError:
    return ApiError(500, "storage_failed", "The declaration could not be saved.")


def _upstream_of(start: str, edges: Sequence[tuple[str, str]]) -> set[str]:
    up: dict[str, list[str]] = defaultdict(list)
    for a, b in edges:
        up[a].append(b)
    seen, todo = {start}, [start]
    while todo:
        for w in up[todo.pop()]:
            if w not in seen:
                seen.add(w)
                todo.append(w)
    return seen


@cases_router.post(
    "/{case_id}/dependencies/declarations",
    status_code=201,
    response_model=DependencyDeclaration,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Declare that one whole exhibit was derived from another (examiner assertion)",
)
def declare_dependency(
    case_id: CaseIdPath, body: DependencyDeclarationRequest, svc: Svc, store: Store
) -> DependencyDeclaration:
    case = _get(store, case_id)
    resolve_ref(svc, store, case, body.derived)
    resolve_ref(svc, store, case, body.source)
    if body.derived.file_id == body.source.file_id:
        raise ApiError(422, "self_dependency", "An exhibit can't be derived from itself.")
    snapshot = case_snapshot(case)
    current = {s.file_id: s for s in snapshot.sources}
    with store._lock:
        entries = read_declarations(store, case_id)
        live = [_declaration(e, current) for e in entries]
        active = [x for x in live if x.state == "active"]
        links = [(x.derived.file_id, x.source.file_id) for x in active]
        links += intake_transcodes(case, current)
        if any({a, b} == {body.derived.file_id, body.source.file_id} for a, b in links):
            raise ApiError(409, "already_declared", "These exhibits are already linked.")
        if len(entries) >= DECLARATIONS_MAX:
            raise ApiError(409, "declarations_full", "This case holds no more declarations.")
        edges = list(links)
        by_sha: dict[str, list[str]] = defaultdict(list)
        for s in snapshot.sources:
            by_sha[s.file_sha256].append(s.file_id)
        for same in by_sha.values():
            edges += [(a, b) for a in same for b in same if a != b]
        if body.derived.file_id in _upstream_of(body.source.file_id, edges):
            raise ApiError(
                422, "dependency_cycle", "The source already depends on the derived exhibit."
            )
        declaration_id = digest_id(
            {
                "derived": body.derived.model_dump(mode="json"),
                "source": body.source.model_dump(mode="json"),
                "n": len(entries),
            }
        )
        try:
            entry_audit = store.record(
                case_id,
                "dependency_declared",
                file_id=body.derived.file_id,
                source_file_id=body.source.file_id,
                declaration_id=declaration_id,
                derived_kind=body.derived_kind,
                declared_basis=body.basis,
            )
        except OSError:
            raise _audit_failed() from None
        entry = {
            "declaration_id": declaration_id,
            "derived": body.derived.model_dump(mode="json"),
            "source": body.source.model_dump(mode="json"),
            "derived_kind": body.derived_kind,
            "basis": body.basis,
            "declared_seq": entry_audit["seq"],
        }
        try:
            _write_declarations(store, case_id, [*entries, entry])
        except OSError:
            raise _storage_failed() from None
    return _declaration(entry, current)


@cases_router.delete(
    "/{case_id}/dependencies/declarations/{declaration_id}",
    status_code=204,
    responses=error_responses(400, 404, 500),
    summary="Withdraw a declared derived-from link (kept in the audit trail)",
)
def withdraw_dependency(
    case_id: CaseIdPath, declaration_id: DeclarationIdPath, store: Store
) -> Response:
    _get(store, case_id)
    with store._lock:
        entries = read_declarations(store, case_id)
        entry = next(
            (
                e
                for e in entries
                if e["declaration_id"] == declaration_id and e.get("withdrawn_seq") is None
            ),
            None,
        )
        if entry is None:
            raise ApiError(404, "declaration_not_found", "No active declaration has that id.")
        try:
            rec = store.record(
                case_id,
                "dependency_withdrawn",
                file_id=entry["derived"]["file_id"],
                source_file_id=entry["source"]["file_id"],
                declaration_id=declaration_id,
            )
        except OSError:
            raise _audit_failed() from None
        entry["withdrawn_seq"] = rec["seq"]
        try:
            _write_declarations(store, case_id, entries)
        except OSError:
            raise _storage_failed() from None
    return Response(status_code=204)
