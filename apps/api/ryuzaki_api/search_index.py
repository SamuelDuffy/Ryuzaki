"""The per-case search index (review platform RP04): one SQLite file inside the case directory.

    <case_id>/index/search.sqlite      (dir 0700, file 0600, WAL, secure_delete)

- `w`: FTS5, contentless (`content=''`, `contentless_delete=1`), `unicode61 remove_diacritics
  0`: words, phrases and Boolean queries.
- `g`: FTS5, contentless, `trigram`: candidates for bounded globs.
- `docs`: one row per searched unit (a message's text, one record field, the words of one
  approved OCR derivative): ids, revisions, field, match source and locator. No text.
- `sources`: what each indexed source was indexed from (exhibit, bytes, reader revision,
  derivative, index revision). Every query compares it with the case first (`sync`).
- `search_runs` and `saved_queries`: the stored runs (the last `SEARCH_RUNS_KEPT`, with their
  breadcrumbs) and the examiner's saved queries. They hold the query text: case storage only.

Only tokens derived from case content are kept (the FTS tables are contentless), under the
case's own retention and permissions: the file goes when the case is deleted or expires,
because it lives in the case directory. Removing a source (exhibit deleted, derivative
revoked) deletes its rows, merges the FTS segments (`optimize`) so no tombstoned token stays,
and with `secure_delete` and `wal_checkpoint(TRUNCATE)` no freed page keeps its bytes.
Bumping `INDEX_REVISION` rebuilds every index on its next use.
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

INDEX_REVISION = "search-index-v1"
INDEX_DIR = "index"
INDEX_FILE = "search.sqlite"

_LOCK = threading.RLock()
_INDEX_TABLES = ("w", "g", "docs", "sources")


@dataclass(frozen=True)
class SourceKey:
    """One indexed source: an exhibit (`derivative_id` "") or one approved derivative of it."""

    file_id: str
    derivative_id: str
    file_sha256: str
    parse_revision: str


@dataclass(frozen=True)
class Doc:
    """One searched unit, as the producer reads it from the kept bytes (text never stored)."""

    artifact_id: str
    field: str
    match_source: str
    locator: dict[str, Any]
    text: str


@dataclass(frozen=True)
class DocRow:
    rowid: int
    artifact_id: str
    file_id: str
    field: str
    match_source: str
    derivative_id: str
    unit: int = -1
    """LE10: the transcript segment of a speech unit (several units of one artifact and field);
    -1 for every other unit (one per artifact and field)."""


def unit_of(locator: dict[str, Any]) -> int:
    seg = locator.get("segment_index")
    return seg if isinstance(seg, int) else -1


def index_lock() -> threading.RLock:
    """The lock every index read and write holds (re-entrant: hold it across a sync and the
    query that follows, or a revoke and its state change)."""
    return _LOCK


def index_path(case_dir: Path) -> Path:
    return case_dir / INDEX_DIR / INDEX_FILE


def _restrict(path: Path) -> None:
    for p in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
        with contextlib.suppress(FileNotFoundError):
            os.chmod(p, 0o600)


def _create_index_tables(db: sqlite3.Connection) -> None:
    db.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS w USING fts5(body, content='', "
        "contentless_delete=1, tokenize='unicode61 remove_diacritics 0')"
    )
    db.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS g USING fts5(body, content='', "
        "contentless_delete=1, tokenize='trigram')"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS docs (rowid INTEGER PRIMARY KEY, artifact_id TEXT NOT NULL,"
        " file_id TEXT NOT NULL, file_sha256 TEXT NOT NULL, parse_revision TEXT NOT NULL,"
        " field TEXT NOT NULL, match_source TEXT NOT NULL, derivative_id TEXT NOT NULL,"
        " locator TEXT NOT NULL)"
    )
    db.execute("CREATE INDEX IF NOT EXISTS docs_source ON docs (file_id, derivative_id)")
    db.execute(
        "CREATE TABLE IF NOT EXISTS sources (file_id TEXT NOT NULL, derivative_id TEXT NOT NULL,"
        " sha TEXT NOT NULL, parse_revision TEXT NOT NULL, index_revision TEXT NOT NULL,"
        " n_docs INTEGER NOT NULL, PRIMARY KEY (file_id, derivative_id))"
    )


@contextlib.contextmanager
def open_index(case_dir: Path, create: bool = True) -> Iterator[sqlite3.Connection | None]:
    """The case's index, created (or rebuilt after an `INDEX_REVISION` bump) as needed. With
    `create=False` and no index yet, yields None. One lock: requests are few."""
    path = index_path(case_dir)
    with _LOCK:
        if not path.exists():
            if not create or not case_dir.is_dir():
                yield None
                return
            path.parent.mkdir(mode=0o700, exist_ok=True)
            os.chmod(path.parent, 0o700)
        db = sqlite3.connect(path, timeout=10, isolation_level=None)
        try:
            _restrict(path)
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
            db.execute(
                "CREATE TABLE IF NOT EXISTS search_runs (seq INTEGER PRIMARY KEY AUTOINCREMENT,"
                " search_id TEXT UNIQUE NOT NULL, body TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS saved_queries (seq INTEGER PRIMARY KEY AUTOINCREMENT,"
                " saved_id TEXT UNIQUE NOT NULL, body TEXT NOT NULL)"
            )
            got = db.execute("SELECT value FROM meta WHERE key='index_revision'").fetchone()
            if got is None or got[0] != INDEX_REVISION:
                for t in _INDEX_TABLES:
                    db.execute(f"DROP TABLE IF EXISTS {t}")
                db.execute(
                    "INSERT OR REPLACE INTO meta (key, value) VALUES ('index_revision', ?)",
                    (INDEX_REVISION,),
                )
            _create_index_tables(db)
            _restrict(path)
            yield db
        finally:
            db.close()


def _delete_rows(db: sqlite3.Connection, where: str, params: tuple[str, ...]) -> int:
    ids = [r[0] for r in db.execute(f"SELECT rowid FROM docs WHERE {where}", params)]
    for i in ids:
        db.execute("DELETE FROM w WHERE rowid = ?", (i,))
        db.execute("DELETE FROM g WHERE rowid = ?", (i,))
    db.execute(f"DELETE FROM docs WHERE {where}", params)
    return len(ids)


def _scrub(db: sqlite3.Connection) -> None:
    """Merge the FTS segments (dropping deleted tokens) and truncate the WAL, so removed
    content survives in no page (secure_delete zeroes the freed ones)."""
    db.execute("INSERT INTO w(w) VALUES('optimize')")
    db.execute("INSERT INTO g(g) VALUES('optimize')")
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def remove_source(db: sqlite3.Connection, file_id: str, derivative_id: str | None = None) -> int:
    """Delete one source's rows now (every source of the exhibit when `derivative_id` is
    None) and scrub. Returns the units removed."""
    db.execute("BEGIN IMMEDIATE")
    if derivative_id is None:
        n = _delete_rows(db, "file_id = ?", (file_id,))
        db.execute("DELETE FROM sources WHERE file_id = ?", (file_id,))
    else:
        n = _delete_rows(db, "file_id = ? AND derivative_id = ?", (file_id, derivative_id))
        db.execute(
            "DELETE FROM sources WHERE file_id = ? AND derivative_id = ?", (file_id, derivative_id)
        )
    db.execute("COMMIT")
    _scrub(db)
    return n


def drop_file(case_dir: Path, file_id: str) -> None:
    """An exhibit left the case: its rows (original and derivatives) leave the index now."""
    with open_index(case_dir, create=False) as db:
        if db is not None:
            remove_source(db, file_id)


Producer = Callable[[SourceKey], list[Doc] | None]


def sync(
    db: sqlite3.Connection, expected: list[SourceKey], produce: Producer
) -> dict[tuple[str, str], tuple[str, int | None]]:
    """Bring the index in line with the case: sources whose revision changed (or that are new)
    are read again with `produce`, sources no longer expected are removed, and a source the
    producer can't read (None) is left out. Returns (file_id, derivative_id) -> (state, units)
    with state `indexed`, `reindexed` or `unavailable`."""
    have = {
        (r[0], r[1]): (r[2], r[3], r[4], r[5])
        for r in db.execute(
            "SELECT file_id, derivative_id, sha, parse_revision, index_revision, n_docs "
            "FROM sources"
        )
    }
    want = {(k.file_id, k.derivative_id): k for k in expected}
    out: dict[tuple[str, str], tuple[str, int | None]] = {}
    removed = False
    for key in sorted(set(have) - set(want)):
        db.execute("BEGIN IMMEDIATE")
        _delete_rows(db, "file_id = ? AND derivative_id = ?", key)
        db.execute("DELETE FROM sources WHERE file_id = ? AND derivative_id = ?", key)
        db.execute("COMMIT")
        removed = True
    for key, k in sorted(want.items()):
        cur = have.get(key)
        if cur is not None and cur[:3] == (k.file_sha256, k.parse_revision, INDEX_REVISION):
            out[key] = ("indexed", cur[3])
            continue
        docs = produce(k)
        db.execute("BEGIN IMMEDIATE")
        if cur is not None:
            _delete_rows(db, "file_id = ? AND derivative_id = ?", key)
            db.execute("DELETE FROM sources WHERE file_id = ? AND derivative_id = ?", key)
            removed = True
        if docs is None:
            db.execute("COMMIT")
            out[key] = ("unavailable", None)
            continue
        for d in docs:
            c = db.execute(
                "INSERT INTO docs (artifact_id, file_id, file_sha256, parse_revision, field,"
                " match_source, derivative_id, locator) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    d.artifact_id,
                    k.file_id,
                    k.file_sha256,
                    k.parse_revision,
                    d.field,
                    d.match_source,
                    k.derivative_id,
                    json.dumps(d.locator, sort_keys=True),
                ),
            )
            db.execute("INSERT INTO w (rowid, body) VALUES (?, ?)", (c.lastrowid, d.text))
            db.execute("INSERT INTO g (rowid, body) VALUES (?, ?)", (c.lastrowid, d.text))
        db.execute(
            "INSERT INTO sources (file_id, derivative_id, sha, parse_revision, index_revision,"
            " n_docs) VALUES (?, ?, ?, ?, ?, ?)",
            (
                k.file_id,
                k.derivative_id,
                k.file_sha256,
                k.parse_revision,
                INDEX_REVISION,
                len(docs),
            ),
        )
        db.execute("COMMIT")
        out[key] = ("indexed" if cur is None else "reindexed", len(docs))
    if removed:
        _scrub(db)
    return out


def fields(db: sqlite3.Connection) -> set[str]:
    return {r[0] for r in db.execute("SELECT DISTINCT field FROM docs")}


def candidates(db: sqlite3.Connection, sql: str, params: list[str]) -> list[DocRow]:
    """The docs the compiled query selects (every value bound, never formatted in)."""
    rows = db.execute(
        "SELECT rowid, artifact_id, file_id, field, match_source, derivative_id, locator "
        f"FROM docs WHERE rowid IN ({sql}) ORDER BY rowid",
        params,
    )
    return [DocRow(r[0], r[1], r[2], r[3], r[4], r[5], unit_of(json.loads(r[6]))) for r in rows]


# -- stored runs and saved queries ------------------------------------------------------------


def put_run(db: sqlite3.Connection, search_id: str, body: dict[str, Any], keep: int) -> None:
    db.execute("BEGIN IMMEDIATE")
    db.execute("DELETE FROM search_runs WHERE search_id = ?", (search_id,))
    db.execute(
        "INSERT INTO search_runs (search_id, body) VALUES (?, ?)", (search_id, json.dumps(body))
    )
    db.execute(
        "DELETE FROM search_runs WHERE seq NOT IN "
        "(SELECT seq FROM search_runs ORDER BY seq DESC LIMIT ?)",
        (keep,),
    )
    db.execute("COMMIT")


def drop_runs_hitting(db: sqlite3.Connection, derivative_ids: set[str]) -> int:
    """LE10: delete the stored runs with a hit on any of these derivatives (a redacted
    interval's spans leave the stored runs too, not only the index). Returns the runs dropped."""
    gone = [
        seq
        for seq, body in db.execute("SELECT seq, body FROM search_runs")
        if any(
            (h.get("derivative") or {}).get("derivative_id") in derivative_ids
            for h in json.loads(body).get("hits", [])
        )
    ]
    if gone:
        db.execute("BEGIN IMMEDIATE")
        db.executemany("DELETE FROM search_runs WHERE seq = ?", [(g,) for g in gone])
        db.execute("COMMIT")
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return len(gone)


def get_run(db: sqlite3.Connection, search_id: str) -> dict[str, Any] | None:
    got = db.execute("SELECT body FROM search_runs WHERE search_id = ?", (search_id,)).fetchone()
    return None if got is None else dict(json.loads(got[0]))


def has_run(case_dir: Path, search_id: str) -> bool:
    """Whether this case's index holds the run (read only; no index is created)."""
    path = index_path(case_dir)
    if not path.exists():
        return False
    with _LOCK:
        try:
            db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
        except sqlite3.Error:
            return False
        try:
            return (
                db.execute("SELECT 1 FROM search_runs WHERE search_id = ?", (search_id,)).fetchone()
                is not None
            )
        except sqlite3.Error:
            return False
        finally:
            db.close()


def put_saved(db: sqlite3.Connection, saved_id: str, body: dict[str, Any], keep: int) -> None:
    db.execute("BEGIN IMMEDIATE")
    db.execute(
        "INSERT OR REPLACE INTO saved_queries (saved_id, body) VALUES (?, ?)",
        (saved_id, json.dumps(body)),
    )
    db.execute(
        "DELETE FROM saved_queries WHERE seq NOT IN "
        "(SELECT seq FROM saved_queries ORDER BY seq DESC LIMIT ?)",
        (keep,),
    )
    db.execute("COMMIT")


def saved(db: sqlite3.Connection) -> list[dict[str, Any]]:
    return [
        dict(json.loads(r[0]))
        for r in db.execute("SELECT body FROM saved_queries ORDER BY seq DESC")
    ]


def get_saved(db: sqlite3.Connection, saved_id: str) -> dict[str, Any] | None:
    got = db.execute("SELECT body FROM saved_queries WHERE saved_id = ?", (saved_id,)).fetchone()
    return None if got is None else dict(json.loads(got[0]))
