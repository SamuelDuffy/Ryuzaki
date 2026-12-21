"""Named workspace views (FF10): the examiner's saved places in a case, kept in the case's review
database (`views` table, review_store.py).

A view holds a case location (the module tab with the URL keys of the shared scope, the Evidence
view, its filters and the open item: ids, digests, dates and numbers only), the ticked records
as refs, and the last reviewed position (the row to resume at). Opening a view resolves every
saved ref against the case as it is now: `available`, `revision_changed` (its exhibit was re-read
or replaced) or `not_in_case` (the exhibit or the row is gone). An unavailable ref is kept and
named, never silently dropped or remapped.

- `GET /review/views`: the case's views, newest change first.
- `POST /review/views`: save a view (201).
- `GET /review/views/{id}`: one view with its refs resolved.
- `PUT /review/views/{id}`: replace a view (`expected_rev`; 409 `view_conflict` when another tab
  or window changed it since).
- `PUT /review/views/{id}/position`: move the last reviewed position (last writer wins; it does
  not change the view's revision, so recording progress never conflicts with an edit).
- `DELETE /review/views/{id}?expected_rev=`.

The name is the examiner's text: it stays in case storage and reaches the trail as SHA-256 and
length only (`workspace_view_saved`, `workspace_view_deleted`). Position moves are not audited:
they are a reading convenience, not a record about evidence. Nothing here changes evidence.
"""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from collections.abc import Sequence
from typing import Annotated, Any

from fastapi import Path as PathParam
from fastapi import Query, Response
from ryuzaki_core.schemas.artifacts import ArtifactRef
from ryuzaki_core.schemas.evidence import DIGEST_ID_PATTERN

from .audit import sha256_hex
from .cases import CaseIdPath, CaseStore, Store, _get, cases_router
from .errors import ApiError, error_responses, not_found
from .review import _commit_after_audit, _db, _item_targets, _row_ref
from .routes import Services, Svc
from .transport_review import (
    WORKSPACE_VIEWS_MAX,
    ReviewItemIn,
    ViewRefStatus,
    WorkspaceView,
    WorkspaceViewIn,
    WorkspaceViewList,
    WorkspaceViewPosition,
    WorkspaceViewRef,
    WorkspaceViewSummary,
    WorkspaceViewUpdate,
)

ViewIdPath = Annotated[str, PathParam(pattern=DIGEST_ID_PATTERN)]
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f​-‏‪-‮⁦-⁩]")
_SPACES = re.compile(r"\s+")
_STATUS: dict[str | None, ViewRefStatus] = {
    None: "available",
    "revision_incompatible": "revision_changed",
    "not_found": "not_in_case",
}


def _clean_name(raw: str) -> str:
    if _CONTROL.search(raw.replace("\t", " ").replace("\n", " ")):
        raise ApiError(
            422, "invalid_view_name", "Control or text-direction characters aren't allowed."
        )
    name = _SPACES.sub(" ", raw).strip()
    if not name:
        raise ApiError(422, "invalid_view_name", "The view needs a name.")
    return name


def _check_case(case_id: str, refs: Sequence[ArtifactRef]) -> None:
    if any(r.case_id != case_id for r in refs):
        raise ApiError(422, "ref_other_case", "A reference names another case.")


def _resolve(
    svc: Services, store: CaseStore, case: dict[str, Any], refs: Sequence[ArtifactRef]
) -> dict[str, ViewRefStatus]:
    """How each saved ref resolves now, by artifact id (RP05's per-item checks)."""
    if not refs:
        return {}
    targets = _item_targets(
        svc, store, case, [ReviewItemIn(ref=_row_ref(r), expected_rev=0) for r in refs]
    )
    return {t.artifact_id: _STATUS[t.status] for t in targets}


def _view_ref(ref: ArtifactRef, status: dict[str, ViewRefStatus]) -> WorkspaceViewRef:
    aid = _row_ref(ref).artifact_id()
    return WorkspaceViewRef(ref=ref, artifact_id=aid, status=status.get(aid, "not_in_case"))


def _summary(row: sqlite3.Row) -> WorkspaceViewSummary:
    return WorkspaceViewSummary(
        view_id=row["view_id"],
        name=row["name"],
        location=row["location"],
        rev=row["rev"],
        created=row["created"],
        updated=row["updated"],
        n_refs=len(json.loads(row["refs_json"])),
        position_at=row["position_at"],
    )


def _full(svc: Services, store: CaseStore, case: dict[str, Any], row: sqlite3.Row) -> WorkspaceView:
    refs = [ArtifactRef.model_validate(r) for r in json.loads(row["refs_json"])]
    position = (
        ArtifactRef.model_validate_json(row["position_json"]) if row["position_json"] else None
    )
    status = _resolve(svc, store, case, [*refs, *([position] if position else [])])
    return WorkspaceView(
        **_summary(row).model_dump(),
        refs=[_view_ref(r, status) for r in refs],
        position=_view_ref(position, status) if position else None,
    )


def _live(conn: sqlite3.Connection | None, view_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = None
    if conn is not None:
        row = conn.execute(
            "SELECT * FROM views WHERE view_id = ? AND deleted = 0", (view_id,)
        ).fetchone()
    if row is None:
        raise ApiError(404, "view_not_found", "This view is not in the case: it was deleted.")
    return row


def _view_conflict() -> ApiError:
    return ApiError(
        409,
        "view_conflict",
        "This view was changed in another tab or window after you opened it, so yours was not "
        "saved. Open the view again to see the newer version.",
    )


def _refs_json(body: WorkspaceViewIn) -> str:
    return json.dumps([r.model_dump(mode="json") for r in body.refs])


def _position_json(ref: ArtifactRef | None) -> str | None:
    return None if ref is None else _row_ref(ref).model_dump_json()


def _audit_saved(
    conn: sqlite3.Connection,
    store: CaseStore,
    case_id: str,
    view_id: str,
    rev: int,
    body: WorkspaceViewIn,
    name: str,
) -> None:
    _commit_after_audit(
        conn,
        store,
        case_id,
        "workspace_view_saved",
        view_id=view_id,
        view_revision=rev,
        name_sha256=sha256_hex(name),
        name_length=len(name),
        n_items=len(body.refs),
    )


@cases_router.get(
    "/{case_id}/review/views",
    response_model=WorkspaceViewList,
    responses=error_responses(400, 404),
    summary="The case's named workspace views, most recently changed first",
)
def list_views(case_id: CaseIdPath, response: Response, store: Store) -> WorkspaceViewList:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    with _db(store, case_id, write=False) as conn:
        rows = (
            []
            if conn is None
            else conn.execute(
                "SELECT * FROM views WHERE deleted = 0 ORDER BY updated DESC, view_id"
            ).fetchall()
        )
    return WorkspaceViewList(views=[_summary(r) for r in rows])


@cases_router.post(
    "/{case_id}/review/views",
    response_model=WorkspaceView,
    status_code=201,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Save a named workspace view (location, ticked records, last reviewed position)",
)
def create_view(
    case_id: CaseIdPath, body: WorkspaceViewIn, svc: Svc, store: Store
) -> WorkspaceView:
    case = _get(store, case_id)
    name = _clean_name(body.name)
    _check_case(case_id, [*body.refs, *([body.position] if body.position else [])])
    view_id = uuid.uuid4().hex
    with _db(store, case_id, write=True) as conn:
        assert conn is not None
        n = conn.execute("SELECT COUNT(*) FROM views WHERE deleted = 0").fetchone()[0]
        if n >= WORKSPACE_VIEWS_MAX:
            raise ApiError(
                409, "too_many_views", f"A case keeps at most {WORKSPACE_VIEWS_MAX} views."
            )
        now = store.now().isoformat()
        position = _position_json(body.position)
        conn.execute(
            "INSERT INTO views VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, 0)",
            (
                view_id,
                name,
                body.location,
                _refs_json(body),
                now,
                now,
                position,
                now if position else None,
            ),
        )
        _audit_saved(conn, store, case_id, view_id, 1, body, name)
        row = _live(conn, view_id)
    return _full(svc, store, case, row)


@cases_router.get(
    "/{case_id}/review/views/{view_id}",
    response_model=WorkspaceView,
    responses=error_responses(400, 404),
    summary="One workspace view, each saved ref resolved against the case as it is now",
)
def get_view(
    case_id: CaseIdPath, view_id: ViewIdPath, response: Response, svc: Svc, store: Store
) -> WorkspaceView:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    with _db(store, case_id, write=False) as conn:
        row = _live(conn, view_id)
    return _full(svc, store, case, row)


@cases_router.put(
    "/{case_id}/review/views/{view_id}",
    response_model=WorkspaceView,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Replace a workspace view (409 view_conflict when it changed since it was read)",
)
def update_view(
    case_id: CaseIdPath, view_id: ViewIdPath, body: WorkspaceViewUpdate, svc: Svc, store: Store
) -> WorkspaceView:
    case = _get(store, case_id)
    name = _clean_name(body.name)
    _check_case(case_id, [*body.refs, *([body.position] if body.position else [])])
    with _db(store, case_id, write=True) as conn:
        assert conn is not None
        cur = _live(conn, view_id)
        if cur["rev"] != body.expected_rev:
            raise _view_conflict()
        rev = cur["rev"] + 1
        now = store.now().isoformat()
        position = _position_json(body.position)
        conn.execute(
            "UPDATE views SET name = ?, location = ?, refs_json = ?, rev = ?, updated = ?,"
            " position_json = ?, position_at = ? WHERE view_id = ?",
            (
                name,
                body.location,
                _refs_json(body),
                rev,
                now,
                position,
                now if position else None,
                view_id,
            ),
        )
        _audit_saved(conn, store, case_id, view_id, rev, body, name)
        row = _live(conn, view_id)
    return _full(svc, store, case, row)


@cases_router.put(
    "/{case_id}/review/views/{view_id}/position",
    response_model=WorkspaceView,
    responses=error_responses(400, 404, 422),
    summary="Record the view's last reviewed position (last writer wins; no revision change)",
)
def move_view_position(
    case_id: CaseIdPath, view_id: ViewIdPath, body: WorkspaceViewPosition, svc: Svc, store: Store
) -> WorkspaceView:
    case = _get(store, case_id)
    _check_case(case_id, [body.ref])
    with _db(store, case_id, write=True) as conn:
        assert conn is not None
        _live(conn, view_id)
        conn.execute(
            "UPDATE views SET position_json = ?, position_at = ? WHERE view_id = ?",
            (_position_json(body.ref), store.now().isoformat(), view_id),
        )
        conn.execute("COMMIT")
        row = _live(conn, view_id)
    return _full(svc, store, case, row)


@cases_router.delete(
    "/{case_id}/review/views/{view_id}",
    status_code=204,
    response_class=Response,
    responses=error_responses(400, 404, 409, 500),
    summary="Delete a workspace view (its name is erased; the trail keeps that it existed)",
)
def delete_view(
    case_id: CaseIdPath,
    view_id: ViewIdPath,
    store: Store,
    expected_rev: Annotated[int, Query(ge=1)],
) -> Response:
    _get(store, case_id)
    with _db(store, case_id, write=True) as conn:
        if conn is None:
            raise not_found()
        cur = _live(conn, view_id)
        if cur["rev"] != expected_rev:
            raise _view_conflict()
        conn.execute(
            "UPDATE views SET deleted = 1, name = '', refs_json = '[]', position_json = NULL,"
            " rev = rev + 1, updated = ? WHERE view_id = ?",
            (store.now().isoformat(), view_id),
        )
        _commit_after_audit(
            conn,
            store,
            case_id,
            "workspace_view_deleted",
            view_id=view_id,
            view_revision=cur["rev"] + 1,
        )
    return Response(status_code=204)
