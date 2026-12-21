"""Review state and annotations (review platform RP05): the examiner's own records about
artifacts, kept in `<case>/review/review.sqlite` (review_store.py).

- `POST /v1/cases/{id}/review/bulk`: one action (a review state, a tag, a bookmark, or their
  removal) on listed items (`items`, each with the `expected_rev` it was read at, at most 500)
  or on a Shift-range the server resolves by position in the pinned snapshot and the artifact
  table's order (`range`, at most 5000 rows). It runs in one SQLite transaction: valid items
  are applied; a stale item is a `conflict` with its current revision; an item of a changed
  exhibit is `revision_incompatible`; an unknown one is `not_found`. The audit event
  `review_bulk_applied` (ids, digests and counts) is written before COMMIT; if it can't be
  written the transaction is rolled back and the answer is 500. One stale item alone is 409
  `review_conflict`.
- `GET /review/ops/{op_id}`: the exact selection of an operation, to reopen it (URL key `op`).
- `GET /review/ops`: the case's operations, newest first, with their scope (exhibits), counts
  and whether each can be reversed.
- `POST /review/ops/{op_id}/reverse` (FF10): put every item the operation changed back to its
  own earlier value (state, tag or bookmark), in one transaction. An item changed again since
  is a `conflict` and keeps its newer value; an item the operation did not change is `skipped`;
  an item whose exhibit changed or left the case is `revision_incompatible` / `not_found`. The
  reversal is itself an operation (action `reverse`), so it can be reopened and reversed in
  turn. An operation is reversed once (409 `op_already_reversed`); one recorded before
  reversal existed has no earlier values (409 `op_not_reversible`).
- `GET /review/history`: operations and note events, newest first, for the case or one item.
- `GET /review/items/{artifact_id}`: one item's state, tags, bookmark and notes.
- `POST|PUT|DELETE /review/notes`: notes anchored to an artifact (a region or page through the
  ref's locator, or a span of a message's viewed text: `ReviewAnchor`), each with its own
  revision (409 `note_conflict` when stale).

Review never touches evidence: no exhibit byte, manifest entry or snapshot changes. File tags
(case.json) and case notes keep their own routes. Tags and notes reach the audit trail as
SHA-256 and length only, and never a log line.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Path as PathParam
from fastapi import Query, Response
from ryuzaki_core.schemas.artifacts import (
    ArtifactRef,
    AudioRangeLocator,
    ImageLocator,
    PageLocator,
    ReviewAnchor,
    WholeLocator,
)
from ryuzaki_core.schemas.evidence import DIGEST_ID_PATTERN

from .artifacts_routes import _admits_base, _admits_fields, _Exhibit, _load_exhibits, _sort_key
from .audit import canonical, sha256_hex
from .case_manifest import resolve_ref
from .cases import (
    CaseIdPath,
    CaseStore,
    Store,
    _audit_failed,
    _clean_tags,
    _get,
    cases_router,
)
from .errors import ApiError, error_responses, not_found
from .evidence_events import case_snapshot, resolve_scope
from .file_checks import file_check_filter
from .review_store import (
    ReviewFilter,
    ReviewView,
    item_states,
    open_db,
    review_view,
    tag_id_of,
)
from .routes import Services, Svc
from .search import _breadcrumb, find_run, page_filter
from .transport import CASE_TAGS_MAX
from .transport_artifacts import ArtifactRow, ArtifactScope
from .transport_review import (
    REVIEW_HISTORY_MAX,
    REVIEW_RANGE_MAX,
    ReviewAction,
    ReviewBulkRequest,
    ReviewBulkResponse,
    ReviewHistory,
    ReviewHistoryEntry,
    ReviewItemDetail,
    ReviewItemIn,
    ReviewItemResult,
    ReviewItemState,
    ReviewItemStatus,
    ReviewNote,
    ReviewNoteCreate,
    ReviewNoteUpdate,
    ReviewOp,
    ReviewOpAction,
    ReviewOpItem,
    ReviewOpList,
    ReviewOpSummary,
    ReviewRangeIn,
)
from .transport_search import DiscoveryBreadcrumb

DigestPath = Annotated[str, PathParam(pattern=DIGEST_ID_PATTERN)]
_STATE_OF: dict[str, str | None] = {
    "reviewed": "reviewed",
    "needs_follow_up": "needs_follow_up",
    "not_relevant": "not_relevant",
    "unreviewed": None,
}
_REVIEW_EVENTS = ("review_bulk_applied", "review_note_saved", "review_note_deleted")


@dataclass(frozen=True)
class _Target:
    """One resolved item of a bulk request: its id, its row ref, its outcome so far (None =
    valid, still to apply) and the revision the caller saw (None = not checked)."""

    artifact_id: str
    ref: ArtifactRef | None
    status: ReviewItemStatus | None
    expected: int | None


# -- the review database, under the case store's lock -----------------------------------------


@contextmanager
def _db(store: CaseStore, case_id: str, *, write: bool) -> Iterator[sqlite3.Connection | None]:
    """The case's review database. Writes hold the case store's lock (so a case deleted
    meanwhile is never recreated) and run in one IMMEDIATE transaction that the caller
    commits; anything raised rolls it back."""
    if not write:
        conn = open_db(store, case_id, create=False)
        try:
            yield conn
        finally:
            if conn is not None:
                conn.close()
        return
    with store._lock:
        if store.get(case_id) is None:
            raise not_found()
        conn = open_db(store, case_id, create=True)
        assert conn is not None
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


def _commit_after_audit(
    conn: sqlite3.Connection, store: CaseStore, case_id: str, event: str, **fields: Any
) -> None:
    """The audit entry first, then COMMIT: a failed audit write rolls back (500)."""
    try:
        store.record(case_id, event, **fields)
    except OSError:
        raise _audit_failed() from None
    conn.execute("COMMIT")


# -- resolving a selection --------------------------------------------------------------------


def _row_ref(ref: ArtifactRef) -> ArtifactRef:
    """The table row a ref belongs to: a region of an image or page names its whole artifact."""
    loc = ref.locator
    if isinstance(loc, ImageLocator | PageLocator) and loc.region is not None:
        return ArtifactRef.model_validate(
            {**ref.model_dump(mode="json"), "locator": {**loc.model_dump(), "region": None}}
        )
    return ref


def _ordered_rows(
    exhibits: Sequence[_Exhibit], scope: ArtifactScope, rf: ReviewFilter, view: ReviewView
) -> list[ArtifactRow]:
    """The artifact table's rows for this scope, in its order (GET /artifacts, unpaged)."""
    rows = sorted(
        (
            r
            for x in exhibits
            for r in x.rows
            if _admits_base(scope, r)
            and _admits_fields(scope, r)
            and rf.admits(view, r.artifact_id)
        ),
        key=_sort_key,
    )
    return [r for r in rows if not scope.kinds or r.kind in scope.kinds]


def _item_targets(
    svc: Services, store: CaseStore, case: dict[str, Any], items: Sequence[ReviewItemIn]
) -> list[_Target]:
    if any(i.ref.case_id != case["case_id"] for i in items):
        # Never looked up in the other case (RP01's first check).
        raise ApiError(422, "ref_other_case", "A reference names another case.")
    snapshot, base = resolve_scope(case, None, None, None, start=None, end=None, undated="include")
    sources = {s.file_id: s for s in snapshot.sources}
    exhibits = _load_exhibits(svc, store, case, ArtifactScope(base=base))
    live = {r.artifact_id for x in exhibits for r in x.rows}
    out: list[_Target] = []
    seen: set[str] = set()
    for it in items:
        aid = it.ref.artifact_id()
        if aid in seen:
            continue
        seen.add(aid)
        src = sources.get(it.ref.file_id)
        status: ReviewItemStatus | None = None
        if src is None:
            status = "not_found"
        elif (src.file_sha256, src.parse_revision) != (it.ref.file_sha256, it.ref.parse_revision):
            status = "revision_incompatible"
        elif aid not in live and not _audio_range_live(svc, store, case, it.ref, live):
            status = "not_found"
        out.append(_Target(aid, it.ref, status, it.expected_rev))
    return out


def _audio_range_live(
    svc: Services, store: CaseStore, case: dict[str, Any], ref: ArtifactRef, live: set[str]
) -> bool:
    """BT03: a sample range of a listed recording is its own review item (state, bookmark,
    notes) when its exhibit's row is listed and the range resolves (RP01 checks)."""
    if not isinstance(ref.locator, AudioRangeLocator) or ref.derivative is not None:
        return False
    whole = ref.model_copy(update={"locator": WholeLocator()})
    if whole.artifact_id() not in live:
        return False
    try:
        resolve_ref(svc, store, case, ref)
    except ApiError:
        return False
    return True


def _range_targets(
    svc: Services, store: CaseStore, case: dict[str, Any], rng: ReviewRangeIn, view: ReviewView
) -> list[_Target]:
    sc = rng.scope
    _, base = resolve_scope(
        case,
        rng.snapshot_id,
        list(sc.file_ids) or None,
        list(sc.account_refs) or None,
        start=sc.start,
        end=sc.end,
        undated=sc.undated,
    )
    scope = ArtifactScope(base=base, kinds=sc.kinds, has=sc.has, lacks=sc.lacks)
    rf = ReviewFilter.of(sc.review_states, sc.bookmarked, sc.tag_id)
    rows = _ordered_rows(_load_exhibits(svc, store, case, scope), scope, rf, view)
    fc = file_check_filter(svc, store, case, list(sc.file_checks))
    if fc is not None:
        rows = [r for r in rows if fc.admits(r)]
    if sc.search_id is not None:
        hits = page_filter(store, case, sc.search_id).rows
        rows = [r for r in rows if r.artifact_id in hits]
    if sc.mention is not None:
        from .entities import mention_rows

        keep = mention_rows(svc, store, case, sc.mention)
        rows = [r for r in rows if r.artifact_id in keep]
    ids = [r.artifact_id for r in rows]
    if rng.anchor_id not in ids or rng.focus_id not in ids:
        raise ApiError(
            422, "range_not_found", "The range's first or last row is not in this selection."
        )
    lo, hi = sorted((ids.index(rng.anchor_id), ids.index(rng.focus_id)))
    if hi - lo + 1 > REVIEW_RANGE_MAX:
        raise ApiError(
            422, "range_too_large", f"A range can cover at most {REVIEW_RANGE_MAX} rows."
        )
    return [
        _Target(r.artifact_id, r.ref, None, rng.expected_revs.get(r.artifact_id))
        for r in rows[lo : hi + 1]
    ]


# -- applying one action ----------------------------------------------------------------------


def _change(
    conn: sqlite3.Connection,
    aid: str,
    action: ReviewAction,
    tag: tuple[str, str, str] | None,
    tag_id: str | None,
    crumb: str | None = None,
) -> bool:
    """Apply `action` to one existing item row; whether anything changed. `crumb`: a bookmark's
    DiscoveryBreadcrumb (JSON), kept when the bookmark is made from search results."""
    if action in _STATE_OF:
        new = _STATE_OF[action]
        cur = conn.execute("SELECT state FROM items WHERE artifact_id = ?", (aid,)).fetchone()
        if cur["state"] == new:
            return False
        conn.execute("UPDATE items SET state = ? WHERE artifact_id = ?", (new, aid))
        return True
    if action == "tag" and tag is not None:
        label, cf, tid = tag
        if conn.execute(
            "SELECT 1 FROM tags WHERE artifact_id = ? AND tag_cf = ?", (aid, cf)
        ).fetchone():
            return False
        n = conn.execute("SELECT COUNT(*) FROM tags WHERE artifact_id = ?", (aid,)).fetchone()[0]
        if n >= CASE_TAGS_MAX:
            raise ApiError(422, "too_many_tags", f"An item can have at most {CASE_TAGS_MAX} tags.")
        conn.execute("INSERT INTO tags VALUES (?, ?, ?, ?)", (aid, cf, label, tid))
        return True
    if action == "untag":
        return (
            conn.execute(
                "DELETE FROM tags WHERE artifact_id = ? AND tag_id = ?", (aid, tag_id)
            ).rowcount
            > 0
        )
    if action == "bookmark":
        cur = conn.execute(
            "SELECT breadcrumb_json FROM bookmarks WHERE artifact_id = ?", (aid,)
        ).fetchone()
        if cur is not None and (crumb is None or cur["breadcrumb_json"] == crumb):
            return False
        conn.execute("INSERT OR REPLACE INTO bookmarks VALUES (?, ?)", (aid, crumb))
        return True
    return conn.execute("DELETE FROM bookmarks WHERE artifact_id = ?", (aid,)).rowcount > 0


_ADDS = frozenset({"reviewed", "needs_follow_up", "not_relevant", "tag", "bookmark"})


def _before(
    conn: sqlite3.Connection,
    aid: str,
    action: ReviewAction,
    tag: tuple[str, str, str] | None,
    tag_id: str | None,
) -> dict[str, Any]:
    """The item's value that `action` may change, as a restore instruction (FF10): applying it
    with `_restore` puts the item back. `state`: the state; `tag`: [tag_id, label] (a null
    label = the tag was absent); `bookmark`: [present, breadcrumb JSON]."""
    if action in _STATE_OF:
        cur = conn.execute("SELECT state FROM items WHERE artifact_id = ?", (aid,)).fetchone()
        return {"state": cur["state"] if cur else None}
    if action in ("tag", "untag"):
        tid = tag[2] if tag is not None else tag_id
        row = conn.execute(
            "SELECT tag FROM tags WHERE artifact_id = ? AND tag_id = ?", (aid, tid)
        ).fetchone()
        return {"tag": [tid, row["tag"] if row else None]}
    row = conn.execute(
        "SELECT breadcrumb_json FROM bookmarks WHERE artifact_id = ?", (aid,)
    ).fetchone()
    return {"bookmark": [row is not None, row["breadcrumb_json"] if row else None]}


def _restore(conn: sqlite3.Connection, aid: str, value: dict[str, Any]) -> dict[str, Any]:
    """Put back one value captured by `_before`; the value it replaced (to reverse a reversal)."""
    if "state" in value:
        cur = conn.execute("SELECT state FROM items WHERE artifact_id = ?", (aid,)).fetchone()
        conn.execute("UPDATE items SET state = ? WHERE artifact_id = ?", (value["state"], aid))
        return {"state": cur["state"]}
    if "tag" in value:
        tid, label = value["tag"]
        row = conn.execute(
            "SELECT tag FROM tags WHERE artifact_id = ? AND tag_id = ?", (aid, tid)
        ).fetchone()
        conn.execute("DELETE FROM tags WHERE artifact_id = ? AND tag_id = ?", (aid, tid))
        if label is not None:
            conn.execute(
                "INSERT INTO tags VALUES (?, ?, ?, ?)", (aid, label.casefold(), label, tid)
            )
        return {"tag": [tid, row["tag"] if row else None]}
    present, crumb = value["bookmark"]
    row = conn.execute(
        "SELECT breadcrumb_json FROM bookmarks WHERE artifact_id = ?", (aid,)
    ).fetchone()
    conn.execute("DELETE FROM bookmarks WHERE artifact_id = ?", (aid,))
    if present:
        conn.execute("INSERT INTO bookmarks VALUES (?, ?)", (aid, crumb))
    return {"bookmark": [row is not None, row["breadcrumb_json"] if row else None]}


def _apply_one(
    conn: sqlite3.Connection,
    t: _Target,
    body: ReviewBulkRequest,
    tag: tuple[str, str, str] | None,
    now: str,
    crumb: str | None = None,
) -> tuple[ReviewItemStatus, int, dict[str, Any] | None]:
    """The item's outcome, its revision after (or, on a conflict, its current one), and (FF10)
    its undo entry when the action changed it: the revision it now has and its earlier value."""
    cur = conn.execute("SELECT rev FROM items WHERE artifact_id = ?", (t.artifact_id,)).fetchone()
    rev: int = cur["rev"] if cur else 0
    if t.expected is not None and t.expected != rev:
        return "conflict", rev, None
    if cur is None:
        if body.action not in _ADDS:
            return "applied", 0, None
        assert t.ref is not None
        conn.execute(
            "INSERT INTO items VALUES (?, ?, NULL, 0, ?)",
            (t.artifact_id, canonical(t.ref.model_dump(mode="json")), now),
        )
    before = _before(conn, t.artifact_id, body.action, tag, body.tag_id)
    if _change(conn, t.artifact_id, body.action, tag, body.tag_id, crumb):
        rev += 1
        conn.execute(
            "UPDATE items SET rev = ?, updated_at = ? WHERE artifact_id = ?",
            (rev, now, t.artifact_id),
        )
        return "applied", rev, {"rev": rev, "before": before}
    return "applied", rev, None


def _breadcrumbs(
    store: CaseStore, case: dict[str, Any], search_id: str | None, targets: Sequence[_Target]
) -> dict[str, str]:
    """Each bookmarked item's DiscoveryBreadcrumb (JSON) from the named search run, with its
    rank when it is a hit. The run is looked up in this case only (RP04's errors otherwise)."""
    if search_id is None:
        return {}
    run = find_run(store, case, search_id)
    return {
        t.artifact_id: _breadcrumb(run, t.artifact_id if t.artifact_id in run["rank"] else None)
        .model_copy(update={"artifact_id": t.artifact_id})
        .model_dump_json()
        for t in targets
    }


def _single_failure(status: ReviewItemStatus) -> ApiError:
    if status == "conflict":
        return ApiError(
            409,
            "review_conflict",
            "This item was changed in another tab or window after you opened it, so your "
            "change was not saved. Its current review is shown now.",
        )
    if status == "revision_incompatible":
        return ApiError(
            409, "revision_incompatible", "This exhibit changed since the list was read."
        )
    return ApiError(404, "ref_not_found", "No artifact has that reference.")


def _clean_tag(raw: str | None) -> str:
    tags = _clean_tags([raw or ""])
    if not tags:
        raise ApiError(422, "invalid_tag", "The tag is empty.")
    return tags[0]


@cases_router.post(
    "/{case_id}/review/bulk",
    response_model=ReviewBulkResponse,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Apply one review action to listed items or a server-resolved range (one transaction)",
)
def review_bulk(
    case_id: CaseIdPath, body: ReviewBulkRequest, svc: Svc, store: Store
) -> ReviewBulkResponse:
    case = _get(store, case_id)
    tag: tuple[str, str, str] | None = None
    if body.action == "tag":
        label = _clean_tag(body.tag)
        tag = (label, label.casefold(), tag_id_of(case_id, label))
    # The selection is resolved before the write lock (reading exhibits can take a while); the
    # revision checks run inside the transaction.
    if body.items is not None:
        targets = _item_targets(svc, store, case, body.items)
    else:
        assert body.range is not None
        targets = _range_targets(svc, store, case, body.range, review_view(store, case_id))
    crumbs = _breadcrumbs(store, case, body.search_id, targets)
    with _db(store, case_id, write=True) as conn:
        assert conn is not None
        now = store.now().isoformat()
        outcome: dict[str, tuple[ReviewItemStatus, int | None]] = {}
        undo: dict[str, dict[str, Any] | None] = {}
        for t in targets:
            if t.status is not None:
                outcome[t.artifact_id] = (t.status, None)
                continue
            status, rev, entry = _apply_one(conn, t, body, tag, now, crumbs.get(t.artifact_id))
            outcome[t.artifact_id] = (status, rev)
            undo[t.artifact_id] = entry
        if len(targets) == 1 and body.items is not None:
            status = outcome[targets[0].artifact_id][0]
            if status != "applied":
                raise _single_failure(status)
        ids = [t.artifact_id for t in targets]
        states = item_states(conn, ids)
        counts = _counts(outcome.values())
        op_id = uuid.uuid4().hex
        selection_sha256 = sha256_hex(canonical(ids))
        _insert_op(
            conn,
            op_id=op_id,
            action=body.action,
            selection_sha256=selection_sha256,
            ids=ids,
            refs=[t.ref for t in targets],
            results=[outcome[a][0] for a in ids],
            counts=counts,
            at=now,
            undo=[undo.get(a) for a in ids],
            tag=None if tag is None else tag[0],
        )
        fields: dict[str, Any] = {
            "op_id": op_id,
            "action": body.action,
            "selection_sha256": selection_sha256,
            "n_requested": len(ids),
            "n_applied": counts["applied"],
            "n_conflict": counts["conflict"],
            "n_revision_incompatible": counts["revision_incompatible"],
            "n_not_found": counts["not_found"],
        }
        if tag is not None:
            fields["tag_sha256"] = sha256_hex(tag[1])
        if body.tag_id is not None:
            fields["tag_id"] = body.tag_id
        if body.search_id is not None:
            fields["search_id"] = body.search_id
        if len(ids) == 1:
            fields["artifact_id"] = ids[0]
        _commit_after_audit(conn, store, case_id, "review_bulk_applied", **fields)
    return _bulk_response(op_id, body.action, selection_sha256, ids, outcome, states, counts)


def _counts(
    outcomes: Iterable[tuple[ReviewItemStatus, int | None]],
) -> dict[ReviewItemStatus, int]:
    counts: dict[ReviewItemStatus, int] = {
        "applied": 0,
        "conflict": 0,
        "revision_incompatible": 0,
        "not_found": 0,
        "skipped": 0,
    }
    for status, _ in outcomes:
        counts[status] += 1
    return counts


def _insert_op(
    conn: sqlite3.Connection,
    *,
    op_id: str,
    action: ReviewOpAction,
    selection_sha256: str,
    ids: Sequence[str],
    refs: Sequence[ArtifactRef | None],
    results: Sequence[ReviewItemStatus],
    counts: dict[ReviewItemStatus, int],
    at: str,
    undo: Sequence[dict[str, Any] | None],
    tag: str | None = None,
    reverses_op_id: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO ops (op_id, action, selection_sha256, artifact_ids_json, refs_json,"
        " results_json, n_req, n_applied, n_conflict, at, undo_json, reverses_op_id, tag_json)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            op_id,
            action,
            selection_sha256,
            json.dumps(list(ids)),
            json.dumps([r.model_dump(mode="json") if r else None for r in refs]),
            json.dumps(list(results)),
            len(ids),
            counts["applied"],
            counts["conflict"],
            at,
            json.dumps(list(undo)),
            reverses_op_id,
            None if tag is None else json.dumps(tag),
        ),
    )


def _bulk_response(
    op_id: str,
    action: ReviewOpAction,
    selection_sha256: str,
    ids: Sequence[str],
    outcome: dict[str, tuple[ReviewItemStatus, int | None]],
    states: dict[str, ReviewItemState],
    counts: dict[ReviewItemStatus, int],
    reverses_op_id: str | None = None,
) -> ReviewBulkResponse:
    return ReviewBulkResponse(
        op_id=op_id,
        action=action,
        selection_sha256=selection_sha256,
        n_requested=len(ids),
        n_applied=counts["applied"],
        n_conflict=counts["conflict"],
        n_revision_incompatible=counts["revision_incompatible"],
        n_not_found=counts["not_found"],
        n_skipped=counts["skipped"],
        reverses_op_id=reverses_op_id,
        results=[
            ReviewItemResult(
                artifact_id=a,
                status=outcome[a][0],
                rev=outcome[a][1],
                item=(states.get(a) or ReviewItemState(artifact_id=a, rev=0))
                if outcome[a][0] in ("applied", "conflict", "skipped")
                else None,
            )
            for a in ids
        ],
    )


# -- FF10: reversing an operation -------------------------------------------------------------


def _op_row(conn: sqlite3.Connection | None, op_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = None
    if conn is not None:
        row = conn.execute("SELECT * FROM ops WHERE op_id = ?", (op_id,)).fetchone()
    if row is None:
        raise not_found()
    return row


def _undo_of(row: sqlite3.Row) -> list[dict[str, Any] | None] | None:
    raw = row["undo_json"]
    return None if raw is None else list(json.loads(raw))


def _reversible(row: sqlite3.Row) -> bool:
    undo = _undo_of(row)
    return undo is not None and row["reversed_by"] is None and any(u is not None for u in undo)


def _file_ids(refs: Sequence[dict[str, Any] | None]) -> list[str]:
    return sorted({str(r["file_id"]) for r in refs if r}, key=lambda f: (len(f), f))


def _summary(row: sqlite3.Row) -> dict[str, Any]:
    refs: list[dict[str, Any] | None] = json.loads(row["refs_json"])
    results: list[str] = json.loads(row["results_json"])
    return {
        "op_id": row["op_id"],
        "action": row["action"],
        "at": row["at"],
        "selection_sha256": row["selection_sha256"],
        "n_requested": row["n_req"],
        "n_applied": row["n_applied"],
        "n_conflict": row["n_conflict"],
        "n_failed": sum(r in ("conflict", "revision_incompatible", "not_found") for r in results),
        "file_ids": _file_ids(refs),
        "tag": json.loads(row["tag_json"]) if row["tag_json"] else None,
        "reverses_op_id": row["reverses_op_id"],
        "reversed_by": row["reversed_by"],
        "reversible": _reversible(row),
    }


@cases_router.post(
    "/{case_id}/review/ops/{op_id}/reverse",
    response_model=ReviewBulkResponse,
    responses=error_responses(400, 404, 409, 500),
    summary="Reverse a review operation: each item it changed goes back to its own earlier value",
)
def reverse_review_op(
    case_id: CaseIdPath, op_id: DigestPath, svc: Svc, store: Store
) -> ReviewBulkResponse:
    case = _get(store, case_id)
    with _db(store, case_id, write=False) as conn:
        row = _op_row(conn, op_id)
        undo = _undo_of(row)
        ids: list[str] = json.loads(row["artifact_ids_json"])
        refs: list[dict[str, Any] | None] = json.loads(row["refs_json"])
    if undo is None:
        raise ApiError(
            409,
            "op_not_reversible",
            "This operation was recorded before reversal was available, so its earlier values "
            "were not kept. Change the items again instead.",
        )
    # The items to put back, checked against the case as it is now: a changed or removed
    # exhibit is reported per item and never restored. The revision each item had after the
    # operation is the expected one, so an item changed since is a conflict.
    wanted = [
        ReviewItemIn(ref=ArtifactRef.model_validate(ref), expected_rev=int(u["rev"]))
        for ref, u in zip(refs, undo, strict=True)
        if u is not None and ref is not None
    ]
    checked = {t.artifact_id: t for t in _item_targets(svc, store, case, wanted)} if wanted else {}
    with _db(store, case_id, write=True) as conn:
        assert conn is not None
        row = _op_row(conn, op_id)
        if row["reversed_by"] is not None:
            raise ApiError(
                409,
                "op_already_reversed",
                "This operation has already been reversed. Reopen the reversal to see what it "
                "put back.",
            )
        now = store.now().isoformat()
        outcome: dict[str, tuple[ReviewItemStatus, int | None]] = {}
        redo: list[dict[str, Any] | None] = []
        for aid, u in zip(ids, undo, strict=True):
            t = checked.get(aid)
            cur = conn.execute("SELECT rev FROM items WHERE artifact_id = ?", (aid,)).fetchone()
            rev: int = cur["rev"] if cur else 0
            if u is None or t is None:
                outcome[aid] = ("skipped", rev)
                redo.append(None)
            elif t.status is not None:
                outcome[aid] = (t.status, None)
                redo.append(None)
            elif rev != t.expected:
                outcome[aid] = ("conflict", rev)
                redo.append(None)
            else:
                replaced = _restore(conn, aid, u["before"])
                rev += 1
                conn.execute(
                    "UPDATE items SET rev = ?, updated_at = ? WHERE artifact_id = ?",
                    (rev, now, aid),
                )
                outcome[aid] = ("applied", rev)
                redo.append({"rev": rev, "before": replaced})
        states = item_states(conn, ids)
        counts = _counts(outcome.values())
        new_id = uuid.uuid4().hex
        selection_sha256 = sha256_hex(canonical(ids))
        _insert_op(
            conn,
            op_id=new_id,
            action="reverse",
            selection_sha256=selection_sha256,
            ids=ids,
            refs=[None if r is None else ArtifactRef.model_validate(r) for r in refs],
            results=[outcome[a][0] for a in ids],
            counts=counts,
            at=now,
            undo=redo,
            tag=json.loads(row["tag_json"]) if row["tag_json"] else None,
            reverses_op_id=op_id,
        )
        conn.execute("UPDATE ops SET reversed_by = ? WHERE op_id = ?", (new_id, op_id))
        fields: dict[str, Any] = {
            "op_id": new_id,
            "action": "reverse",
            "reverses_op_id": op_id,
            "selection_sha256": selection_sha256,
            "n_requested": len(ids),
            "n_applied": counts["applied"],
            "n_conflict": counts["conflict"],
            "n_revision_incompatible": counts["revision_incompatible"],
            "n_not_found": counts["not_found"],
            "n_skipped": counts["skipped"],
        }
        if len(ids) == 1:
            fields["artifact_id"] = ids[0]
        _commit_after_audit(conn, store, case_id, "review_bulk_applied", **fields)
    return _bulk_response(
        new_id, "reverse", selection_sha256, ids, outcome, states, counts, reverses_op_id=op_id
    )


# -- reading ----------------------------------------------------------------------------------


@cases_router.get(
    "/{case_id}/review/ops/{op_id}",
    response_model=ReviewOp,
    responses=error_responses(400, 404),
    summary="A review operation's exact selection (to reopen it) and its items as they are now",
)
def review_op(case_id: CaseIdPath, op_id: DigestPath, response: Response, store: Store) -> ReviewOp:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    with _db(store, case_id, write=False) as conn:
        row = _op_row(conn, op_id)
        assert conn is not None
        ids: list[str] = json.loads(row["artifact_ids_json"])
        refs: list[dict[str, Any] | None] = json.loads(row["refs_json"])
        results: list[ReviewItemStatus] = json.loads(row["results_json"])
        now = item_states(conn, ids)
    return ReviewOp(
        **_summary(row),
        items=[
            ReviewOpItem(
                artifact_id=a,
                ref=None if ref is None else ArtifactRef.model_validate(ref),
                status=st,
                current=now.get(a) or ReviewItemState(artifact_id=a, rev=0),
            )
            for a, ref, st in zip(ids, refs, results, strict=True)
        ],
    )


@cases_router.get(
    "/{case_id}/review/ops",
    response_model=ReviewOpList,
    responses=error_responses(400, 404),
    summary="The case's review operations, newest first, with their scope and reversibility",
)
def review_ops(case_id: CaseIdPath, response: Response, store: Store) -> ReviewOpList:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    with _db(store, case_id, write=False) as conn:
        rows = (
            []
            if conn is None
            else conn.execute(
                "SELECT * FROM ops ORDER BY at DESC, rowid DESC LIMIT ?", (REVIEW_HISTORY_MAX,)
            ).fetchall()
        )
    return ReviewOpList(ops=[ReviewOpSummary.model_validate(_summary(r)) for r in rows])


@cases_router.get(
    "/{case_id}/review/history",
    response_model=ReviewHistory,
    responses=error_responses(400, 404),
    summary="Review operations and note events, newest first (ids and counts only)",
)
def review_history(
    case_id: CaseIdPath,
    response: Response,
    store: Store,
    artifact_id: Annotated[str | None, Query(pattern=DIGEST_ID_PATTERN)] = None,
) -> ReviewHistory:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    ops: set[str] | None = None
    if artifact_id is not None:
        with _db(store, case_id, write=False) as conn:
            ops = set()
            if conn is not None:
                ops = {
                    r["op_id"]
                    for r in conn.execute("SELECT op_id, artifact_ids_json FROM ops")
                    if artifact_id in json.loads(r["artifact_ids_json"])
                }
    out: list[ReviewHistoryEntry] = []
    for e in reversed(store.history(case_id)):
        if e.get("event") not in _REVIEW_EVENTS:
            continue
        if artifact_id is not None and ops is not None:
            mine = e.get("op_id") in ops or e.get("artifact_id") == artifact_id
            if not mine:
                continue
        out.append(ReviewHistoryEntry.model_validate({"at": e["time"], **_entry_fields(e)}))
        if len(out) >= REVIEW_HISTORY_MAX:
            break
    return ReviewHistory(entries=out)


def _entry_fields(e: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "event",
        "op_id",
        "action",
        "reverses_op_id",
        "n_requested",
        "n_applied",
        "n_conflict",
        "note_id",
    )
    out = {k: e[k] for k in keys if e.get(k) is not None}
    if e.get("artifact_id") is not None:
        out["artifact_id"] = e["artifact_id"]
    return out


def _note(row: sqlite3.Row, current: dict[str, tuple[str, str]]) -> ReviewNote:
    anchor = ReviewAnchor.model_validate_json(row["anchor_json"])
    r = anchor.ref
    return ReviewNote(
        note_id=row["note_id"],
        artifact_id=row["artifact_id"],
        anchor=anchor,
        body=row["body"],
        rev=row["rev"],
        created=row["created"],
        updated=row["updated"],
        stale=current.get(r.file_id) != (r.file_sha256, r.parse_revision),
    )


def _current_revisions(case: dict[str, Any]) -> dict[str, tuple[str, str]]:
    return {s.file_id: (s.file_sha256, s.parse_revision) for s in case_snapshot(case).sources}


@cases_router.get(
    "/{case_id}/review/items/{artifact_id}",
    response_model=ReviewItemDetail,
    responses=error_responses(400, 404),
    summary="One item's review state, tags, bookmark and notes",
)
def review_item(
    case_id: CaseIdPath, artifact_id: DigestPath, response: Response, store: Store
) -> ReviewItemDetail:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    with _db(store, case_id, write=False) as conn:
        if conn is None:
            return ReviewItemDetail(item=ReviewItemState(artifact_id=artifact_id, rev=0), notes=[])
        item = item_states(conn, [artifact_id]).get(artifact_id)
        mark = conn.execute(
            "SELECT breadcrumb_json FROM bookmarks WHERE artifact_id = ?", (artifact_id,)
        ).fetchone()
        rows = conn.execute(
            "SELECT * FROM notes WHERE artifact_id = ? AND deleted = 0 ORDER BY created, note_id",
            (artifact_id,),
        ).fetchall()
    current = _current_revisions(case)
    return ReviewItemDetail(
        item=item or ReviewItemState(artifact_id=artifact_id, rev=0),
        breadcrumb=DiscoveryBreadcrumb.model_validate_json(mark["breadcrumb_json"])
        if mark is not None and mark["breadcrumb_json"]
        else None,
        notes=[_note(r, current) for r in rows],
    )


# -- notes ------------------------------------------------------------------------------------


def _note_conflict() -> ApiError:
    return ApiError(
        409,
        "note_conflict",
        "This note was changed in another tab or window after you opened it, so yours was not "
        "saved. Copy your text, open the item again to see the newer note, then add your "
        "changes.",
    )


@cases_router.post(
    "/{case_id}/review/notes",
    response_model=ReviewNote,
    status_code=201,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Add a note anchored to an artifact, a region or page of it, or a span of its text",
)
def create_review_note(
    case_id: CaseIdPath, body: ReviewNoteCreate, svc: Svc, store: Store
) -> ReviewNote:
    case = _get(store, case_id)
    # The anchor resolves in this case against the exhibit's current revision (RP01 checks,
    # including a region inside the image).
    resolve_ref(svc, store, case, body.anchor.ref)
    row_ref = _row_ref(body.anchor.ref)
    aid = row_ref.artifact_id()
    note_id = uuid.uuid4().hex
    with _db(store, case_id, write=True) as conn:
        assert conn is not None
        now = store.now().isoformat()
        conn.execute(
            "INSERT OR IGNORE INTO items VALUES (?, ?, NULL, 0, ?)",
            (aid, canonical(row_ref.model_dump(mode="json")), now),
        )
        conn.execute(
            "INSERT INTO notes VALUES (?, ?, ?, ?, 1, ?, ?, 0)",
            (note_id, aid, body.anchor.model_dump_json(), body.body, now, now),
        )
        _commit_after_audit(
            conn,
            store,
            case_id,
            "review_note_saved",
            note_id=note_id,
            artifact_id=aid,
            note_revision=1,
            note_length=len(body.body),
            note_sha256=sha256_hex(body.body),
        )
        row = conn.execute("SELECT * FROM notes WHERE note_id = ?", (note_id,)).fetchone()
    return _note(row, _current_revisions(case))


def _live_note(conn: sqlite3.Connection, note_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM notes WHERE note_id = ? AND deleted = 0", (note_id,)
    ).fetchone()
    if row is None:
        raise not_found()
    return row


@cases_router.put(
    "/{case_id}/review/notes/{note_id}",
    response_model=ReviewNote,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Replace a note's text (409 note_conflict when it changed since it was read)",
)
def update_review_note(
    case_id: CaseIdPath, note_id: DigestPath, body: ReviewNoteUpdate, store: Store
) -> ReviewNote:
    case = _get(store, case_id)
    with _db(store, case_id, write=True) as conn:
        assert conn is not None
        cur = _live_note(conn, note_id)
        if cur["rev"] != body.expected_rev:
            raise _note_conflict()
        rev = cur["rev"] + 1
        conn.execute(
            "UPDATE notes SET body = ?, rev = ?, updated = ? WHERE note_id = ?",
            (body.body, rev, store.now().isoformat(), note_id),
        )
        _commit_after_audit(
            conn,
            store,
            case_id,
            "review_note_saved",
            note_id=note_id,
            artifact_id=cur["artifact_id"],
            note_revision=rev,
            note_length=len(body.body),
            note_sha256=sha256_hex(body.body),
        )
        row = conn.execute("SELECT * FROM notes WHERE note_id = ?", (note_id,)).fetchone()
    return _note(row, _current_revisions(case))


@cases_router.delete(
    "/{case_id}/review/notes/{note_id}",
    status_code=204,
    response_class=Response,
    responses=error_responses(400, 404, 409, 500),
    summary="Delete a note (its text is erased; the trail keeps that it existed)",
)
def delete_review_note(
    case_id: CaseIdPath,
    note_id: DigestPath,
    store: Store,
    expected_rev: Annotated[int, Query(ge=1)],
) -> Response:
    _get(store, case_id)
    with _db(store, case_id, write=True) as conn:
        if conn is None:
            raise not_found()
        cur = _live_note(conn, note_id)
        if cur["rev"] != expected_rev:
            raise _note_conflict()
        conn.execute(
            "UPDATE notes SET deleted = 1, body = '', rev = rev + 1, updated = ? WHERE note_id = ?",
            (store.now().isoformat(), note_id),
        )
        _commit_after_audit(
            conn,
            store,
            case_id,
            "review_note_deleted",
            note_id=note_id,
            artifact_id=cur["artifact_id"],
        )
    return Response(status_code=204)
