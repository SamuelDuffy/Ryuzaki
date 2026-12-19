"""SQLite inspection oracle (SYNTHETIC ONLY). Deterministic, standard library only.

    uv run python scripts/make_sqlite_inspect.py
    # -> tests/fixtures/synthetic_only/sqlite_inspect/

A minimal SQLite page writer builds a database and its write-ahead log byte by byte, so every
page, cell, freeblock and frame offset is known by construction. The writer shares no code with
the inspector (`ryuzaki_core.ingest.sqlite_pages`). After writing, the files are opened with the
real `sqlite3` library on a temporary COPY (never the fixture itself) to prove SQLite accepts
them: `integrity_check` is `ok` and the rows read back are the ones written, with and without the
WAL.

Layout (page size 512, UTF-8, WAL mode in the header):
- page 1  sqlite_master (leaf table): `messages` (root 2) and `events` (root 5).
- page 2  `messages` leaf: rows 1, 2, 4 allocated; row 3's cell left in place as a freeblock (the
          way SQLite frees a cell with secure_delete off: first 4 bytes become the freeblock
          header, the rest stays).
- page 3  freelist trunk (one leaf: page 4).
- page 4  freelist leaf, holding an old leaf-page image (possible remnants).
- page 5  `events` interior table page: child 6 (keys <= 2), right-most child 7.
- page 6  `events` leaf: rows 1, 2.
- page 7  `events` leaf: row 3, whose payload spills to overflow page 8.
- page 8  overflow page of `events` row 3.

WAL (magic 0x377f0682, little-endian checksums, salts fixed):
- frame 1  page 2 with row 5 added (rows 1, 2, 4, 5); commit (db size 8).
- frame 2  page 2 with row 2 changed and row 4 removed (rows 1, 2, 5); commit.
- frame 3  page 6 changed, no commit after it: valid but uncommitted (SQLite ignores it).
- frame 4  page 2 written with other salts: a frame from an earlier WAL generation (invalid).

`expected.json` is the oracle: every offset in it is where this writer put the bytes.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import struct
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures" / "synthetic_only" / "sqlite_inspect"
DB_NAME = "harbour-chat.db"
WAL_NAME = "harbour-chat.db-wal"
PAGE = 512
N_PAGES = 8
SALT1, SALT2 = 0x5A17C0DE, 0x0BADF00D
STALE_SALT1, STALE_SALT2 = 0x01020304, 0x05060708

MESSAGES_SQL = "CREATE TABLE messages(id INTEGER PRIMARY KEY, sent_at INTEGER, body TEXT)"
EVENTS_SQL = "CREATE TABLE events(kind TEXT, detail BLOB)"

MESSAGES = {
    1: (1700000000, "Synthetic message one"),
    2: (1700000060, "Synthetic message two"),
    3: (1700000120, "Synthetic message three, later deleted"),
    4: (1700000180, "Synthetic message four"),
}
ROW5 = (1700000240, "Synthetic message five, added in the WAL")
ROW2_EDIT = (1700000060, "Synthetic message two, edited in the WAL")
EVENTS = {
    1: ("open", bytes(range(16))),
    2: ("close", bytes(range(16, 40))),
    3: ("dump", bytes((i * 7) % 251 for i in range(560))),
}
EVENTS_FRAME3 = {1: ("open", bytes(range(16))), 2: ("reopen", bytes(range(16, 40)))}
REMNANT = (1, "Synthetic remnant on a free page")

# -- encoding ---------------------------------------------------------------------------------


def varint(v: int) -> bytes:
    if v < 0:
        v += 1 << 64
    if v > 0x00FFFFFFFFFFFFFF:
        out = [v & 0xFF]
        v >>= 8
        for _ in range(8):
            out.append((v & 0x7F) | 0x80)
            v >>= 7
        return bytes(reversed(out))
    groups = [v & 0x7F]
    v >>= 7
    while v:
        groups.append((v & 0x7F) | 0x80)
        v >>= 7
    return bytes(reversed(groups))


def serial(v: Any) -> tuple[int, bytes]:
    if v is None:
        return 0, b""
    if isinstance(v, bytes):
        return 12 + 2 * len(v), v
    if isinstance(v, str):
        b = v.encode()
        return 13 + 2 * len(b), b
    if v == 0:
        return 8, b""
    if v == 1:
        return 9, b""
    for t, n in ((1, 1), (2, 2), (3, 3), (4, 4), (5, 6), (6, 8)):
        if -(1 << (8 * n - 1)) <= v < (1 << (8 * n - 1)):
            return t, v.to_bytes(n, "big", signed=True)
    raise ValueError("int too large")


def record(values: tuple[Any, ...]) -> bytes:
    types, body = zip(*(serial(v) for v in values), strict=True)
    tail = b"".join(varint(t) for t in types)
    size = len(tail) + 1
    if size + 1 > 127:
        raise ValueError("header too long for this writer")
    return varint(size) + tail + b"".join(body)


def local_size(p: int) -> int:
    u = PAGE
    x = u - 35
    if p <= x:
        return p
    m = ((u - 12) * 32 // 255) - 23
    k = m + ((p - m) % (u - 4))
    return k if k <= x else m


@dataclass
class Cell:
    rowid: int
    data: bytes
    payload: bytes
    local: int
    overflow: bytes = b""


def leaf_cell(rowid: int, values: tuple[Any, ...], overflow_page: int = 0) -> Cell:
    payload = record(values)
    local = local_size(len(payload))
    data = varint(len(payload)) + varint(rowid) + payload[:local]
    rest = payload[local:]
    if rest:
        if not overflow_page:
            raise ValueError("payload spills but no overflow page given")
        data += struct.pack(">I", overflow_page)
    return Cell(rowid, data, payload, local, rest)


# -- pages ------------------------------------------------------------------------------------


@dataclass
class Placed:
    page: bytearray
    cells: dict[int, int]  # rowid -> offset in page
    free: list[tuple[int, int]]  # (offset, size) freeblocks
    content_start: int
    ptr_array: int


def btree_page(
    ptype: int,
    cells: list[Cell],
    order: list[int | Cell],
    hdr: int = 0,
    right: int | None = None,
    head: bytes | None = None,
) -> Placed:
    """`cells` in key order (pointer array); `order` lists what is written from the end of the
    page backwards: a rowid of `cells` or a dead Cell left as a freeblock."""
    page = bytearray(PAGE)
    if head:
        page[: len(head)] = head
    by_id = {c.rowid: c for c in cells}
    pos = PAGE
    offsets: dict[int, int] = {}
    free: list[tuple[int, int]] = []
    for item in order:
        data = by_id[item].data if isinstance(item, int) else item.data
        pos -= len(data)
        page[pos : pos + len(data)] = data
        if isinstance(item, int):
            offsets[item] = pos
        else:
            free.append((pos, len(data)))
    free.sort()
    for i, (off, size) in enumerate(free):
        nxt = free[i + 1][0] if i + 1 < len(free) else 0
        page[off : off + 4] = struct.pack(">HH", nxt, size)
    interior = ptype in (2, 5)
    h = struct.pack(">BHHHB", ptype, free[0][0] if free else 0, len(cells), pos, 0)
    if interior:
        h += struct.pack(">I", right or 0)
    page[hdr : hdr + len(h)] = h
    ptr = hdr + len(h)
    for i, c in enumerate(cells):
        page[ptr + 2 * i : ptr + 2 * i + 2] = struct.pack(">H", offsets[c.rowid])
    if ptr + 2 * len(cells) > pos:
        raise ValueError("page overflow")
    return Placed(page, offsets, free, pos, ptr)


def interior_cell(child: int, key: int) -> Cell:
    data = struct.pack(">I", child) + varint(key)
    return Cell(key, data, b"", 0)


def db_header() -> bytes:
    h = bytearray(100)
    h[0:16] = b"SQLite format 3\x00"
    struct.pack_into(">H", h, 16, PAGE)
    h[18], h[19], h[20], h[21], h[22], h[23] = 2, 2, 0, 64, 32, 32
    struct.pack_into(">I", h, 24, 3)  # file change counter
    struct.pack_into(">I", h, 28, N_PAGES)
    struct.pack_into(">I", h, 32, 3)  # first freelist trunk
    struct.pack_into(">I", h, 36, 2)  # freelist pages
    struct.pack_into(">I", h, 40, 1)  # schema cookie
    struct.pack_into(">I", h, 44, 4)  # schema format
    struct.pack_into(">I", h, 56, 1)  # UTF-8
    struct.pack_into(">I", h, 92, 3)  # version-valid-for
    struct.pack_into(">I", h, 96, 3045001)
    return bytes(h)


def messages_page(rows: dict[int, tuple[int, str]], dead: list[Cell] | None = None) -> Placed:
    cells = [leaf_cell(r, (None, *rows[r])) for r in sorted(rows)]
    order: list[int | Cell] = []
    # Write order = insertion order; dead cells sit where they were written.
    for r in sorted(set(rows) | {c.rowid for c in dead or []}):
        if r in rows:
            order.append(r)
        else:
            order.append(next(c for c in dead or [] if c.rowid == r))
    return btree_page(13, cells, order)


def events_leaf(rows: dict[int, tuple[str, bytes]], overflow_page: int = 0) -> tuple[Placed, Cell]:
    cells = [leaf_cell(r, rows[r], overflow_page) for r in sorted(rows)]
    return btree_page(13, cells, [c.rowid for c in cells]), cells[-1]


# -- WAL --------------------------------------------------------------------------------------


def wal_checksum(data: bytes, s0: int, s1: int) -> tuple[int, int]:
    words = struct.unpack(f"<{len(data) // 4}I", data)
    for i in range(0, len(words), 2):
        s0 = (s0 + words[i] + s1) & 0xFFFFFFFF
        s1 = (s1 + words[i + 1] + s0) & 0xFFFFFFFF
    return s0, s1


def build() -> tuple[bytes, bytes, dict[str, Any]]:
    # page 1: schema
    schema = [
        leaf_cell(1, ("table", "messages", "messages", 2, MESSAGES_SQL)),
        leaf_cell(2, ("table", "events", "events", 5, EVENTS_SQL)),
    ]
    p1 = btree_page(13, schema, [1, 2], hdr=100, head=db_header())
    # page 2: messages; row 3 freed in place.
    dead3 = leaf_cell(3, (None, *MESSAGES[3]))
    live = {r: v for r, v in MESSAGES.items() if r != 3}
    p2 = messages_page(live, [dead3])
    # page 3: freelist trunk, page 4: its leaf (old page image).
    p3 = bytearray(PAGE)
    p3[0:12] = struct.pack(">III", 0, 1, 4)
    old = btree_page(13, [leaf_cell(REMNANT[0], (None, 1600000000, REMNANT[1]))], [REMNANT[0]])
    p4 = bytearray(old.page)
    # events: interior 5 -> leaves 6, 7; row 3 overflows to page 8.
    p6, _ = events_leaf({k: EVENTS[k] for k in (1, 2)})
    p7, big = events_leaf({3: EVENTS[3]}, overflow_page=8)
    p5 = btree_page(5, [interior_cell(6, 2)], [2], right=7)
    p8 = bytearray(PAGE)
    p8[0:4] = struct.pack(">I", 0)
    p8[4 : 4 + len(big.overflow)] = big.overflow
    if len(big.overflow) > PAGE - 4:
        raise ValueError("one overflow page expected")
    pages = [p1.page, p2.page, p3, p4, p5.page, p6.page, p7.page, p8]
    db = b"".join(bytes(p) for p in pages)

    # WAL
    f1 = messages_page({**live, 5: ROW5})
    f2 = messages_page({1: MESSAGES[1], 2: ROW2_EDIT, 5: ROW5})
    f3, _ = events_leaf(EVENTS_FRAME3)
    f4 = messages_page({1: MESSAGES[1]})
    frames = [
        (2, N_PAGES, f1, SALT1, SALT2),
        (2, N_PAGES, f2, SALT1, SALT2),
        (6, 0, f3, SALT1, SALT2),
        (2, N_PAGES, f4, STALE_SALT1, STALE_SALT2),
    ]
    head = struct.pack(">IIIIII", 0x377F0682, 3007000, PAGE, 0, SALT1, SALT2)
    s0, s1 = wal_checksum(head, 0, 0)
    wal = bytearray(head + struct.pack(">II", s0, s1))
    frame_meta = []
    for n, (pgno, commit, placed, a, b) in enumerate(frames, start=1):
        fh = struct.pack(">IIII", pgno, commit, a, b)
        c0, c1 = wal_checksum(fh[:8] + bytes(placed.page), s0, s1)
        if a == SALT1:
            s0, s1 = c0, c1
        off = len(wal)
        wal += fh + struct.pack(">II", c0, c1) + bytes(placed.page)
        frame_meta.append(
            {
                "frame": n,
                "page": pgno,
                "commit_size": commit,
                "salt1": a,
                "salt2": b,
                "frame_offset": off,
                "page_offset": off + 24,
                "cells": {str(r): o for r, o in placed.cells.items()},
            }
        )

    def offs(placed: Placed, page_no: int) -> dict[str, dict[str, int]]:
        base = (page_no - 1) * PAGE
        return {
            str(r): {"cell_offset": o, "file_offset": base + o} for r, o in placed.cells.items()
        }

    expected: dict[str, Any] = {
        "db": DB_NAME,
        "wal_file": WAL_NAME,
        "page_size": PAGE,
        "page_count": N_PAGES,
        "text_encoding": "utf-8",
        "freelist": {"trunk": 3, "count": 2, "pages": [3, 4]},
        "tables": {
            "messages": {"root": 2, "pages": [2]},
            "events": {"root": 5, "pages": [5, 6, 7, 8]},
        },
        "schema_cells": offs(p1, 1),
        "messages": offs(p2, 2),
        "messages_content_start": p2.content_start,
        "freeblocks": [
            {"page": 2, "offset": o, "size": s, "file_offset": PAGE + o} for o, s in p2.free
        ],
        "deleted_row_3_cell_offset": p2.free[0][0],
        "events": {
            "1": {"page": 6, **offs(p6, 6)["1"]},
            "2": {"page": 6, **offs(p6, 6)["2"]},
            "3": {
                "page": 7,
                **offs(p7, 7)["3"],
                "payload_bytes": len(big.payload),
                "local_bytes": big.local,
                "overflow_pages": [8],
            },
        },
        "events_interior_cell_offset": p5.cells[2],
        "wal": {
            "magic": "0x377f0682",
            "salt1": SALT1,
            "salt2": SALT2,
            "frames": frame_meta,
            "committed": [1, 2],
            "uncommitted": [3],
            "invalid": [4],
        },
        "rows_main": {"messages": [1, 2, 4], "events": [1, 2, 3]},
        "rows_current": {"messages": [1, 2, 5], "events": [1, 2, 3]},
        "row_states": {
            "1": "unchanged",
            "2": "changed_in_wal",
            "4": "absent_after_commit",
            "5": "added_in_wal",
        },
    }
    return db, bytes(wal), expected


def verify(db: bytes, wal: bytes) -> None:
    """Open COPIES with the real SQLite library: it must accept them and read the rows back."""
    with tempfile.TemporaryDirectory() as tmp:
        main_only = Path(tmp) / "main.db"
        main_only.write_bytes(db)
        con = sqlite3.connect(main_only)
        assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert con.execute("PRAGMA freelist_count").fetchone() == (2,)
        got = con.execute("SELECT id, sent_at, body FROM messages ORDER BY id").fetchall()
        assert got == [(r, *MESSAGES[r]) for r in (1, 2, 4)], got
        ev = con.execute("SELECT rowid, kind, detail FROM events ORDER BY rowid").fetchall()
        assert ev == [(r, *EVENTS[r]) for r in (1, 2, 3)]
        con.close()

        with_wal = Path(tmp) / "w.db"
        with_wal.write_bytes(db)
        (Path(tmp) / "w.db-wal").write_bytes(wal)
        con = sqlite3.connect(with_wal)
        assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        got = con.execute("SELECT id, sent_at, body FROM messages ORDER BY id").fetchall()
        assert got == [(1, *MESSAGES[1]), (2, *ROW2_EDIT), (5, *ROW5)], got
        ev = con.execute("SELECT rowid, kind FROM events ORDER BY rowid").fetchall()
        assert ev == [(1, "open"), (2, "close"), (3, "dump")], ev  # frame 3 not committed
        con.close()


def main() -> None:
    db, wal, expected = build()
    verify(db, wal)
    expected["sha256"] = {
        DB_NAME: hashlib.sha256(db).hexdigest(),
        WAL_NAME: hashlib.sha256(wal).hexdigest(),
    }
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    (OUT / DB_NAME).write_bytes(db)
    (OUT / WAL_NAME).write_bytes(wal)
    (OUT / "expected.json").write_text(json.dumps(expected, indent=1, sort_keys=True) + "\n")
    print(f"wrote {OUT.relative_to(ROOT)} ({len(db)} + {len(wal)} bytes)")


if __name__ == "__main__":
    main()
