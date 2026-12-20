"""Exhibit builder and offline review package (review platform RP09).

- `POST /v1/cases/{case_id}/exhibit-packages/plan {snapshot_id, items | range}`: the builder's
  table. The selection is resolved (a Shift-range exactly as RP05 resolves it) and each item is
  checked with RP01's `resolve_ref`; it lists kind, status, original size, whether the original
  holds message text, whether a preview can be made, and the item's review record. Metadata
  only, nothing recorded.
- `POST /v1/cases/{case_id}/exhibit-packages {…, include_originals, include_previews, include,
  results}`: builds the package (see `transport_exhibit`), checks it with the offline verifier,
  records `exhibit_package_created` (manifest hash, counts, opt-ins) and only then returns it.

The package builds on the Phase 01 case export, never beside it: the selected messages and the
analysis results go through `case_export.build_export` unchanged and are embedded with their
hash; RP09 adds the non-message artifacts, review records, bookmarks with their discovery
breadcrumbs, notes, derivatives, the opted-in bytes and the viewer.

Rules (CLAUDE.md rule 4, RP09 brief):
- message text is never copied into the manifest or viewer; it reaches a package only inside an
  original message exhibit the examiner ticked for that item, and the manifest says so;
- note text, tag labels and search query text are included only with their own opt-ins (their
  SHA-256 and length otherwise);
- an original that is ticked but unavailable stays an explicit reference (exhibit and hash);
- previews and OCR text are derivatives and labelled so; OCR text is never copied;
- the manifest is a fixed function of the case state and the request (no time, no examiner),
  so the same request gives the same bytes; the time is in the trail entry.
"""

from __future__ import annotations

import base64
import io
import json
import sqlite3
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, cast, get_args

from fastapi import Response
from ryuzaki_core.ingest import PARSER_VERSION
from ryuzaki_core.ingest.image_preview import PREVIEW_REVISION
from ryuzaki_core.ingest.projection import PROJECTION_REVISION
from ryuzaki_core.schemas.artifacts import ArtifactRef, ReviewAnchor
from ryuzaki_core.schemas.discovery import DiscoveryBreadcrumb
from ryuzaki_core.schemas.evidence import exhibit_number
from ryuzaki_core.timeline import TIMELINE_REVISION

from . import derivatives as derivative_store
from . import redaction
from .artifacts_routes import _kept_bytes
from .audit import canonical, sha256_hex
from .case_export import build_export
from .case_manifest import ExhibitRead, resolve_ref
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, _get, cases_router
from .errors import ApiError, error_responses
from .evidence_events import case_snapshot
from .exhibit_verify import verify_files
from .exhibit_viewer import VIEWER_REVISION, render
from .lab import RetentionAck, enforce_retention
from .previews import _kept as kept_preview
from .review import _range_targets
from .review_store import item_states, open_db, review_view
from .routes import Services, Svc
from .settings import API_VERSION
from .transport import (
    CaseExportDocument,
    CaseExportRequest,
    ExportAuditRef,
    ExportMessageIn,
    ExportMethod,
)
from .transport_exhibit import (
    EXHIBIT_ITEMS_MAX,
    ExclusionWhat,
    ExhibitInclude,
    ExhibitItemReason,
    ExhibitPackageManifest,
    ExhibitPackageRequest,
    ExhibitPackageResponse,
    ExhibitPlan,
    ExhibitPlanItem,
    ExhibitSelectionIn,
    PackageBreadcrumb,
    PackageCheck,
    PackageDerivative,
    PackageExclusion,
    PackageExhibit,
    PackageFile,
    PackageItem,
    PackageMethod,
    PackageNote,
    PackageOriginal,
    PackagePolicy,
    PackageRedaction,
    PackageReview,
    PackageSelection,
    PackageTag,
    PlanRedactedCopy,
)

PACKAGE_MAX_BYTES = 48 << 20
"""Largest package (all included originals and previews together)."""
_REASONS = frozenset(get_args(ExhibitItemReason))
_EXT = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "application/json": ".json",
    "text/csv": ".csv",
    "text/plain": ".txt",
}
_REDACTED_EXT = {"message": ".txt", "record": ".json", "image": ".png"}
REDACTED_LABEL = "Redacted copy — not the original"
SIDECAR_SCHEMA = "redacted-copy-sidecar-v1"
_ZIP_TIME = (1980, 1, 1, 0, 0, 0)

LIMITS = (
    "This package holds the selected items as references (exhibit, SHA-256, reading revision "
    "and locator), their review records and trail entries, and only the bytes the examiner "
    "ticked per item. Message text is never copied into the manifest or viewer. Previews and "
    "OCR text are derivatives, not originals. Coverage and message entries are observed "
    "source facts and a timeline is a descriptive count; none of them is evidence of "
    "authorship, of who operated an account, or of account compromise. Review states, tags "
    "and notes are the examiner's records, not findings. The hashes show that the files are "
    "unchanged since the package was made; they are not a signature. Compare the manifest "
    "SHA-256 with the case history entry that recorded the package."
)

_RULES: dict[ExclusionWhat, str] = {
    "message_text": "Message text is never copied into the manifest or viewer; it is present "
    "only inside an original message exhibit ticked for inclusion, or as an approved redacted "
    "copy.",
    "original_bytes": "Original bytes are included only when ticked per item; otherwise the "
    "item is a reference by exhibit, SHA-256 and locator.",
    "previews": "Image previews are derivatives, included only when ticked per item.",
    "ocr_text": "OCR text is a derivative and is never copied; its hash and provenance are listed.",
    "note_text": "Note text is included only with its opt-in; otherwise its SHA-256 and length.",
    "tag_labels": "Tag labels are included only with their opt-in; otherwise the tag id.",
    "query_text": "Search query text is included only with its opt-in; otherwise its SHA-256 "
    "and length. The run reproduces in the case by its search id.",
    "display_labels": "Account labels and conversation names are not exported; refs are "
    "opaque ids that resolve in the case.",
}


# -- the audit trail, indexed for the package -------------------------------------------------


def _ref(e: dict[str, Any]) -> ExportAuditRef:
    return ExportAuditRef(event=e["event"], seq=e["seq"], entry_sha256=e["entry_sha256"])


_DERIVATIVE_EVENTS = ("derivative_added", "derivative_approved", "derivative_revoked")


def _key(e: dict[str, Any]) -> tuple[str, Any] | None:
    """Which index an entry goes in, and under which key (None: not an item's entry)."""
    ev = e.get("event")
    if ev in ("case_file_added", "case_file_deleted") and isinstance(e.get("file_id"), str):
        return ("added" if ev == "case_file_added" else "deleted", e["file_id"])
    if ev == "content_viewed" and e.get("kind") == "evidence_message":
        f = (e.get("file_id"), e.get("file_sha256"), e.get("parse_revision"), e.get("row_index"))
        return ("message", f)
    if ev in ("content_viewed", "review_note_saved", "review_note_deleted"):
        return ("artifact", e["artifact_id"]) if isinstance(e.get("artifact_id"), str) else None
    if ev == "review_bulk_applied" and e.get("op_id"):
        return ("op", e["op_id"])
    if ev in _DERIVATIVE_EVENTS and e.get("derivative_id"):
        return ("derivative", e["derivative_id"])
    if ev == "search_run" and e.get("search_id"):
        return ("search", e["search_id"])
    return None


class _Trail:
    """The case's trail entries an item refers to (positions and hashes only), by index:
    `added`/`deleted` (file id), `message` (message ref), `artifact` (artifact id: content
    viewings and note events), `op` (review operation), `derivative`, `search` (search run)."""

    def __init__(self, entries: list[dict[str, Any]], case_id: str) -> None:
        self._at: defaultdict[tuple[str, Any], list[ExportAuditRef]] = defaultdict(list)
        for e in entries:
            k = _key(e) if e.get("case_id") == case_id else None
            if k is not None:
                self._at[k].append(_ref(e))

    def get(self, index: str, key: Any) -> list[ExportAuditRef]:
        return list(self._at.get((index, key), []))


# -- resolving the selection ------------------------------------------------------------------


@dataclass
class _Item:
    index: int
    ref: ArtifactRef
    artifact_id: str
    read: ExhibitRead | None
    reason: ExhibitItemReason | None


@dataclass
class _Selection:
    mode: str
    items: list[_Item]
    range: dict[str, object] | None = None
    ids: list[str] = field(default_factory=list)


def _resolve(svc: Services, store: CaseStore, case: dict[str, Any], ref: ArtifactRef) -> _Item:
    aid = ref.artifact_id()
    try:
        return _Item(0, ref, aid, resolve_ref(svc, store, case, ref), None)
    except ApiError as e:
        reason = cast(ExhibitItemReason, e.code if e.code in _REASONS else "source_unavailable")
        return _Item(0, ref, aid, None, reason)


def _select(
    svc: Services, store: CaseStore, case: dict[str, Any], body: ExhibitSelectionIn
) -> _Selection:
    if body.range is not None:
        targets = _range_targets(svc, store, case, body.range, review_view(store, case["case_id"]))
        if len(targets) > EXHIBIT_ITEMS_MAX:
            raise ApiError(
                422,
                "selection_too_large",
                f"An exhibit package holds at most {EXHIBIT_ITEMS_MAX} items.",
            )
        refs = [t.ref for t in targets if t.ref is not None]
        rng: dict[str, object] | None = body.range.model_dump(
            mode="json", exclude={"expected_revs"}
        )
        mode = "range"
    else:
        refs = list(body.items or [])
        rng = None
        mode = "items"
    items: list[_Item] = []
    seen: set[str] = set()
    for ref in refs:
        if ref.artifact_id() in seen:
            continue
        it = _resolve(svc, store, case, ref)
        it.index = len(items)
        seen.add(it.artifact_id)
        items.append(it)
    return _Selection(mode, items, rng, [x.artifact_id for x in items])


# -- review records ---------------------------------------------------------------------------


@dataclass
class _Review:
    states: dict[str, Any] = field(default_factory=dict)
    crumbs: dict[str, str] = field(default_factory=dict)
    notes: defaultdict[str, list[sqlite3.Row]] = field(default_factory=lambda: defaultdict(list))
    ops: defaultdict[str, list[str]] = field(default_factory=lambda: defaultdict(list))


def _review(store: CaseStore, case_id: str, ids: list[str]) -> _Review:
    out = _Review()
    conn = open_db(store, case_id, create=False)
    if conn is None or not ids:
        if conn is not None:
            conn.close()
        return out
    try:
        out.states = item_states(conn, ids)
        wanted = set(ids)
        for r in conn.execute("SELECT artifact_id, breadcrumb_json FROM bookmarks"):
            if r["artifact_id"] in wanted and r["breadcrumb_json"]:
                out.crumbs[r["artifact_id"]] = r["breadcrumb_json"]
        for r in conn.execute(
            "SELECT * FROM notes WHERE deleted = 0 ORDER BY created, note_id"
        ).fetchall():
            if r["artifact_id"] in wanted:
                out.notes[r["artifact_id"]].append(r)
        for r in conn.execute("SELECT op_id, artifact_ids_json FROM ops ORDER BY at, op_id"):
            for aid in json.loads(r["artifact_ids_json"]):
                if aid in wanted:
                    out.ops[aid].append(r["op_id"])
    finally:
        conn.close()
    return out


# -- the plan ---------------------------------------------------------------------------------


def _approved_copies(store: CaseStore, case_id: str) -> dict[str, list[PlanRedactedCopy]]:
    """Approved redacted copies (RP10) whose bytes are still kept, by the artifact they were
    made from. Metadata only."""
    out: defaultdict[str, list[PlanRedactedCopy]] = defaultdict(list)
    for rec in derivative_store.records(store, case_id):
        if rec.kind != "redacted" or rec.status != "approved":
            continue
        meta = redaction._read_meta(store, case_id, rec.derivative_id)
        if meta is None or redaction._kept(store, case_id, rec) is None:
            continue
        out[meta.source.artifact_id()].append(
            PlanRedactedCopy(
                derivative_id=rec.derivative_id,
                target=meta.target,
                media_type=redaction._MEDIA[meta.target],
                n_bytes=meta.n_bytes,
                approved_seq=rec.approved_seq,
            )
        )
    return out


def _plan_item(
    it: _Item, rv: _Review, copies: dict[str, list[PlanRedactedCopy]]
) -> ExhibitPlanItem:
    state = rv.states.get(it.artifact_id)
    ex = it.read.exhibit if it.read is not None else None
    return ExhibitPlanItem(
        index=it.index,
        artifact_id=it.artifact_id,
        ref=it.ref,
        kind=ex.artifact_kind if ex else None,
        status="available" if ex else "unavailable",
        reason=it.reason,
        original_bytes=ex.n_bytes if ex else None,
        original_has_message_text=bool(ex and ex.artifact_kind == "message"),
        media_type=ex.media_type if ex else None,
        preview_possible=bool(ex and ex.artifact_kind == "image"),
        review_state=state.state if state else None,
        bookmarked=bool(state and state.bookmarked),
        has_breadcrumb=it.artifact_id in rv.crumbs,
        n_notes=len(rv.notes.get(it.artifact_id, [])),
        n_tags=len(state.tags) if state else 0,
        redacted_copies=copies.get(it.artifact_id, []),
    )


@cases_router.post(
    "/{case_id}/exhibit-packages/plan",
    response_model=ExhibitPlan,
    responses=error_responses(400, 404, 409, 422),
    summary="The exhibit builder's items: resolved selection and review records (metadata only)",
)
def plan_exhibit(
    case_id: CaseIdPath, body: ExhibitSelectionIn, response: Response, svc: Svc, store: Store
) -> ExhibitPlan:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    sel = _select(svc, store, case, body)
    rv = _review(store, case_id, sel.ids)
    copies = _approved_copies(store, case_id)
    items = [_plan_item(it, rv, copies) for it in sel.items]
    n_ok = sum(1 for x in items if x.status == "available")
    return ExhibitPlan(
        snapshot_id=case_snapshot(case).snapshot_id,
        selection_sha256=sha256_hex(canonical(sel.ids)),
        items=items,
        n_available=n_ok,
        n_unavailable=len(items) - n_ok,
    )


# -- building the package ---------------------------------------------------------------------


def _breadcrumb(raw: str, trail: _Trail, with_query: bool) -> PackageBreadcrumb:
    c = DiscoveryBreadcrumb.model_validate_json(raw)
    return PackageBreadcrumb(
        search_id=c.search_id,
        query=c.query if with_query else None,
        query_sha256=sha256_hex(c.query),
        query_length=len(c.query),
        scope=c.scope,
        filters=c.filters,
        sort=c.sort,
        snapshot_id=c.snapshot_id,
        index_revision=c.index_revision,
        derivatives=c.derivatives,
        rank=c.rank,
        artifact_id=c.artifact_id,
        created_at=c.created_at,
        audit=trail.get("search", c.search_id),
    )


def _note(r: sqlite3.Row, current: dict[str, tuple[str, str]], with_text: bool) -> PackageNote:
    anchor = ReviewAnchor.model_validate_json(r["anchor_json"])
    a = anchor.ref
    return PackageNote(
        note_id=r["note_id"],
        anchor=anchor,
        rev=r["rev"],
        created=r["created"],
        updated=r["updated"],
        stale=current.get(a.file_id) != (a.file_sha256, a.parse_revision),
        body_sha256=sha256_hex(r["body"]),
        body_length=len(r["body"]),
        body=r["body"] if with_text else None,
    )


def _package_review(
    it: _Item,
    rv: _Review,
    trail: _Trail,
    current: dict[str, tuple[str, str]],
    inc: set[ExhibitInclude],
) -> PackageReview:
    s = rv.states.get(it.artifact_id)
    crumb = rv.crumbs.get(it.artifact_id)
    return PackageReview(
        state=s.state if s else None,
        rev=s.rev if s else 0,
        bookmarked=bool(s and s.bookmarked),
        tags=[
            PackageTag(tag_id=t.tag_id, tag=t.tag if "tag_labels" in inc else None)
            for t in (s.tags if s else ())
        ],
        breadcrumb=_breadcrumb(crumb, trail, "query_text" in inc) if crumb else None,
        notes=[_note(r, current, "note_text" in inc) for r in rv.notes.get(it.artifact_id, [])],
    )


def _item_audit(it: _Item, rv: _Review, trail: _Trail) -> list[ExportAuditRef]:
    refs = list(trail.get("artifact", it.artifact_id))
    msg = it.ref.as_message_ref()
    if msg is not None:
        key = (msg.file_id, msg.file_sha256, msg.parse_revision, msg.row_index)
        refs += trail.get("message", key)
    refs += [r for o in rv.ops.get(it.artifact_id, []) for r in trail.get("op", o)]
    return sorted({r.seq: r for r in refs}.values(), key=lambda r: r.seq)


@dataclass
class _Payload:
    files: dict[str, bytes] = field(default_factory=dict)
    listed: dict[str, PackageFile] = field(default_factory=dict)

    def add(self, f: PackageFile, data: bytes) -> None:
        if f.path not in self.files:
            self.files[f.path] = data
            self.listed[f.path] = f


def _original(
    it: _Item, store: CaseStore, case_id: str, wanted: bool, payload: _Payload
) -> PackageOriginal:
    ref = it.ref
    base = {"file_id": ref.file_id, "file_sha256": ref.file_sha256}
    ex = it.read.exhibit if it.read is not None else None
    if not wanted:
        return PackageOriginal(
            status="not_requested",
            n_bytes=ex.n_bytes if ex else None,
            media_type=ex.media_type if ex else None,
            **base,
        )
    if ex is None:
        return PackageOriginal(status="unavailable", reason=it.reason, **base)
    try:
        data = _kept_bytes(store, case_id, ref)
    except ApiError:
        return PackageOriginal(status="unavailable", reason="source_unavailable", **base)
    ext = _EXT.get(ex.media_type or "", ".bin")
    path = f"originals/{ref.file_id}-{ref.file_sha256[:12]}{ext}"
    message = ex.artifact_kind == "message"
    payload.add(
        PackageFile(
            path=path,
            sha256=ref.file_sha256,
            n_bytes=len(data),
            role="original",
            label=f"Original exhibit {ref.file_id} (unchanged bytes"
            + (", holds message text)" if message else ")"),
            file_id=ref.file_id,
            contains_message_text=message,
        ),
        data,
    )
    return PackageOriginal(
        status="included", n_bytes=len(data), media_type=ex.media_type, path=path, **base
    )


def _derivatives(
    it: _Item,
    store: CaseStore,
    case_id: str,
    ocr: list[Any],
    preview: bool,
    payload: _Payload,
) -> list[PackageDerivative]:
    ex = it.read.exhibit if it.read is not None else None
    if ex is None or ex.artifact_kind != "image":
        return []
    ref = it.ref
    out: list[PackageDerivative] = []
    if preview:
        base = ref.model_copy(update={"derivative": None})
        try:
            kept = kept_preview(store, base, _kept_bytes(store, case_id, base))
        except ApiError:
            kept = None
        if kept is not None and kept.derivative is not None and kept.png is not None:
            d = kept.derivative
            path = f"derivatives/{ref.file_id}-preview-{d.derivative_id[:12]}.png"
            label = f"Derivative of {ref.file_id}: preview (not the original)"
            payload.add(
                PackageFile(
                    path=path,
                    sha256=d.derivative_sha256,
                    n_bytes=len(kept.png),
                    role="derivative",
                    label=label,
                    file_id=ref.file_id,
                    derivative_id=d.derivative_id,
                ),
                kept.png,
            )
            out.append(
                PackageDerivative(
                    derivative_id=d.derivative_id,
                    kind="preview",
                    derivative_sha256=d.derivative_sha256,
                    status="ready",
                    included=True,
                    path=path,
                    label=label,
                    method="preview",
                    engine="stdlib",
                    engine_version=PREVIEW_REVISION,
                )
            )
    for rec in ocr:
        if (rec.file_id, rec.file_sha256) != (ref.file_id, ref.file_sha256):
            continue
        out.append(
            PackageDerivative(
                derivative_id=rec.derivative_id,
                kind="text_ocr",
                derivative_sha256=rec.derivative_sha256,
                status=rec.status,
                included=False,
                label=f"Derivative of {ref.file_id}: OCR text (not the original; text not "
                "included)",
                method=rec.method,
                engine=rec.engine,
                engine_version=rec.engine_version,
            )
        )
    return out


def _blocked(store: CaseStore, case_id: str, derivative_id: str, e: ApiError) -> ApiError:
    """The reason a redacted copy was not included: the checks that failed, by name."""
    meta = redaction._read_meta(store, case_id, derivative_id)
    failed = (
        [c.check_id for c in meta.report.checks if c.status == "fail"]
        if meta is not None and meta.report is not None
        else []
    )
    if e.code != "leakage_check_failed":
        return ApiError(409, "redacted_not_included", f"Redacted copy not included: {e.message}")
    names = ", ".join(failed) or "a check"
    return ApiError(
        409,
        "redacted_check_failed",
        f"Redacted copy {derivative_id[:12]} was not included: leakage checks failed ({names}).",
    )


def _redacted(
    svc: Services,
    store: CaseStore,
    case: dict[str, Any],
    ids: list[str],
    selected: set[str],
    trail: _Trail,
    payload: _Payload,
) -> dict[str, list[PackageDerivative]]:
    """The approved redacted copies to include, by artifact. Each one's checks run again here;
    a failure blocks the whole build (the examiner fixes or unticks it), never a silent skip."""
    case_id: str = case["case_id"]
    out: defaultdict[str, list[PackageDerivative]] = defaultdict(list)
    for did in sorted(set(ids)):
        try:
            rec, pkg = redaction.approved_package(svc, store, case, did)
        except ApiError as e:
            raise _blocked(store, case_id, did, e) from None
        meta = redaction._read_meta(store, case_id, did)
        kept = redaction._kept(store, case_id, rec)
        if meta is None or meta.report is None or kept is None:
            raise ApiError(409, "redacted_not_included", "Redacted copy not included: not kept.")
        aid = meta.source.artifact_id()
        if aid not in selected:
            raise ApiError(
                422, "include_not_selected", "An included item is not part of the selection."
            )
        if sha256_hex(kept) != rec.derivative_sha256:
            raise ApiError(409, "derivative_changed", "This redacted copy's bytes changed.")
        stem = f"derivatives/{rec.file_id}-redacted-{did[:12]}"
        path, sidecar_path = stem + _REDACTED_EXT[meta.target], stem + ".redaction.json"
        approval = [r for r in trail.get("derivative", did) if r.event == "derivative_approved"]
        label = f"Derivative of {rec.file_id}: {REDACTED_LABEL}"
        sidecar = canonical(
            {
                "schema": SIDECAR_SCHEMA,
                "label": REDACTED_LABEL,
                "original": {
                    "file_id": rec.file_id,
                    "file_sha256": rec.file_sha256,
                    "parse_revision": rec.parse_revision,
                },
                "approval_audit": approval[-1].model_dump(mode="json") if approval else None,
                **{k: v for k, v in pkg.items() if k != "content"},
            }
        ).encode("utf-8")
        payload.add(
            PackageFile(
                path=path,
                sha256=rec.derivative_sha256,
                n_bytes=len(kept),
                role="derivative",
                label=label,
                file_id=rec.file_id,
                derivative_id=did,
            ),
            kept,
        )
        payload.add(
            PackageFile(
                path=sidecar_path,
                sha256=sha256_hex(sidecar),
                n_bytes=len(sidecar),
                role="derivative",
                label=f"Redaction instructions, leakage report and approval of {did[:12]}",
                file_id=rec.file_id,
                derivative_id=did,
            ),
            sidecar,
        )
        out[aid].append(
            PackageDerivative(
                derivative_id=did,
                kind="redacted",
                derivative_sha256=rec.derivative_sha256,
                status="approved",
                included=True,
                path=path,
                label=label,
                method=rec.method,
                engine=None,
                engine_version=rec.engine_version,
                audit=trail.get("derivative", did),
                redaction=PackageRedaction(
                    label=REDACTED_LABEL,
                    target=meta.target,
                    original_file_id=rec.file_id,
                    original_file_sha256=rec.file_sha256,
                    n_instructions=len(meta.instructions.spans)
                    + len(meta.instructions.fields)
                    + len(meta.instructions.regions),
                    report_sha256=meta.report.report_sha256,
                    check_revision=meta.report.check_revision,
                    n_checks=len(meta.report.checks),
                    passed=meta.report.passed,
                    sidecar_path=sidecar_path,
                    sidecar_sha256=sha256_hex(sidecar),
                    approved_seq=rec.approved_seq,
                    approval_audit=approval[-1] if approval else None,
                ),
            )
        )
    return out


def _exclusions(items: list[PackageItem], inc: set[ExhibitInclude]) -> list[PackageExclusion]:
    def n(pred: Any) -> int:
        return sum(1 for x in items if pred(x))

    counts: dict[ExclusionWhat, int] = {
        "message_text": n(lambda x: x.kind == "message" and x.original.status != "included"),
        "original_bytes": n(lambda x: x.original.status != "included"),
        "previews": n(
            lambda x: (
                x.kind == "image"
                and not any(d.kind == "preview" and d.included for d in x.derivatives)
            )
        ),
        "ocr_text": n(lambda x: any(d.kind == "text_ocr" for d in x.derivatives)),
        "note_text": 0 if "note_text" in inc else n(lambda x: bool(x.review.notes)),
        "tag_labels": 0 if "tag_labels" in inc else n(lambda x: bool(x.review.tags)),
        "query_text": 0 if "query_text" in inc else n(lambda x: x.review.breadcrumb is not None),
        "display_labels": len(items),
    }
    return [PackageExclusion(what=k, n_items=v, rule=_RULES[k]) for k, v in counts.items() if v]


def _zip(files: dict[str, bytes]) -> bytes:
    """A deterministic ZIP: stored (no compression), sorted, fixed times and modes."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        for name in sorted(files):
            info = zipfile.ZipInfo(name, date_time=_ZIP_TIME)
            info.compress_type = zipfile.ZIP_STORED
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            zf.writestr(info, files[name])
    return buf.getvalue()


@dataclass(frozen=True)
class BuiltPackage:
    manifest: ExhibitPackageManifest
    manifest_sha256: str
    files: dict[str, bytes]
    zip_bytes: bytes


def build_package(
    body: ExhibitPackageRequest, svc: Svc, store: CaseStore, case: dict[str, Any]
) -> BuiltPackage:
    """The package of a request (no audit entry; the route records it)."""
    case_id: str = case["case_id"]
    sel = _select(svc, store, case, body)
    selected = set(sel.ids)
    for wanted in (body.include_originals, body.include_previews):
        if any(a not in selected for a in wanted):
            raise ApiError(
                422, "include_not_selected", "An included item is not part of the selection."
            )
    kinds = {
        it.artifact_id: it.read.exhibit.artifact_kind for it in sel.items if it.read is not None
    }
    if any(a in kinds and kinds[a] != "image" for a in body.include_previews):
        raise ApiError(422, "preview_not_image", "Only an image has a preview.")
    inc: set[ExhibitInclude] = set(body.include)
    originals, previews = set(body.include_originals), set(body.include_previews)

    # Previews are made (and recorded) before the trail is read, so a first build and a
    # repeat build list the same entries.
    payload = _Payload()
    ocr = derivative_store.records(store, case_id)
    derived = {
        it.artifact_id: _derivatives(it, store, case_id, ocr, it.artifact_id in previews, payload)
        for it in sel.items
    }
    trail = _Trail(svc.audit.entries(), case_id)
    redacted = _redacted(svc, store, case, body.include_redacted, selected, trail, payload)
    rv = _review(store, case_id, sel.ids)
    snapshot = case_snapshot(case)
    current = {s.file_id: (s.file_sha256, s.parse_revision) for s in snapshot.sources}
    sources = {s.file_id: s for s in snapshot.sources}

    # The Phase 01 export of the selected messages and the requested results, unchanged.
    export_items: list[Any] = []
    export_index: dict[str, int] = {}
    for it in sel.items:
        msg = it.ref.as_message_ref()
        if msg is not None:
            export_index[it.artifact_id] = len(export_items)
            export_items.append(ExportMessageIn(kind="message", ref=msg))
    export_items += list(body.results)
    export = (
        build_export(
            CaseExportRequest.model_construct(snapshot_id=body.snapshot_id, items=export_items),
            svc,
            store,
            case,
        )
        if export_items
        else None
    )

    items: list[PackageItem] = []
    for it in sel.items:
        ex = it.read.exhibit if it.read is not None else None
        ds = derived[it.artifact_id]
        ds = [d.model_copy(update={"audit": trail.get("derivative", d.derivative_id)}) for d in ds]
        ds += redacted.get(it.artifact_id, [])
        items.append(
            PackageItem(
                index=it.index,
                artifact_id=it.artifact_id,
                ref=it.ref,
                kind=ex.artifact_kind if ex else None,
                status="available" if ex else "unavailable",
                reason=it.reason,
                exhibit=PackageExhibit(
                    file_id=it.ref.file_id,
                    in_snapshot=sources.get(it.ref.file_id),
                    artifact_kind=ex.artifact_kind if ex else None,
                    media_type=ex.media_type if ex else None,
                    n_bytes=ex.n_bytes if ex else None,
                    added=trail.get("added", it.ref.file_id),
                    deleted=trail.get("deleted", it.ref.file_id),
                ),
                export_index=export_index.get(it.artifact_id),
                review=_package_review(it, rv, trail, current, inc),
                audit=_item_audit(it, rv, trail),
                original=_original(it, store, case_id, it.artifact_id in originals, payload),
                derivatives=ds,
            )
        )
    listed = [
        payload.listed[p]
        for p in sorted(
            payload.listed, key=lambda p: (exhibit_number(payload.listed[p].file_id), p)
        )
    ]
    total = sum(len(b) for b in payload.files.values())
    if total > PACKAGE_MAX_BYTES:
        raise ApiError(
            422,
            "package_too_large",
            f"The included bytes exceed {PACKAGE_MAX_BYTES >> 20} MiB: include fewer originals.",
        )
    manifest = ExhibitPackageManifest(
        case_id=case_id,
        snapshot=snapshot,
        selection=PackageSelection(
            mode="range" if sel.mode == "range" else "items",
            snapshot_id=body.snapshot_id,
            range=sel.range,
            artifact_ids=sel.ids,
            selection_sha256=sha256_hex(canonical(sel.ids)),
        ),
        method=PackageMethod(
            export=_export_method(svc, export),
            preview_revision=PREVIEW_REVISION,
            viewer_revision=VIEWER_REVISION,
        ),
        policy=PackagePolicy(
            contains_message_text=any(f.contains_message_text for f in listed),
            included=sorted(inc),
            n_originals=sum(1 for x in items if x.original.status == "included"),
            n_previews=sum(
                1 for x in items for d in x.derivatives if d.included and d.kind == "preview"
            ),
            n_redacted=sum(1 for x in items for d in x.derivatives if d.kind == "redacted"),
            excluded=_exclusions(items, inc),
        ),
        items=items,
        export=export,
        export_sha256=sha256_hex(canonical(export.model_dump(mode="json"))) if export else None,
        files=listed,
        limits=LIMITS,
    )
    dump = manifest.model_dump(mode="json")
    manifest_bytes = canonical(dump).encode("utf-8")
    msha = sha256_hex(manifest_bytes)
    files = {
        "manifest.json": manifest_bytes,
        "viewer.html": render(dump, msha, payload.files),
        **payload.files,
    }
    files["SHA256SUMS"] = "".join(f"{sha256_hex(files[n])}  {n}\n" for n in sorted(files)).encode(
        "ascii"
    )
    return BuiltPackage(manifest, msha, files, _zip(files))


def _export_method(svc: Svc, export: CaseExportDocument | None) -> ExportMethod:
    """The export's method, or (nothing for the export to hold) the method it would name."""
    if export is not None:
        return export.method
    return ExportMethod(
        parser_version=PARSER_VERSION,
        projection_revision=PROJECTION_REVISION,
        timeline_revision=TIMELINE_REVISION,
        build_id=svc.code_version,
        api_version=API_VERSION,
    )


@cases_router.post(
    "/{case_id}/exhibit-packages",
    response_model=ExhibitPackageResponse,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Build an offline exhibit package of the selected items (verified, recorded)",
)
def create_exhibit_package(
    case_id: CaseIdPath,
    body: ExhibitPackageRequest,
    response: Response,
    svc: Svc,
    store: Store,
    retention_ack: RetentionAck = False,
) -> ExhibitPackageResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    enforce_retention(store, case_id, "share", retention_ack)
    built = build_package(body, svc, store, case)
    check = verify_files(built.files, [], built.manifest_sha256)
    if not check["ok"]:
        raise ApiError(500, "package_check_failed", "The package failed its own check.")
    pol = built.manifest.policy
    includes: list[ExhibitInclude] = list(pol.included)
    try:
        entry = store.record(
            case_id,
            "exhibit_package_created",
            snapshot_id=built.manifest.snapshot.snapshot_id,
            export_sha256=built.manifest_sha256,
            n_items=len(built.manifest.items),
            n_originals=pol.n_originals,
            n_previews=pol.n_previews,
            n_redacted=pol.n_redacted,
            package_includes=sorted(includes),
            contains_message_text=pol.contains_message_text,
        )
    except OSError:
        raise _audit_failed() from None
    return ExhibitPackageResponse(
        file_name=f"ryuzaki-exhibit-{case_id[:8]}-{built.manifest_sha256[:12]}.zip",
        manifest_sha256=built.manifest_sha256,
        package_sha256=sha256_hex(built.zip_bytes),
        n_bytes=len(built.zip_bytes),
        n_items=len(built.manifest.items),
        contains_message_text=pol.contains_message_text,
        checks=[PackageCheck.model_validate(c) for c in check["checks"]],
        audit=_ref(entry),
        package_base64=base64.b64encode(built.zip_bytes).decode("ascii"),
    )
