"""Case export (roadmap Phase 01 step 5): only the results the examiner selected.

`POST /v1/cases/{case_id}/exports` takes an explicit list of results (an import-coverage result
or a timeline over a scope, one message by its `MessageRef`, or one hypothesis matrix by its id
and revision: ER04) and returns one document with:

- the case's current snapshot, and the snapshot the selection was made on;
- the method (export, parser, projection and timeline revisions, build);
- per exhibit, its revision and the audit entries that added or deleted it (provenance);
- per selected result, its selection, status and reason, its observation class, and either
  the sealed `AnalysisResult` (recomputed from the case's bytes, as the evidence routes do) or
  the message's metadata, with the audit entries of any viewing of its text, or the hypothesis
  matrix as saved (every entry and source ref, each ref's current status, and the audit
  entries that saved it). An ER09 `dependencies` item is the case's dependency graph with its
  distinct-source counts and the basis of every relation. A Phase 08 `reconstruction` item is the
  conversation reconstruction of the selected exhibits: occurrence refs, checks and chronology
  constraints.

The document is a fixed function of the case state and the selection: no export time, no
examiner, and canonical JSON (the audit trail's form: sorted keys, compact, UTF-8), so the
same selection on the same snapshot gives the same bytes and `document_sha256`. It carries no
message text and no display labels (account labels and conversation names stay in the case;
refs are opaque ids). A result whose exhibit was deleted, or whose sources changed since it
was selected, is exported as unavailable with a reason instead of being recomputed on other
evidence. The export is recorded (`case_exported`, its hash and item count) before the
response is returned; if the trail can't be written nothing is returned.

Comparison reports are not exported here: their calibrated LR content stays on the T04/T05
report and manifest path (see docs/notes/01-foundation.md).
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import UTC
from typing import Any

from fastapi import Response
from ryuzaki_core.ingest import PARSER_VERSION
from ryuzaki_core.ingest.projection import PROJECTION_REVISION
from ryuzaki_core.schemas import AnalysisResult, CaseSnapshot
from ryuzaki_core.schemas.evidence import (
    DIGEST_ID_PATTERN,
    EVIDENCE_FILE_ID_PATTERN,
    exhibit_number,
)
from ryuzaki_core.schemas.hypotheses import HypothesisMatrix
from ryuzaki_core.timeline import TIMELINE_REVISION

from .audit import canonical, sha256_hex
from .cases import CaseIdPath, Store, _audit_failed, _get, cases_router
from .dependencies import build_dependencies
from .errors import ApiError, error_responses
from .evidence_events import (
    _Loaded,
    _status,
    case_snapshot,
    coverage_result,
    load_scope,
    resolve_scope,
    scoped_events,
    snapshot_source,
)
from .hypotheses import source_statuses, stored_matrices
from .reconstruction import build_reconstruction
from .lab import RetentionAck, enforce_retention
from .routes import Svc
from .settings import API_VERSION
from .timeline import _cached_load, timeline_response
from .transport import (
    EXPORT_SELECTION_MAX,
    CaseExportDocument,
    CaseExportRequest,
    CaseExportResponse,
    ExportArtifact,
    ExportAuditRef,
    ExportCoverageIn,
    ExportDependenciesIn,
    ExportHypothesesIn,
    ExportItem,
    ExportItemReason,
    ExportMessageIn,
    ExportMethod,
    ExportReconstructionIn,
    ExportSelectionIn,
    ExportSource,
    ExportTimelineIn,
)

LIMITS = (
    "This export holds the selected results only, as ids, hashes, counts and codes: no message "
    "text and no display labels. Coverage and message entries are observed source facts; a "
    "timeline is a descriptive count. None of them is evidence of authorship, of who operated "
    "an account, or of account compromise. The document hash shows only that this document is "
    "unchanged; it is not a signature. Replaying the results needs the same exhibit bytes and "
    "the same parser, projection and timeline revisions. Hypothesis matrices are the "
    "examiner's own assertions, exported as written: nothing in them was computed or scored, "
    "and their source refs say where the examiner looked, not what the evidence proves."
)

_MATRIX_EVENTS = ("hypotheses_saved", "hypotheses_deleted")
_Item = (
    ExportCoverageIn
    | ExportTimelineIn
    | ExportMessageIn
    | ExportHypothesesIn
    | ExportDependenciesIn
    | ExportReconstructionIn
    | ExportSelectionIn
)
_CLASS: dict[str, Any] = {
    "timeline": "derived_measurement",
    "dependencies": "derived_measurement",
    "reconstruction": "derived_measurement",
    "hypotheses": "examiner_assertion",
}


class _Trail:
    """The case's audit entries an export refers to (positions and hashes only)."""

    def __init__(self, entries: list[dict[str, Any]], case_id: str) -> None:
        self.added: defaultdict[str, list[ExportAuditRef]] = defaultdict(list)
        self.deleted: defaultdict[str, list[ExportAuditRef]] = defaultdict(list)
        self.views: defaultdict[tuple[str, str, str, int], list[ExportAuditRef]] = defaultdict(list)
        self.saved: defaultdict[str, list[tuple[int, ExportAuditRef]]] = defaultdict(list)
        self.matrices_deleted: set[str] = set()
        for e in entries:
            if e.get("case_id") == case_id and e.get("event") in _MATRIX_EVENTS:
                ref = ExportAuditRef(event=e["event"], seq=e["seq"], entry_sha256=e["entry_sha256"])
                if e["event"] == "hypotheses_saved":
                    self.saved[e["matrix_id"]].append((e["matrix_revision"], ref))
                else:
                    self.matrices_deleted.add(e["matrix_id"])
                continue
            if e.get("case_id") != case_id or not isinstance(e.get("file_id"), str):
                continue
            ref = ExportAuditRef(event=e["event"], seq=e["seq"], entry_sha256=e["entry_sha256"])
            if e["event"] == "case_file_added":
                self.added[e["file_id"]].append(ref)
            elif e["event"] == "case_file_deleted":
                self.deleted[e["file_id"]].append(ref)
            elif e["event"] == "content_viewed" and e.get("kind") == "evidence_message":
                key = (e["file_id"], e["file_sha256"], e["parse_revision"], e["row_index"])
                self.views[key].append(ref)


def _check_scope(x: ExportCoverageIn | ExportTimelineIn) -> None:
    """Ids must have their shapes and UTC bounds an offset and an order (400, whatever the case
    state), so nothing but ids and times is ever echoed into a document."""
    s, e = x.scope.start, x.scope.end
    if (
        any(not re.match(EVIDENCE_FILE_ID_PATTERN, f) for f in x.scope.file_ids)
        or any(not re.match(DIGEST_ID_PATTERN, a) for a in x.scope.account_refs)
        or any(t is not None and t.tzinfo is None for t in (s, e))
        or (s and e and s >= e)
    ):
        raise ApiError(400, "invalid_scope", "The evidence scope is not valid.")


def _selection(x: _Item) -> dict[str, Any]:
    body = x.model_dump(mode="json", exclude={"kind"})
    if isinstance(x, ExportSelectionIn):
        # Ids, refs and the table query only; the caller's seen revisions are not a selection.
        if body.get("range") is not None:
            body["range"].pop("expected_revs", None)
        return body
    if isinstance(x, ExportMessageIn | ExportHypothesesIn | ExportDependenciesIn):
        return body
    if isinstance(x, ExportReconstructionIn):
        body["file_ids"] = sorted(set(x.file_ids), key=exhibit_number)
        return body
    scope = body["scope"]
    for k in ("start", "end"):
        t = getattr(x.scope, k)
        scope[k] = None if t is None else t.astimezone(UTC).isoformat()
    scope["file_ids"] = sorted(set(x.scope.file_ids), key=exhibit_number)
    scope["account_refs"] = sorted(set(x.scope.account_refs))
    return body


def _unavailable(
    index: int,
    x: _Item,
    reason: ExportItemReason,
    **extra: Any,
) -> ExportItem:
    return ExportItem(
        index=index,
        kind=x.kind,
        selection=_selection(x),
        status="unavailable",
        reason=reason,
        observation_class=_CLASS.get(x.kind, "observed_fact"),
        **extra,
    )


def _dependencies_item(
    index: int,
    x: ExportDependenciesIn,
    svc: Svc,
    store: Store,
    case: dict[str, Any],
    snapshot: CaseSnapshot,
    selected_snapshot: str | None,
) -> ExportItem:
    if selected_snapshot is not None and selected_snapshot != snapshot.snapshot_id:
        return _unavailable(index, x, "snapshot_changed")
    result = build_dependencies(svc, store, case, snapshot)
    if x.result_id is not None and x.result_id != result.result_id:
        return _unavailable(index, x, "result_changed")
    return ExportItem(
        index=index,
        kind="dependencies",
        selection=_selection(x),
        status="available",
        observation_class="derived_measurement",
        result=AnalysisResult.model_validate(result.model_dump(mode="json")),
    )


def _reconstruction_item(
    index: int,
    x: ExportReconstructionIn,
    svc: Svc,
    store: Store,
    case: dict[str, Any],
    snapshot: CaseSnapshot,
    selected_snapshot: str | None,
) -> ExportItem:
    if any(not re.match(EVIDENCE_FILE_ID_PATTERN, f) for f in x.file_ids):
        raise ApiError(400, "invalid_scope", "The evidence scope is not valid.")
    if selected_snapshot is not None and selected_snapshot != snapshot.snapshot_id:
        return _unavailable(index, x, "snapshot_changed")
    known = {s.file_id for s in snapshot.sources}
    if any(f not in known for f in x.file_ids):
        return _unavailable(index, x, "source_deleted")
    files = sorted(set(x.file_ids), key=exhibit_number) or None
    result = build_reconstruction(svc, store, case, snapshot, files)
    if x.result_id is not None and x.result_id != result.result_id:
        return _unavailable(index, x, "result_changed")
    return ExportItem(
        index=index,
        kind="reconstruction",
        selection=_selection(x),
        status="available",
        observation_class="derived_measurement",
        result=AnalysisResult.model_validate(result.model_dump(mode="json")),
    )


def _scoped_item(
    index: int,
    x: ExportCoverageIn | ExportTimelineIn,
    svc: Svc,
    store: Store,
    case: dict[str, Any],
    snapshot: CaseSnapshot,
    selected_snapshot: str | None,
    trail: _Trail,
) -> ExportItem:
    if selected_snapshot is not None and selected_snapshot != snapshot.snapshot_id:
        return _unavailable(index, x, "snapshot_changed")
    known = {s.file_id for s in snapshot.sources}
    gone = [f for f in x.scope.file_ids if f not in known]
    if any(f in trail.deleted for f in gone):
        return _unavailable(index, x, "source_deleted")
    _, scope = resolve_scope(  # 400 / 422 for a scope that was never valid
        case,
        None,
        x.scope.file_ids,
        x.scope.account_refs,
        start=x.scope.start,
        end=x.scope.end,
        undated=x.undated if isinstance(x, ExportCoverageIn) else "include",
    )
    scoped = [f for f in case["files"] if not scope.file_ids or f["file_id"] in scope.file_ids]
    pre = {f["file_id"]: _cached_load(svc, store, case["case_id"], f) for f in scoped}
    problems = [
        y.problem for y in sorted(pre.values(), key=lambda y: exhibit_number(y.source.file_id))
    ]
    if problems and all(problems):
        return _unavailable(index, x, problems[0] or "source_unreadable")

    def preloaded(_s: Any, _t: Any, _c: str, f: dict[str, Any]) -> _Loaded:
        return pre[f["file_id"]]

    if isinstance(x, ExportCoverageIn):
        loaded, available = load_scope(svc, store, case, scope, preloaded)
        result = coverage_result(
            snapshot, scope, loaded, available, scoped_events(available, scope)
        )
        sources = [_status(y) for y in loaded]
    else:
        t = timeline_response(
            svc, store, case, snapshot, scope, x.timezone, x.granularity, x.include_assumed
        )
        result = AnalysisResult.model_validate(t.result.model_dump(mode="json"))
        sources = t.sources
    if x.result_id is not None and x.result_id != result.result_id:
        return _unavailable(index, x, "result_changed")
    return ExportItem(
        index=index,
        kind=x.kind,
        selection=_selection(x),
        status="available",
        observation_class="derived_measurement" if x.kind == "timeline" else "observed_fact",
        result=result,
        sources=sources,
    )


def _message_item(
    index: int,
    x: ExportMessageIn,
    svc: Svc,
    store: Store,
    case: dict[str, Any],
    trail: _Trail,
) -> ExportItem:
    ref = x.ref
    views = trail.views.get((ref.file_id, ref.file_sha256, ref.parse_revision, ref.row_index), [])
    if ref.case_id != case["case_id"]:
        return _unavailable(index, x, "ref_other_case")
    f = next((y for y in case["files"] if y["file_id"] == ref.file_id), None)
    if f is None:
        reason: ExportItemReason = (
            "source_deleted" if ref.file_id in trail.deleted else "source_missing"
        )
        return _unavailable(index, x, reason, views=views)
    src = snapshot_source(f)
    if (ref.file_sha256, ref.parse_revision) != (src.file_sha256, src.parse_revision):
        return _unavailable(index, x, "revision_incompatible", views=views)
    loaded = _cached_load(svc, store, case["case_id"], f)
    if loaded.problem is not None:
        return _unavailable(index, x, loaded.problem, views=views)
    event = next((e for e in loaded.events if e.ref.row_index == ref.row_index), None)
    if event is None:
        return _unavailable(index, x, "ref_not_found", views=views)
    return ExportItem(
        index=index,
        kind="message",
        selection=_selection(x),
        status="available",
        observation_class="observed_fact",
        event=event.model_dump(mode="json", exclude={"account_label", "native_conversation_id"}),
        views=views,
    )


# An exhibit-builder resolve reason, as an export reason.
_ARTIFACT_REASON: dict[str, ExportItemReason] = {
    "ref_other_case": "ref_other_case",
    "source_deleted": "source_deleted",
    "revision_incompatible": "revision_incompatible",
    "source_unavailable": "source_unreadable",
    "locator_unsupported": "ref_not_found",
    "ref_not_found": "ref_not_found",
}


def _selection_item(
    index: int,
    x: ExportSelectionIn,
    svc: Svc,
    store: Store,
    case: dict[str, Any],
    snapshot: CaseSnapshot,
    trail: _Trail,
) -> ExportItem:
    """The rows ticked in the Evidence table, each as metadata. The exhibit builder resolves
    the same selection: listed refs, or a Shift-range in the pinned snapshot's table order."""
    # Imported here: the exhibit package embeds this module's export (a cycle at import time).
    from .exhibit_package import _select
    from .transport_exhibit import ExhibitSelectionIn

    if x.range is not None and x.snapshot_id != snapshot.snapshot_id:
        return _unavailable(index, x, "snapshot_changed")
    try:
        sel = _select(
            svc,
            store,
            case,
            ExhibitSelectionIn(snapshot_id=x.snapshot_id, items=x.items, range=x.range),
        )
    except ApiError as e:
        if e.code == "selection_too_large":
            raise ApiError(
                422,
                "selection_too_large",
                f"An export selection holds at most {EXPORT_SELECTION_MAX} items.",
            ) from None
        raise
    out: list[ExportArtifact] = []
    for it in sel.items:
        mref = it.ref.as_message_ref()
        if mref is not None:
            msg = ExportMessageIn(kind="message", ref=mref)
            m = _message_item(index, msg, svc, store, case, trail)
            out.append(
                ExportArtifact(
                    index=it.index,
                    artifact_id=it.artifact_id,
                    ref=it.ref,
                    kind="message" if m.status == "available" else None,
                    status=m.status,
                    reason=m.reason,
                    event=m.event,
                    views=m.views,
                )
            )
            continue
        ex = it.read.exhibit if it.read is not None else None
        out.append(
            ExportArtifact(
                index=it.index,
                artifact_id=it.artifact_id,
                ref=it.ref,
                kind=ex.artifact_kind if ex else None,
                status="available" if ex else "unavailable",
                reason=None if ex else _ARTIFACT_REASON.get(it.reason or "", "ref_not_found"),
            )
        )
    return ExportItem(
        index=index,
        kind="selection",
        selection=_selection(x),
        status="available",
        observation_class="observed_fact",
        artifacts=out,
    )


def _hypotheses_item(
    index: int,
    x: ExportHypothesesIn,
    svc: Svc,
    store: Store,
    case: dict[str, Any],
    trail: _Trail,
) -> ExportItem:
    records = stored_matrices(store, case["case_id"])
    record = next((r for r in records if r["matrix"]["matrix_id"] == x.matrix_id), None)
    if record is None:
        gone = x.matrix_id in trail.matrices_deleted
        return _unavailable(index, x, "hypotheses_deleted" if gone else "ref_not_found")
    revision: int = record["revision"]
    if x.revision is not None and x.revision != revision:
        return _unavailable(index, x, "hypotheses_changed")
    matrix = HypothesisMatrix.model_validate(record["matrix"])
    return ExportItem(
        index=index,
        kind="hypotheses",
        selection=_selection(x),
        status="available",
        observation_class="examiner_assertion",
        hypotheses=matrix,
        hypothesis_revision=revision,
        hypothesis_sources=source_statuses(svc, store, case, matrix.sources()),
        saved=[ref for rev, ref in trail.saved.get(x.matrix_id, []) if rev <= revision],
    )


def _named_files(
    body: CaseExportRequest, snapshot: CaseSnapshot, items: list[ExportItem]
) -> list[str]:
    named = {s.file_id for s in snapshot.sources}
    for x in body.items:
        if isinstance(x, ExportMessageIn):
            named.add(x.ref.file_id)
        elif isinstance(x, ExportSelectionIn):
            named.update(r.file_id for r in x.items or [])
        elif isinstance(x, ExportCoverageIn | ExportTimelineIn):
            named.update(x.scope.file_ids)
    for item in items:
        named.update(a.ref.file_id for a in item.artifacts or [])
        if item.hypotheses is not None:
            named.update(r.file_id for r in item.hypotheses.sources())
    return sorted(named, key=exhibit_number)


def build_export(
    body: CaseExportRequest, svc: Svc, store: Store, case: dict[str, Any]
) -> CaseExportDocument:
    """The export document of a selection (no side effects; the route records it)."""
    for x in body.items:
        if isinstance(x, ExportCoverageIn | ExportTimelineIn):
            _check_scope(x)
    snapshot = case_snapshot(case)
    trail = _Trail(svc.audit.entries(), case["case_id"])
    items: list[ExportItem] = []
    for i, x in enumerate(body.items):
        if isinstance(x, ExportMessageIn):
            items.append(_message_item(i, x, svc, store, case, trail))
        elif isinstance(x, ExportHypothesesIn):
            items.append(_hypotheses_item(i, x, svc, store, case, trail))
        elif isinstance(x, ExportSelectionIn):
            items.append(_selection_item(i, x, svc, store, case, snapshot, trail))
        elif isinstance(x, ExportDependenciesIn):
            items.append(_dependencies_item(i, x, svc, store, case, snapshot, body.snapshot_id))
        elif isinstance(x, ExportReconstructionIn):
            items.append(_reconstruction_item(i, x, svc, store, case, snapshot, body.snapshot_id))
        else:
            items.append(_scoped_item(i, x, svc, store, case, snapshot, body.snapshot_id, trail))
    in_snapshot = {s.file_id: s for s in snapshot.sources}
    return CaseExportDocument(
        case_id=case["case_id"],
        snapshot=snapshot,
        selected_snapshot_id=body.snapshot_id,
        method=ExportMethod(
            parser_version=PARSER_VERSION,
            projection_revision=PROJECTION_REVISION,
            timeline_revision=TIMELINE_REVISION,
            build_id=svc.code_version,
            api_version=API_VERSION,
        ),
        sources=[
            ExportSource(
                file_id=f,
                in_snapshot=in_snapshot.get(f),
                added=trail.added.get(f, []),
                deleted=trail.deleted.get(f, []),
            )
            for f in _named_files(body, snapshot, items)
        ],
        items=items,
        limits=LIMITS,
    )


def document_sha256(doc: CaseExportDocument) -> str:
    return sha256_hex(canonical(doc.model_dump(mode="json")))


@cases_router.post(
    "/{case_id}/exports",
    response_model=CaseExportResponse,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Export the selected results (canonical JSON, recorded; never message text)",
)
def export_case(
    case_id: CaseIdPath,
    body: CaseExportRequest,
    svc: Svc,
    store: Store,
    retention_ack: RetentionAck = False,
) -> Response:
    case = _get(store, case_id)
    enforce_retention(store, case_id, "export", retention_ack)
    doc = build_export(body, svc, store, case)
    digest = document_sha256(doc)
    try:
        entry = store.record(
            case_id,
            "case_exported",
            snapshot_id=doc.snapshot.snapshot_id,
            export_sha256=digest,
            n_items=len(doc.items),
        )
    except OSError:
        raise _audit_failed() from None
    out = CaseExportResponse(
        document=doc,
        document_sha256=digest,
        audit=ExportAuditRef(
            event="case_exported", seq=entry["seq"], entry_sha256=entry["entry_sha256"]
        ),
    )
    return Response(
        canonical(out.model_dump(mode="json")).encode(),
        media_type="application/json",
        headers={"Cache-Control": "no-store"},
    )
