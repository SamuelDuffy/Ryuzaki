"""The per-case chunk store (semantic retrieval SR02): one SQLite file beside the search index.

    <case_id>/index/chunks.sqlite      (dir 0700, file 0600, WAL, secure_delete)

- `sources`: one row per chunked source (an exhibit, or one approved OCR derivative): the exact
  revision it was read from, its type, state (`indexed`, `failed`, `unsupported`) and counts,
  and the embedding it was vectorized with ('' = none).
- `chunks`: one row per window: the `TextChunk` record (positions only, no text) and its
  float32 vector (NULL when no embedding model is configured).
- `jobs`: the last `JOBS_KEPT` build jobs (ids, counts, versions; no text).

The store holds no text. A source whose revision, chunk record version, chunker or embedding
changed is chunked again; every other source is reused (an incremental build). Removing a
source (exhibit deleted, derivative revoked) deletes its rows and checkpoints the WAL with
`secure_delete` on, so no freed page keeps a vector. The file lives in the case directory and
goes with the case. Every read and write holds `search_index.index_lock()`.
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
from ryuzaki_core.schemas.evidence import digest_id
from ryuzaki_core.schemas.text_chunks import CHUNK_RECORD_VERSION, EmbedderPin, TextChunk
from ryuzaki_core.search.chunks import CHUNKING

from .search_index import INDEX_DIR, index_lock

CHUNKS_FILE = "chunks.sqlite"
JOBS_KEPT = 50
STORE_REVISION = digest_id(
    {"record_version": CHUNK_RECORD_VERSION, "chunking": CHUNKING.model_dump(mode="json")}
)
"""A change to the record version or the chunker drops every stored chunk."""


def embedder_key(pin: EmbedderPin | None) -> str:
    return "" if pin is None else digest_id(pin.model_dump(mode="json"))


@dataclass(frozen=True)
class StoredSource:
    file_id: str
    derivative_id: str
    sha: str
    parse_revision: str
    source_type: str
    language: str
    state: str
    n_units: int
    n_skipped: int
    n_chunks: int
    embedder: str


@dataclass(frozen=True)
class NewSource:
    """One source as just read: its rows replace the stored ones."""

    file_id: str
    derivative_id: str
    sha: str
    parse_revision: str
    source_type: str
    language: str
    state: str
    n_units: int
    n_skipped: int
    chunks: list[TextChunk]
    vectors: npt.NDArray[np.float32] | None
    embedder: str


def chunks_path(case_dir: Path) -> Path:
    return case_dir / INDEX_DIR / CHUNKS_FILE


def _restrict(path: Path) -> None:
    for p in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
        with contextlib.suppress(FileNotFoundError):
            os.chmod(p, 0o600)


@contextlib.contextmanager
def open_chunks(case_dir: Path, create: bool = True) -> Iterator[sqlite3.Connection | None]:
    """The case's chunk store (created, or emptied after a `STORE_REVISION` change). With
    `create=False` and no store yet, yields None."""
    path = chunks_path(case_dir)
    with index_lock():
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
            got = db.execute("SELECT value FROM meta WHERE key='store_revision'").fetchone()
            if got is None or got[0] != STORE_REVISION:
                db.execute("DROP TABLE IF EXISTS sources")
                db.execute("DROP TABLE IF EXISTS chunks")
                db.execute(
                    "INSERT OR REPLACE INTO meta (key, value) VALUES ('store_revision', ?)",
                    (STORE_REVISION,),
                )
            db.execute(
                "CREATE TABLE IF NOT EXISTS sources (file_id TEXT NOT NULL, derivative_id TEXT"
                " NOT NULL, sha TEXT NOT NULL, parse_revision TEXT NOT NULL, source_type TEXT NOT"
                " NULL, language TEXT NOT NULL, state TEXT NOT NULL, n_units INTEGER NOT NULL,"
                " n_skipped INTEGER NOT NULL, n_chunks INTEGER NOT NULL, embedder TEXT NOT NULL,"
                " PRIMARY KEY (file_id, derivative_id))"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS chunks (rowid INTEGER PRIMARY KEY, chunk_id TEXT NOT"
                " NULL, file_id TEXT NOT NULL, derivative_id TEXT NOT NULL, artifact_id TEXT NOT"
                " NULL, record TEXT NOT NULL, vector BLOB)"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS chunks_source ON chunks (file_id, derivative_id)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS jobs (seq INTEGER PRIMARY KEY AUTOINCREMENT,"
                " job_id TEXT UNIQUE NOT NULL, body TEXT NOT NULL)"
            )
            _restrict(path)
            yield db
        finally:
            db.close()


def stored(db: sqlite3.Connection) -> dict[tuple[str, str], StoredSource]:
    rows = db.execute(
        "SELECT file_id, derivative_id, sha, parse_revision, source_type, language, state,"
        " n_units, n_skipped, n_chunks, embedder FROM sources"
    )
    return {(r[0], r[1]): StoredSource(*r) for r in rows}


def _delete(db: sqlite3.Connection, file_id: str, derivative_id: str | None) -> None:
    if derivative_id is None:
        db.execute("DELETE FROM chunks WHERE file_id = ?", (file_id,))
        db.execute("DELETE FROM sources WHERE file_id = ?", (file_id,))
    else:
        args = (file_id, derivative_id)
        db.execute("DELETE FROM chunks WHERE file_id = ? AND derivative_id = ?", args)
        db.execute("DELETE FROM sources WHERE file_id = ? AND derivative_id = ?", args)


def _scrub(db: sqlite3.Connection) -> None:
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def remove(db: sqlite3.Connection, keys: list[tuple[str, str]]) -> None:
    if not keys:
        return
    db.execute("BEGIN IMMEDIATE")
    for f, d in keys:
        _delete(db, f, d)
    db.execute("COMMIT")
    _scrub(db)


def replace(db: sqlite3.Connection, src: NewSource) -> None:
    db.execute("BEGIN IMMEDIATE")
    _delete(db, src.file_id, src.derivative_id)
    for i, c in enumerate(src.chunks):
        vec = None if src.vectors is None else src.vectors[i].astype("<f4").tobytes()
        db.execute(
            "INSERT INTO chunks (chunk_id, file_id, derivative_id, artifact_id, record, vector)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                c.chunk_id,
                src.file_id,
                src.derivative_id,
                c.artifact_id,
                c.model_dump_json(),
                vec,
            ),
        )
    db.execute(
        "INSERT INTO sources (file_id, derivative_id, sha, parse_revision, source_type, language,"
        " state, n_units, n_skipped, n_chunks, embedder) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            src.file_id,
            src.derivative_id,
            src.sha,
            src.parse_revision,
            src.source_type,
            src.language,
            src.state,
            src.n_units,
            src.n_skipped,
            len(src.chunks),
            src.embedder,
        ),
    )
    db.execute("COMMIT")


def load(
    db: sqlite3.Connection, sources: list[tuple[str, str]], dims: int
) -> tuple[list[TextChunk], npt.NDArray[np.float32]]:
    """The chunks of these sources that have a vector, in store order, and their matrix."""
    chunks: list[TextChunk] = []
    vecs: list[npt.NDArray[np.float32]] = []
    for f, d in sources:
        for record, blob in db.execute(
            "SELECT record, vector FROM chunks WHERE file_id = ? AND derivative_id = ? AND"
            " vector IS NOT NULL ORDER BY rowid",
            (f, d),
        ):
            v = np.frombuffer(blob, dtype="<f4")
            if v.shape[0] != dims:
                continue
            chunks.append(TextChunk.model_validate_json(record))
            vecs.append(v)
    matrix = np.vstack(vecs).astype(np.float32) if vecs else np.zeros((0, dims), np.float32)
    return chunks, matrix


def drop_file(case_dir: Path, file_id: str) -> None:
    """An exhibit left the case: its chunks (original and derivatives) go now."""
    with open_chunks(case_dir, create=False) as db:
        if db is not None:
            db.execute("BEGIN IMMEDIATE")
            _delete(db, file_id, None)
            db.execute("COMMIT")
            _scrub(db)


def drop_derivative(case_dir: Path, file_id: str, derivative_id: str) -> None:
    """A derivative was revoked: its chunks go now."""
    with open_chunks(case_dir, create=False) as db:
        if db is not None:
            remove(db, [(file_id, derivative_id)])


def put_job(db: sqlite3.Connection, job_id: str, body: dict[str, Any]) -> None:
    db.execute("BEGIN IMMEDIATE")
    db.execute(
        "INSERT OR REPLACE INTO jobs (job_id, body) VALUES (?, ?)", (job_id, json.dumps(body))
    )
    db.execute(
        "DELETE FROM jobs WHERE seq NOT IN (SELECT seq FROM jobs ORDER BY seq DESC LIMIT ?)",
        (JOBS_KEPT,),
    )
    db.execute("COMMIT")


def jobs(db: sqlite3.Connection) -> list[dict[str, Any]]:
    return [dict(json.loads(r[0])) for r in db.execute("SELECT body FROM jobs ORDER BY seq DESC")]
