"""LOWLEVEL: the SQLite byte parser against a hand-built database and WAL with known offsets.

The oracle (`expected.json`) holds the offsets where `scripts/make_sqlite_inspect.py` wrote each
cell, freeblock, page and frame; that writer shares no code with the parser, and the real SQLite
library accepted its output (checked on a temporary copy when it was generated). Offsets are
also cross-checked here straight from the bytes (the synthetic text sits inside the cell the
parser names).
"""

from __future__ import annotations

import ast
import hashlib
import json
import random
import struct
from pathlib import Path
from typing import Any

import pytest
from ryuzaki_core.ingest import sqlite_pages as sp
from ryuzaki_core.ingest.sqlite_pages import SqliteFormatError, inspect, page_regions

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "sqlite_inspect"
EXP: dict[str, Any] = json.loads((FIX / "expected.json").read_text(encoding="utf-8"))
DB = (FIX / EXP["db"]).read_bytes()
WAL = (FIX / EXP["wal_file"]).read_bytes()
PS = EXP["page_size"]


def _rows(insp: sp.Inspection, table: str) -> dict[int, Any]:
    return {r.rowid: r for r in insp.rows if r.table == table}


def test_fixture_bytes_are_pinned() -> None:
    assert hashlib.sha256(DB).hexdigest() == EXP["sha256"][EXP["db"]]
    assert hashlib.sha256(WAL).hexdigest() == EXP["sha256"][EXP["wal_file"]]


def test_parser_never_uses_the_sqlite_library() -> None:
    src = Path(sp.__file__).read_text(encoding="utf-8")
    names = set()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    assert not any(n == "sqlite3" or n.startswith("sqlite3.") for n in names)


def test_header_schema_and_page_roles() -> None:
    insp = inspect(DB)
    h = insp.header
    assert (h.page_size, h.page_count_header, h.page_count_file) == (PS, 8, 8)
    assert h.text_encoding == "utf-8" and h.wal_mode
    assert (h.freelist_trunk, h.freelist_count) == (3, 2)
    tables = {t.name: t for t in insp.tables}
    assert tables["messages"].root_page == 2 and tables["events"].root_page == 5
    assert tables["messages"].n_rows_main == 3
    roles = {p.page: (p.role, p.owner) for p in insp.pages}
    assert roles == {
        1: ("schema", "sqlite_master"),
        2: ("table", "messages"),
        3: ("freelist_trunk", None),
        4: ("freelist_leaf", None),
        5: ("table", "events"),
        6: ("table", "events"),
        7: ("table", "events"),
        8: ("overflow", "events"),
    }
    assert all(p.file_offset == (p.page - 1) * PS for p in insp.pages)


def test_main_rows_have_exact_offsets() -> None:
    insp = inspect(DB)
    rows = _rows(insp, "messages")
    assert sorted(rows) == EXP["rows_main"]["messages"]
    for rid, want in EXP["messages"].items():
        r = rows[int(rid)]
        assert r.state == "allocated"
        assert r.main is not None and r.current == r.main
        assert (r.main.source, r.main.page) == ("db", 2)
        assert r.main.cell_offset == want["cell_offset"]
        assert r.main.file_offset == want["file_offset"]
        # Straight from the bytes: the cell starts with varint payload size then the rowid.
        off = want["file_offset"]
        assert DB[off] == r.payload_bytes and DB[off + 1] == int(rid)
    events = _rows(insp, "events")
    for rid, want in EXP["events"].items():
        r = events[int(rid)]
        assert (r.main.page, r.main.cell_offset, r.main.file_offset) == (
            want["page"],
            want["cell_offset"],
            want["file_offset"],
        )
    big = events[3]
    assert (big.payload_bytes, big.local_bytes, list(big.overflow_pages)) == (
        EXP["events"]["3"]["payload_bytes"],
        EXP["events"]["3"]["local_bytes"],
        EXP["events"]["3"]["overflow_pages"],
    )
    assert rows[1].storage == ("null", "int", "text")


def test_deleted_row_is_unallocated_with_status_unknown() -> None:
    insp = inspect(DB)
    assert 3 not in _rows(insp, "messages")
    got = [(f.page, f.offset, f.size, f.file_offset) for f in insp.free if f.kind == "freeblock"]
    want = [(x["page"], x["offset"], x["size"], x["file_offset"]) for x in EXP["freeblocks"]]
    assert got == want
    fb = next(f for f in insp.free if f.kind == "freeblock")
    assert fb.status == "unallocated_status_unknown"
    # The freed cell's text is still inside the freeblock the parser names.
    marker = DB.find(b"later deleted")
    assert fb.file_offset <= marker < fb.file_offset + fb.size
    assert fb.offset == EXP["deleted_row_3_cell_offset"]


def test_freelist_pages_are_possible_remnants_by_offset() -> None:
    insp = inspect(DB)
    assert [(f.page, f.kind, f.file_offset, f.status) for f in insp.freelist] == [
        (3, "trunk", 2 * PS, "possible_remnants"),
        (4, "leaf", 3 * PS, "possible_remnants"),
    ]
    assert insp.freelist_ok
    assert 3 * PS <= DB.find(b"remnant on a free page") < 4 * PS


def test_wal_frames_states_salts_and_offsets() -> None:
    insp = inspect(DB, WAL)
    assert insp.wal is not None and insp.wal.usable
    hdr = insp.wal.header
    assert hdr is not None and hdr.checksum_valid
    assert (hdr.magic, hdr.salt1, hdr.salt2) == (
        EXP["wal"]["magic"],
        EXP["wal"]["salt1"],
        EXP["wal"]["salt2"],
    )
    by = {f.frame: f for f in insp.frames}
    for want in EXP["wal"]["frames"]:
        f = by[want["frame"]]
        assert (f.page, f.commit_size, f.salt1, f.salt2) == (
            want["page"],
            want["commit_size"],
            want["salt1"],
            want["salt2"],
        )
        assert (f.frame_offset, f.page_offset) == (want["frame_offset"], want["page_offset"])
    assert [n for n, f in by.items() if f.state == "committed"] == EXP["wal"]["committed"]
    assert [n for n, f in by.items() if f.state == "after_last_commit"] == EXP["wal"]["uncommitted"]
    assert [n for n, f in by.items() if f.state == "salt_mismatch"] == EXP["wal"]["invalid"]
    assert [n for n, f in by.items() if f.current] == [2]
    assert all(f.compare == "differs" for f in by.values())


def test_row_states_against_the_committed_wal() -> None:
    insp = inspect(DB, WAL)
    rows = _rows(insp, "messages")
    assert (
        {str(k): v.state for k, v in rows.items()}
        == {
            "1": "allocated",
            "2": "changed_in_wal",
            "4": "absent_after_commit",
            "5": "added_in_wal",
        }
        == EXP["row_states"] | {"1": "allocated"}
    )
    f2 = next(f for f in EXP["wal"]["frames"] if f["frame"] == 2)
    for rid in (1, 2, 5):
        cur = rows[rid].current
        assert cur is not None and (cur.source, cur.frame, cur.page) == ("wal", 2, 2)
        assert cur.cell_offset == f2["cells"][str(rid)]
        assert cur.file_offset == f2["page_offset"] + f2["cells"][str(rid)]
        assert WAL[cur.file_offset + 1] == rid
    gone = rows[4]
    assert gone.current is None and gone.main is not None
    assert gone.main.file_offset == EXP["messages"]["4"]["file_offset"]
    assert gone.proved_by_frame == 2
    # The uncommitted frame (3) changes nothing a reader sees.
    assert all(r.state == "allocated" for r in _rows(insp, "events").values())


def test_page_regions_highlight_cells_and_freeblocks() -> None:
    buf = DB[PS : 2 * PS]
    regions = page_regions(buf, 2, "table", PS)
    cells = {r.rowid: (r.offset, r.length) for r in regions if r.kind == "cell"}
    assert {k: v[0] for k, v in cells.items()} == {
        int(k): v["cell_offset"] for k, v in EXP["messages"].items()
    }
    assert [(r.offset, r.length) for r in regions if r.kind == "freeblock"] == [(402, 48)]
    assert regions[0].kind == "page_header" and regions[0].offset == 0
    p1 = page_regions(DB[:PS], 1, "schema", PS)
    assert (p1[0].kind, p1[0].length) == ("db_header", 100)


def test_not_sqlite_and_damaged_inputs() -> None:
    with pytest.raises(SqliteFormatError) as e:
        inspect(b"PK\x03\x04" + bytes(200))
    assert e.value.code == "not_sqlite"
    # Truncated: pages past the end are unreadable, nothing crashes.
    cut = inspect(DB[: 5 * PS])
    assert set(cut.unreadable) >= {6, 7}
    # A corrupted frame 2: frames from 2 on fail; the committed state is frame 1's.
    bad = bytearray(WAL)
    bad[EXP["wal"]["frames"][1]["page_offset"] + 300] ^= 0xFF
    insp = inspect(DB, bytes(bad))
    states = {f.frame: f.state for f in insp.frames}
    assert states[1] == "committed" and states[2] == "checksum_invalid"
    assert states[3] == "after_invalid" and states[4] == "salt_mismatch"
    rows = _rows(insp, "messages")
    assert {k: v.state for k, v in rows.items()} == {
        1: "allocated",
        2: "allocated",
        4: "allocated",
        5: "added_in_wal",
    }
    # A WAL of another page size is not used.
    other = bytearray(WAL)
    struct.pack_into(">I", other, 8, 1024)
    w = inspect(DB, bytes(other)).wal
    assert w is not None and not w.usable


def test_random_damage_never_crashes() -> None:
    rng = random.Random(7)
    for _ in range(300):
        db = bytearray(DB)
        wal = bytearray(WAL)
        for _ in range(rng.randint(1, 12)):
            db[rng.randrange(16, len(db))] = rng.randrange(256)
            wal[rng.randrange(len(wal))] = rng.randrange(256)
        try:
            insp = inspect(bytes(db), bytes(wal))
        except SqliteFormatError:
            continue
        for p in range(1, insp.header.page_count_file + 1):
            page_regions(bytes(db[(p - 1) * PS : p * PS]), p, "table", PS)


def _library_rows(path: Path) -> set[int]:
    import sqlite3

    c = sqlite3.connect(path)
    out = {int(r) for (r,) in c.execute("SELECT rowid FROM t")}
    c.close()
    return out


def test_agrees_with_the_sqlite_library_on_a_generated_database(tmp_path: Path) -> None:
    """Differential check on a database the real library wrote (synthetic, built here): a
    multi-level table, an index, overflow rows, deletes, then uncheckpointed WAL changes. The
    library reads its own COPIES; the parser reads the bytes."""
    import sqlite3

    src = tmp_path / "gen.db"
    con = sqlite3.connect(src, isolation_level=None)
    con.execute("PRAGMA page_size=1024")
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA wal_autocheckpoint=0")
    con.execute("CREATE TABLE t(a INTEGER, b TEXT)")
    con.execute("CREATE INDEX t_a ON t(a)")
    con.executemany(
        "INSERT INTO t VALUES (?, ?)",
        [(i, f"Synthetic row {i} " * (1 + (i % 7 == 0) * 200)) for i in range(400)],
    )
    con.execute("DELETE FROM t WHERE a % 5 = 0")
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    con.execute("DELETE FROM t WHERE a % 3 = 0")
    con.execute("UPDATE t SET b = 'Synthetic edit' WHERE a = 7")
    con.execute("INSERT INTO t VALUES (1000, 'Synthetic new row')")
    db, wal = src.read_bytes(), (tmp_path / "gen.db-wal").read_bytes()
    con.close()

    main_copy = tmp_path / "copy-main" / "m.db"
    main_copy.parent.mkdir()
    main_copy.write_bytes(db)
    both = tmp_path / "copy-both" / "w.db"
    both.parent.mkdir()
    both.write_bytes(db)
    (both.parent / "w.db-wal").write_bytes(wal)

    insp = inspect(db, wal)
    assert not insp.unreadable
    rows = _rows(insp, "t")
    main_ids = {k for k, v in rows.items() if v.main is not None}
    cur_ids = {k for k, v in rows.items() if v.current is not None}
    assert main_ids == _library_rows(main_copy)
    assert cur_ids == _library_rows(both)
    c = sqlite3.connect(both)
    edited = {int(r) for (r,) in c.execute("SELECT rowid FROM t WHERE a IN (7, 1000)")}
    c.close()
    added = {k for k, v in rows.items() if v.state == "added_in_wal"}
    assert added == cur_ids - main_ids
    changed = {k for k, v in rows.items() if v.state == "changed_in_wal"}
    assert changed | added == edited  # a = 1000 may reuse a rowid the WAL freed
    assert {k for k, v in rows.items() if v.state == "absent_after_commit"} == main_ids - cur_ids
    assert any(v.overflow_pages for v in rows.values())
    assert {"schema", "table", "index", "overflow"} <= {p.role for p in insp.pages}
