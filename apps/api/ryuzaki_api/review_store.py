"""The examiner's review records of one case (RP05): `<case>/review/review.sqlite`.

Tables (one database per case, 0600, WAL; deleted with the case directory):

    items      artifact_id PK, ref_json, state (NULL = unreviewed), rev, updated_at
    tags       artifact_id, tag_cf (casefolded), tag, tag_id (digest of case and tag_cf)
    bookmarks  artifact_id, breadcrumb_json (reserved for RP04's DiscoveryBreadcrumb)
    notes      note_id, artifact_id, anchor_json, body, rev, created, updated, deleted
    ops        op_id, action, selection_sha256, artifact_ids_json, refs_json, results_json,
               n_req, n_applied, n_conflict, at, and (FF10) undo_json (each item's revision
               after the operation and the value it had before, null when the operation did
               not change it), reverses_op_id, reversed_by, tag_json (a tag operation's label)
    views      view_id, name, location, refs_json, rev, created, updated, position_json,
               position_at, deleted (FF10: the examiner's named workspace views)

Review is not evidence: it is never part of the case snapshot, and nothing here reads or writes
an exhibit's bytes or the case manifest. An item row is kept once made (its state may go back to
NULL), so its revision only ever grows. Nothing here logs a tag, a note or any text.
"""

from __future__ import annotations

import os
import sqlite3
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, cast

from ryuzaki_core.schemas.evidence import digest_id

from .review_blinding import active_session
from .transport_review import (
    ReviewFacets,
    ReviewItemState,
    ReviewState,
    ReviewStateFilter,
    ReviewTag,
    ReviewTagCount,
)

if TYPE_CHECKING:
    from .cases import CaseStore
    from .transport_artifacts import ArtifactRow

REVIEW_STATES: tuple[ReviewState, ...] = ("reviewed", "needs_follow_up", "not_relevant")
FILTER_STATES: tuple[ReviewStateFilter, ...] = ("unreviewed", *REVIEW_STATES)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    artifact_id TEXT PRIMARY KEY,
    ref_json TEXT NOT NULL,
    state TEXT,
    rev INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tags (
    artifact_id TEXT NOT NULL,
    tag_cf TEXT NOT NULL,
    tag TEXT NOT NULL,
    tag_id TEXT NOT NULL,
    PRIMARY KEY (artifact_id, tag_cf)
);
CREATE INDEX IF NOT EXISTS tags_by_id ON tags (tag_id);
CREATE TABLE IF NOT EXISTS bookmarks (
    artifact_id TEXT PRIMARY KEY,
    breadcrumb_json TEXT
);
CREATE TABLE IF NOT EXISTS notes (
    note_id TEXT PRIMARY KEY,
    artifact_id TEXT NOT NULL,
    anchor_json TEXT NOT NULL,
    body TEXT NOT NULL,
    rev INTEGER NOT NULL,
    created TEXT NOT NULL,
    updated TEXT NOT NULL,
    deleted INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS notes_by_item ON notes (artifact_id);
CREATE TABLE IF NOT EXISTS ops (
    op_id TEXT PRIMARY KEY,
    action TEXT NOT NULL,
    selection_sha256 TEXT NOT NULL,
    artifact_ids_json TEXT NOT NULL,
    refs_json TEXT NOT NULL,
    results_json TEXT NOT NULL,
    n_req INTEGER NOT NULL,
    n_applied INTEGER NOT NULL,
    n_conflict INTEGER NOT NULL,
    at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS views (
    view_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    location TEXT NOT NULL,
    refs_json TEXT NOT NULL,
    rev INTEGER NOT NULL,
    created TEXT NOT NULL,
    updated TEXT NOT NULL,
    position_json TEXT,
    position_at TEXT,
    deleted INTEGER NOT NULL DEFAULT 0
);
"""
# FF10: columns added to `ops` after RP05. A database made before them gets them on open; its
# older operations keep NULL `undo_json` and are reported as not reversible.
_OPS_ADDED = (
    ("undo_json", "TEXT"),
    ("reverses_op_id", "TEXT"),
    ("reversed_by", "TEXT"),
    ("tag_json", "TEXT"),
)


def review_path(store: CaseStore, case_id: str) -> Path:
    return store._case_dir(case_id) / "review" / "review.sqlite"


def open_db(store: CaseStore, case_id: str, *, create: bool) -> sqlite3.Connection | None:
    """The case's review database (autocommit: callers open their own transactions), or None
    when it does not exist and `create` is false. Created 0600 in a 0700 directory."""
    path = review_path(store, case_id)
    if not path.exists():
        if not create:
            return None
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
    conn = sqlite3.connect(path, isolation_level=None, timeout=10.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    conn.executescript(_SCHEMA)
    have = {r["name"] for r in conn.execute("PRAGMA table_info(ops)")}
    for name, kind in _OPS_ADDED:
        if name not in have:
            try:
                conn.execute(f"ALTER TABLE ops ADD COLUMN {name} {kind}")
            except sqlite3.OperationalError as e:  # another connection added it meanwhile
                if "duplicate column" not in str(e):
                    raise
    return conn


def tag_id_of(case_id: str, tag: str) -> str:
    """A tag's id: a digest of the case and the casefolded label (never the label in a URL)."""
    return digest_id({"case_id": case_id, "tag": tag.casefold()})


# -- reading ----------------------------------------------------------------------------------


@dataclass
class ReviewView:
    """Every review record of a case, in memory (case-scale: one entry per reviewed item)."""

    items: dict[str, ReviewItemState] = field(default_factory=dict)

    def get(self, artifact_id: str) -> ReviewItemState:
        return self.items.get(artifact_id) or ReviewItemState(artifact_id=artifact_id, rev=0)


def _states(conn: sqlite3.Connection, ids: Sequence[str] | None) -> dict[str, ReviewItemState]:
    where = ""
    args: tuple[str, ...] = ()
    if ids is not None:
        if not ids:
            return {}
        where = f" WHERE artifact_id IN ({','.join('?' * len(ids))})"
        args = tuple(ids)
    items = {
        r["artifact_id"]: (r["state"], r["rev"])
        for r in conn.execute(f"SELECT artifact_id, state, rev FROM items{where}", args)
    }
    tags: dict[str, list[ReviewTag]] = {}
    for r in conn.execute(
        f"SELECT artifact_id, tag_id, tag FROM tags{where} ORDER BY tag_cf",
        args,
    ):
        tags.setdefault(r["artifact_id"], []).append(ReviewTag(tag_id=r["tag_id"], tag=r["tag"]))
    marks = {
        r["artifact_id"] for r in conn.execute(f"SELECT artifact_id FROM bookmarks{where}", args)
    }
    notes = Counter(
        r["artifact_id"]
        for r in conn.execute(
            f"SELECT artifact_id FROM notes{where}{' AND' if where else ' WHERE'} deleted = 0",
            args,
        )
    )
    return {
        a: ReviewItemState(
            artifact_id=a,
            state=cast(ReviewState | None, state),
            rev=rev,
            tags=tuple(tags.get(a, [])),
            bookmarked=a in marks,
            n_notes=notes[a],
        )
        for a, (state, rev) in items.items()
    }


def all_states(conn: sqlite3.Connection) -> dict[str, ReviewItemState]:
    return _states(conn, None)


def item_states(conn: sqlite3.Connection, ids: Sequence[str]) -> dict[str, ReviewItemState]:
    """The records of these items, chunked under SQLite's variable limit."""
    out: dict[str, ReviewItemState] = {}
    for i in range(0, len(ids), 500):
        out.update(_states(conn, ids[i : i + 500]))
    return out


def review_view(store: CaseStore, case_id: str) -> ReviewView:
    # ER07: review records are the examiner's own annotations; a review session withholds them.
    if active_session(store.raw(case_id)) is not None:
        return ReviewView()
    conn = open_db(store, case_id, create=False)
    if conn is None:
        return ReviewView()
    try:
        return ReviewView(all_states(conn))
    finally:
        conn.close()


# -- the artifact table's review filter and facets --------------------------------------------


@dataclass(frozen=True)
class ReviewFilter:
    """The table's review filters (URL keys `rv`, `bm`, `tg`). Empty = no filter."""

    states: tuple[ReviewStateFilter, ...] = ()
    bookmarked: bool = False
    tag_id: str | None = None

    @classmethod
    def of(
        cls, states: Iterable[ReviewStateFilter] | None, bookmarked: bool, tag_id: str | None
    ) -> ReviewFilter:
        return cls(tuple(sorted(set(states or ()))), bookmarked, tag_id)

    @property
    def empty(self) -> bool:
        return not self.states and not self.bookmarked and self.tag_id is None

    def digest(self, scope_digest: str) -> str:
        """The cursor's query digest: the ArtifactScope's own when no review filter is set."""
        if self.empty:
            return scope_digest
        return digest_id(
            {
                "scope": scope_digest,
                "review_states": list(self.states),
                "bookmarked": self.bookmarked,
                "tag_id": self.tag_id,
            }
        )

    def admits(self, view: ReviewView, artifact_id: str) -> bool:
        if self.empty:
            return True
        it = view.items.get(artifact_id)
        state = (it.state if it else None) or "unreviewed"
        if self.states and state not in self.states:
            return False
        if self.bookmarked and not (it and it.bookmarked):
            return False
        return self.tag_id is None or bool(it and any(t.tag_id == self.tag_id for t in it.tags))


def review_facets(
    view: ReviewView, rows: Sequence[ArtifactRow], page: Sequence[ArtifactRow]
) -> ReviewFacets:
    """Counts over `rows` (the scope without the review filters) and the page rows' records."""
    states: Counter[str] = Counter()
    tags: Counter[str] = Counter()
    labels: dict[str, str] = {}
    marked = with_notes = 0
    for r in rows:
        it = view.items.get(r.artifact_id)
        states[(it.state if it else None) or "unreviewed"] += 1
        if it is None:
            continue
        marked += it.bookmarked
        with_notes += it.n_notes > 0
        for t in it.tags:
            tags[t.tag_id] += 1
            labels[t.tag_id] = t.tag
    return ReviewFacets(
        n_rows=len(rows),
        states={s: states[s] for s in FILTER_STATES},
        n_bookmarked=marked,
        n_with_notes=with_notes,
        tags=[
            ReviewTagCount(tag_id=t, tag=labels[t], n_rows=n)
            for t, n in sorted(tags.items(), key=lambda x: (labels[x[0]].casefold(), x[0]))
        ],
        items=[view.items[r.artifact_id] for r in page if r.artifact_id in view.items],
    )
