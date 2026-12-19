"""SQLite file-format parser for inspection (experimental, versioned).

Reads a database file and, optionally, its write-ahead log as bytes, following the published
SQLite file format (database header, b-tree pages, cells, overflow chains, freelist, WAL header
and frames with their cumulative checksums). It never imports `sqlite3` and never runs SQL from
the evidence. Every loop over a chain is bounded and every offset is bounds-checked: a damaged
page is listed as unreadable, never guessed at.

`inspect(db, wal)` returns the `SqliteInspectPayload` lists; `page_view(...)` returns one page's
bytes with its region map. Nothing read here is logged or put in an error message: codes and
messages are fixed text.
"""

from __future__ import annotations

import contextlib
import hashlib
import struct
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, Literal

from ryuzaki_core.schemas.sqlite_inspect import (
    LIST_MAX,
    CellLocation,
    DbHeader,
    FreelistPage,
    FreeSpace,
    PageEntry,
    PageRegion,
    PageRole,
    RowEntry,
    RowState,
    TableEntry,
    TextEncoding,
    WalFrame,
    WalHeader,
)

SQLITE_PAGES_VERSION = "sqlite-pages-1"
"""Bump when what the parser reports from the same bytes changes."""

MAGIC = b"SQLite format 3\x00"
WAL_MAGICS = {0x377F0682: "little", 0x377F0683: "big"}
_ENCODINGS: dict[int, TextEncoding] = {1: "utf-8", 2: "utf-16le", 3: "utf-16be"}
_PY_CODEC = {"utf-8": "utf-8", "utf-16le": "utf-16-le", "utf-16be": "utf-16-be"}
_MAX_CHAIN = 1_000_000


class SqliteFormatError(Exception):
    """The bytes are not a readable SQLite file (or WAL). `code` is fixed text."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class _PageError(Exception):
    pass


def is_sqlite(data: bytes) -> bool:
    return data.startswith(MAGIC)


# -- primitives -------------------------------------------------------------------------------


def varint(buf: bytes, pos: int) -> tuple[int, int]:
    """(value, length) of the SQLite varint at `pos` (big-endian, 1..9 bytes)."""
    v = 0
    for i in range(8):
        if pos + i >= len(buf):
            raise _PageError
        b = buf[pos + i]
        v = (v << 7) | (b & 0x7F)
        if not b & 0x80:
            return v, i + 1
    if pos + 8 >= len(buf):
        raise _PageError
    v = (v << 8) | buf[pos + 8]
    if v >= 1 << 63:
        v -= 1 << 64
    return v, 9


def _u16(buf: bytes, pos: int) -> int:
    if pos + 2 > len(buf):
        raise _PageError
    return int(struct.unpack_from(">H", buf, pos)[0])


def _u32(buf: bytes, pos: int) -> int:
    if pos + 4 > len(buf):
        raise _PageError
    return int(struct.unpack_from(">I", buf, pos)[0])


def _nonzero(buf: bytes) -> int:
    return len(buf) - buf.count(0)


def _digest(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()[:16]


# -- header -----------------------------------------------------------------------------------


def read_header(db: bytes) -> DbHeader:
    if len(db) < 100 or not db.startswith(MAGIC):
        raise SqliteFormatError("not_sqlite", "The file is not a SQLite database.")
    raw = struct.unpack_from(">H", db, 16)[0]
    page_size = 65536 if raw == 1 else raw
    if page_size < 512 or page_size > 65536 or page_size & (page_size - 1):
        raise SqliteFormatError("unreadable_header", "The database header is not readable.")
    w, r, reserved = db[18], db[19], db[20]
    if reserved >= page_size - 480:
        raise SqliteFormatError("unreadable_header", "The database header is not readable.")

    def u32(o: int) -> int:
        return int(struct.unpack_from(">I", db, o)[0])

    enc = _ENCODINGS.get(u32(56))
    if enc is None:
        enc = "utf-8" if u32(56) == 0 else None
    if enc is None:
        raise SqliteFormatError("unreadable_header", "The database header is not readable.")
    return DbHeader(
        page_size=page_size,
        page_count_header=u32(28),
        page_count_file=len(db) // page_size,
        write_version=w,
        read_version=r,
        reserved_bytes=reserved,
        change_counter=u32(24),
        version_valid_for=u32(92),
        freelist_trunk=u32(32),
        freelist_count=u32(36),
        schema_cookie=u32(40),
        schema_format=u32(44),
        text_encoding=enc,
        user_version=struct.unpack_from(">i", db, 60)[0],
        application_id=struct.unpack_from(">i", db, 68)[0],
        sqlite_version_number=u32(96),
        wal_mode=w == 2 and r == 2,
    )


def page_count(h: DbHeader) -> int:
    """The header's size when it is valid (version-valid-for = change counter), else the file's."""
    if h.page_count_header and h.version_valid_for == h.change_counter:
        return min(h.page_count_header, h.page_count_file)
    return h.page_count_file


# -- WAL --------------------------------------------------------------------------------------


def _wal_checksum(data: bytes, order: str, s0: int, s1: int) -> tuple[int, int]:
    fmt = ("<" if order == "little" else ">") + f"{len(data) // 4}I"
    words = struct.unpack(fmt, data)
    for i in range(0, len(words), 2):
        s0 = (s0 + words[i] + s1) & 0xFFFFFFFF
        s1 = (s1 + words[i + 1] + s0) & 0xFFFFFFFF
    return s0, s1


@dataclass(frozen=True)
class _Frame:
    n: int
    page: int
    commit_size: int
    salt1: int
    salt2: int
    frame_offset: int
    state: str

    @property
    def page_offset(self) -> int:
        return self.frame_offset + 24


@dataclass
class Wal:
    header: WalHeader | None
    frames: list[_Frame]
    usable: bool
    reason: str | None
    data: bytes
    page_size: int
    current: dict[int, _Frame] = field(default_factory=dict)
    """page -> latest committed frame (what a reader sees)."""

    def page(self, f: _Frame) -> bytes:
        return self.data[f.page_offset : f.page_offset + self.page_size]


def _frames(
    data: bytes, psize: int, order: str, salts: tuple[int, int], seed: tuple[int, int]
) -> list[_Frame]:
    size = 24 + psize
    s0, s1 = seed
    broken = False
    raw: list[tuple[int, int, int, int, int, str]] = []
    for n, off in enumerate(range(32, len(data) - size + 1, size), start=1):
        pgno, commit, a, b, f0, f1 = struct.unpack_from(">6I", data, off)
        if (a, b) != salts:
            state = "salt_mismatch"
        elif broken:
            state = "after_invalid"
        else:
            t0, t1 = _wal_checksum(data[off : off + 8] + data[off + 24 : off + size], order, s0, s1)
            state = "valid" if (t0, t1) == (f0, f1) and pgno >= 1 else "checksum_invalid"
            if state == "valid":
                s0, s1 = t0, t1
        broken = broken or state != "valid"
        raw.append((n, pgno, commit, a, b, state))
    last_commit = max((n for n, _, c, _, _, st in raw if st == "valid" and c), default=0)
    return [
        _Frame(
            n,
            pgno,
            commit,
            a,
            b,
            32 + (n - 1) * size,
            st if st != "valid" else ("committed" if n <= last_commit else "after_last_commit"),
        )
        for n, pgno, commit, a, b, st in raw
    ]


def read_wal(data: bytes, db_page_size: int) -> Wal:
    """Header and every whole frame, each with its state. A frame is valid when its salts match
    the header and the cumulative checksum holds; once one fails, SQLite stops reading, so every
    later frame with the header's salts is `after_invalid`. Valid frames after the last commit frame
    are `after_last_commit`. Unusable (header unreadable, other page size) keeps the reason."""
    if len(data) < 32:
        return Wal(None, [], False, "wal_header_unreadable", data, db_page_size)
    magic, fmt, psize, ckpt, salt1, salt2, c0, c1 = struct.unpack_from(">8I", data, 0)
    order = WAL_MAGICS.get(magic)
    if order is None:
        return Wal(None, [], False, "not_a_wal", data, db_page_size)
    s0, s1 = _wal_checksum(data[:24], order, 0, 0)
    header = WalHeader(
        magic=f"0x{magic:08x}",
        checksum_byte_order="little" if order == "little" else "big",
        format_version=fmt,
        page_size=psize,
        checkpoint_seq=ckpt,
        salt1=salt1,
        salt2=salt2,
        checksum_valid=(s0, s1) == (c0, c1),
    )
    if not header.checksum_valid:
        return Wal(header, [], False, "wal_header_checksum_invalid", data, db_page_size)
    if psize != db_page_size:
        return Wal(header, [], False, "wal_page_size_mismatch", data, db_page_size)
    frames = _frames(data, psize, order, (salt1, salt2), (s0, s1))
    wal = Wal(header, frames, True, None, data, psize)
    for f in frames:
        if f.state == "committed":
            wal.current[f.page] = f
    return wal


# -- pages ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class PageRef:
    source: Literal["db", "wal"]
    page: int
    frame: int | None
    file_offset: int


class Pager:
    """Page bytes for the main file, or the main file overlaid with the committed WAL frames."""

    def __init__(self, db: bytes, header: DbHeader, wal: Wal | None, n_pages: int) -> None:
        self.db = db
        self.ps = header.page_size
        self.usable = header.page_size - header.reserved_bytes
        self.wal = wal
        self.n_pages = n_pages

    def get(self, pgno: int) -> tuple[bytes, PageRef]:
        if self.wal is not None and pgno in self.wal.current:
            f = self.wal.current[pgno]
            return self.wal.page(f), PageRef("wal", pgno, f.n, f.page_offset)
        if pgno < 1 or pgno > self.n_pages:
            raise _PageError
        off = (pgno - 1) * self.ps
        return self.db[off : off + self.ps], PageRef("db", pgno, None, off)


@dataclass(frozen=True)
class BtreePage:
    hdr: int
    type: int
    first_freeblock: int
    n_cells: int
    content_start: int
    frag: int
    right: int | None
    pointers: tuple[int, ...]

    @property
    def header_len(self) -> int:
        return 12 if self.type in (2, 5) else 8

    @property
    def ptr_end(self) -> int:
        return self.hdr + self.header_len + 2 * self.n_cells


def btree_header(buf: bytes, pgno: int) -> BtreePage:
    hdr = 100 if pgno == 1 else 0
    if hdr + 8 > len(buf):
        raise _PageError
    t = buf[hdr]
    if t not in (2, 5, 10, 13):
        raise _PageError
    first, n, start, frag = struct.unpack_from(">HHHB", buf, hdr + 1)
    right = _u32(buf, hdr + 8) if t in (2, 5) else None
    hl = 12 if t in (2, 5) else 8
    if hdr + hl + 2 * n > len(buf):
        raise _PageError
    ptrs = tuple(_u16(buf, hdr + hl + 2 * i) for i in range(n))
    return BtreePage(hdr, t, first, n, 65536 if start == 0 else start, frag, right, ptrs)


def _local(p: int, usable: int, table: bool) -> int:
    x = usable - 35 if table else ((usable - 12) * 64 // 255) - 23
    if p <= x:
        return p
    m = ((usable - 12) * 32 // 255) - 23
    k = m + ((p - m) % (usable - 4))
    return k if k <= x else m


@dataclass(frozen=True)
class Cell:
    offset: int
    size: int
    """Bytes of the cell inside the page (overflow pointer included)."""
    rowid: int | None
    child: int | None
    payload_len: int
    local: int
    overflow_first: int


def parse_cell(buf: bytes, off: int, ptype: int, usable: int) -> Cell:
    if off >= len(buf):
        raise _PageError
    pos = off
    child = None
    if ptype in (2, 5):
        child = _u32(buf, pos)
        pos += 4
    if ptype == 5:
        key, n = varint(buf, pos)
        return Cell(off, 4 + n, key, child, 0, 0, 0)
    plen, n = varint(buf, pos)
    pos += n
    rowid = None
    if ptype == 13:
        rowid, n = varint(buf, pos)
        pos += n
    if plen < 0:
        raise _PageError
    local = _local(plen, usable, ptype == 13)
    end = pos + local
    ovf = 0
    if local < plen:
        ovf = _u32(buf, end)
        end += 4
    if end > usable:
        raise _PageError
    return Cell(off, end - off, rowid, child, plen, local, ovf)


def payload_of(pager: Pager, buf: bytes, cell: Cell) -> tuple[bytes, tuple[int, ...]]:
    """The full payload (local part plus overflow chain) and the overflow pages."""
    head = cell.size - cell.local - (4 if cell.overflow_first else 0)
    out = bytearray(buf[cell.offset + head : cell.offset + head + cell.local])
    pages: list[int] = []
    nxt = cell.overflow_first
    remaining = cell.payload_len - cell.local
    while remaining > 0:
        if nxt == 0 or nxt in pages or len(pages) > _MAX_CHAIN:
            raise _PageError
        ob, _ = pager.get(nxt)
        pages.append(nxt)
        take = min(remaining, pager.usable - 4)
        out += ob[4 : 4 + take]
        remaining -= take
        nxt = _u32(ob, 0)
    return bytes(out), tuple(pages)


_Storage = Literal["null", "int", "real", "text", "blob", "invalid"]


def _serial_len(t: int) -> int:
    if t in (0, 8, 9, 10, 11):
        return 0
    if t <= 6:
        return (1, 2, 3, 4, 6, 8)[t - 1]
    if t == 7:
        return 8
    return (t - 12) // 2 if t % 2 == 0 else (t - 13) // 2


def _storage(t: int) -> _Storage:
    if t == 0:
        return "null"
    if t in (1, 2, 3, 4, 5, 6, 8, 9):
        return "int"
    if t == 7:
        return "real"
    if t >= 12:
        return "blob" if t % 2 == 0 else "text"
    return "invalid"


def record_types(payload: bytes) -> tuple[int, ...]:
    size, n = varint(payload, 0)
    if size < n or size > len(payload):
        raise _PageError
    pos, types = n, []
    while pos < size:
        t, k = varint(payload, pos)
        types.append(t)
        pos += k
    return tuple(types)


def decode_record(payload: bytes, encoding: TextEncoding) -> list[Any]:
    """Values of a record (used for `sqlite_master` only: structure, not row content)."""
    types = record_types(payload)
    pos, _ = varint(payload, 0)
    out: list[Any] = []
    for t in types:
        n = _serial_len(t)
        b = payload[pos : pos + n]
        if len(b) != n:
            raise _PageError
        pos += n
        if t == 0:
            out.append(None)
        elif t in (8, 9):
            out.append(t - 8)
        elif 1 <= t <= 6:
            out.append(int.from_bytes(b, "big", signed=True))
        elif t == 7:
            out.append(struct.unpack(">d", b)[0])
        elif t >= 12 and t % 2 == 0:
            out.append(b)
        elif t >= 13:
            out.append(b.decode(_PY_CODEC[encoding], errors="replace"))
        else:
            raise _PageError
    return out


# -- b-tree walk ------------------------------------------------------------------------------


@dataclass(frozen=True)
class RowCell:
    rowid: int
    loc: CellLocation
    payload: bytes
    local: int
    overflow: tuple[int, ...]


@dataclass
class Walk:
    rows: dict[int, RowCell] = field(default_factory=dict)
    pages: list[tuple[int, int]] = field(default_factory=list)
    """(page, btree type) of every b-tree page reached."""
    overflow: list[int] = field(default_factory=list)
    unreadable: list[int] = field(default_factory=list)


def walk(pager: Pager, root: int, limit_pages: int = 1_000_000) -> Walk:
    """Every page and (for a table b-tree) every row reachable from `root`."""
    w = Walk()
    seen: set[int] = set()
    stack = [root]
    while stack:
        pgno = stack.pop()
        if pgno in seen or len(seen) >= limit_pages:
            if pgno in seen:
                w.unreadable.append(pgno)
            continue
        seen.add(pgno)
        try:
            buf, ref = pager.get(pgno)
            bp = btree_header(buf, pgno)
        except _PageError:
            w.unreadable.append(pgno)
            continue
        w.pages.append((pgno, bp.type))
        children: list[int] = []
        for p in bp.pointers:
            try:
                cell = parse_cell(buf, p, bp.type, pager.usable)
                if cell.child is not None:
                    children.append(cell.child)
                if bp.type == 5:
                    continue
                payload, ovf = payload_of(pager, buf, cell)
            except _PageError:
                if pgno not in w.unreadable:
                    w.unreadable.append(pgno)
                continue
            w.overflow.extend(ovf)
            if bp.type == 13 and cell.rowid is not None:
                loc = CellLocation(
                    source=ref.source,
                    page=pgno,
                    frame=ref.frame,
                    cell_offset=p,
                    file_offset=ref.file_offset + p,
                )
                w.rows[cell.rowid] = RowCell(cell.rowid, loc, payload, cell.local, ovf)
        if bp.right is not None:
            children.append(bp.right)
        stack.extend(reversed(children))
    return w


@dataclass(frozen=True)
class SchemaRow:
    type: str
    name: str
    tbl_name: str
    root: int | None
    sql: str | None


def read_schema(pager: Pager, encoding: TextEncoding) -> tuple[list[SchemaRow], Walk]:
    w = walk(pager, 1)
    out: list[SchemaRow] = []
    for rowid in sorted(w.rows):
        try:
            vals = decode_record(w.rows[rowid].payload, encoding)
        except _PageError:
            continue
        if len(vals) < 5 or vals[0] not in ("table", "index", "view", "trigger"):
            continue
        root = vals[3] if isinstance(vals[3], int) and vals[3] > 0 else None
        out.append(
            SchemaRow(
                str(vals[0]),
                str(vals[1])[:300],
                str(vals[2])[:300],
                root,
                vals[4] if isinstance(vals[4], str) else None,
            )
        )
    return out, w


@dataclass
class State:
    schema: list[SchemaRow]
    tables: dict[str, Walk]
    """name -> walk, for every entry with a root page (tables and indexes)."""
    owner: dict[int, tuple[str, PageRole]]
    unreadable: list[int]


def read_state(pager: Pager, encoding: TextEncoding) -> State:
    schema, sw = read_schema(pager, encoding)
    owner: dict[int, tuple[str, PageRole]] = {}
    for p, _ in sw.pages:
        owner[p] = ("sqlite_master", "schema")
    for p in sw.overflow:
        owner[p] = ("sqlite_master", "overflow")
    tables: dict[str, Walk] = {}
    unreadable = list(sw.unreadable)
    for e in schema:
        if e.root is None:
            continue
        w = walk(pager, e.root)
        tables[e.name] = w
        role: PageRole = "table" if e.type == "table" else "index"
        for p, _ in w.pages:
            owner.setdefault(p, (e.name, role))
        for p in w.overflow:
            owner.setdefault(p, (e.name, "overflow"))
        unreadable.extend(w.unreadable)
    return State(schema, tables, owner, sorted(set(unreadable)))


def read_freelist(pager: Pager, header: DbHeader) -> tuple[list[tuple[int, str]], bool]:
    """(page, trunk|leaf) of the main file's freelist; False when the chain is damaged."""
    out: list[tuple[int, str]] = []
    seen: set[int] = set()
    nxt = header.freelist_trunk
    ok = True
    while nxt:
        if nxt in seen or nxt > pager.n_pages or len(seen) > _MAX_CHAIN:
            return out, False
        seen.add(nxt)
        off = (nxt - 1) * pager.ps
        buf = pager.db[off : off + pager.ps]
        try:
            following, n = _u32(buf, 0), _u32(buf, 4)
            if n > (pager.usable // 4) - 2:
                return [*out, (nxt, "trunk")], False
            out.append((nxt, "trunk"))
            for i in range(n):
                leaf = _u32(buf, 8 + 4 * i)
                if 1 <= leaf <= pager.n_pages:
                    out.append((leaf, "leaf"))
                else:
                    ok = False
        except _PageError:
            return out, False
        nxt = following
    return out, ok


def _trunk_len(buf: bytes, usable: int) -> int:
    try:
        return 8 + 4 * min(_u32(buf, 4), (usable // 4) - 2)
    except _PageError:
        return len(buf)


def free_space(buf: bytes, pgno: int, usable: int) -> Iterator[tuple[str, int, int, int]]:
    """(kind, offset, size, non-zero bytes) of the freeblocks and a non-zero unallocated gap."""
    bp = btree_header(buf, pgno)
    gap = buf[bp.ptr_end : min(bp.content_start, usable)]
    if gap and _nonzero(gap):
        yield "gap", bp.ptr_end, len(gap), _nonzero(gap)
    off, n = bp.first_freeblock, 0
    while off:
        if off < bp.ptr_end or off + 4 > usable or n > usable // 4:
            raise _PageError
        nxt, size = _u16(buf, off), _u16(buf, off + 2)
        if size < 4 or off + size > usable or (nxt and nxt <= off + size - 1):
            raise _PageError
        yield "freeblock", off, size, _nonzero(buf[off + 4 : off + size])
        off, n = nxt, n + 1


# -- inspection -------------------------------------------------------------------------------


@dataclass
class Inspection:
    header: DbHeader
    wal: Wal | None
    tables: list[TableEntry]
    pages: list[PageEntry]
    rows: list[RowEntry]
    free: list[FreeSpace]
    freelist: list[FreelistPage]
    unreadable: list[int]
    freelist_ok: bool
    frames: list[WalFrame]
    current_roles: dict[int, PageRole]
    """page -> role in the latest committed state (for a WAL frame's page view)."""


def _storage_of(payload: bytes) -> tuple[int, tuple[_Storage, ...]]:
    try:
        types = record_types(payload)
    except _PageError:
        return 0, ("invalid",)
    return len(types), tuple(_storage(t) for t in types)


def _row(table: str, state: RowState, cur: RowCell | None, main: RowCell | None) -> RowEntry:
    src = cur or main
    assert src is not None
    n, storage = _storage_of(src.payload)
    frame = cur.loc.frame if cur is not None and state != "allocated" else None
    return RowEntry(
        table=table,
        rowid=src.rowid,
        state=state,
        current=cur.loc if cur else None,
        main=main.loc if main else None,
        payload_bytes=len(src.payload),
        local_bytes=src.local,
        overflow_pages=src.overflow,
        n_columns=n,
        storage=storage[:2000],
        payload_digest=_digest(src.payload),
        proved_by_frame=frame,
    )


def _rows(main: State, cur: State | None, wal: Wal | None) -> list[RowEntry]:
    out: list[RowEntry] = []
    tables = [e.name for e in main.schema if e.type == "table" and e.name in main.tables]
    if cur is not None:
        tables += [
            e.name
            for e in cur.schema
            if e.type == "table" and e.name in cur.tables and e.name not in tables
        ]
    for t in tables:
        m = main.tables.get(t, Walk())
        if cur is None:
            out += [_row(t, "allocated", m.rows[r], m.rows[r]) for r in sorted(m.rows)]
            continue
        c = cur.tables.get(t, Walk())
        for r in sorted(set(m.rows) | set(c.rows)):
            mr, cr = m.rows.get(r), c.rows.get(r)
            if mr and cr:
                state: RowState = "allocated" if mr.payload == cr.payload else "changed_in_wal"
                out.append(_row(t, state, cr, mr))
            elif cr:
                out.append(_row(t, "added_in_wal", cr, None))
            elif mr:
                entry = _row(t, "absent_after_commit", None, mr)
                f = wal.current.get(mr.loc.page) if wal else None
                out.append(entry.model_copy(update={"proved_by_frame": f.n if f else None}))
    return out


def _table_entries(main: State, cur: State | None) -> list[TableEntry]:
    by: dict[str, dict[str, Any]] = {}
    for label, st in (("main", main), ("current", cur)):
        if st is None:
            continue
        for e in st.schema:
            d = by.setdefault(
                e.name, {"e": e, "in_main": False, "in_current": False, "main": None, "cur": None}
            )
            d["in_" + label] = True
            if label == "current":
                d["e"] = e
            w = st.tables.get(e.name)
            wr = e.type == "table" and w is not None and bool(w.pages) and w.pages[0][1] in (2, 10)
            d["without_rowid"] = wr
            if e.type == "table" and w is not None and not wr:
                d["main" if label == "main" else "cur"] = len(w.rows)
    out = []
    for name, d in by.items():
        e = d["e"]
        sql = e.sql
        out.append(
            TableEntry(
                name=name,
                type=e.type,
                tbl_name=e.tbl_name,
                root_page=e.root,
                sql=sql[:4000] if sql is not None else None,
                sql_truncated=sql is not None and len(sql) > 4000,
                without_rowid=d.get("without_rowid", False),
                in_main=d["in_main"],
                in_current=d["in_current"] if cur is not None else d["in_main"],
                n_rows_main=d["main"],
                n_rows_current=d["cur"] if cur is not None else d["main"],
            )
        )
    return out


def _free_entries(
    buf: bytes, pgno: int, usable: int, source: Literal["db", "wal"], base: int, frame: int | None
) -> list[FreeSpace]:
    return [
        FreeSpace(
            source=source,
            page=pgno,
            frame=frame,
            kind="gap" if kind == "gap" else "freeblock",
            offset=off,
            size=size,
            file_offset=base + off,
            nonzero_bytes=nz,
        )
        for kind, off, size, nz in free_space(buf, pgno, usable)
    ]


def _page_list(
    db: bytes,
    header: DbHeader,
    main: State,
    freelist: list[tuple[int, str]],
    frames_by_page: dict[int, list[int]],
) -> tuple[list[PageEntry], list[FreeSpace], set[int]]:
    usable = header.page_size - header.reserved_bytes
    free_kind = dict(freelist)
    pages: list[PageEntry] = []
    free: list[FreeSpace] = []
    unreadable: set[int] = set()
    for p in range(1, page_count(header) + 1):
        off = (p - 1) * header.page_size
        buf = db[off : off + header.page_size]
        owner, role = main.owner.get(p, (None, None))
        btype = ncells = None
        if p in free_kind:
            role = "freelist_trunk" if free_kind[p] == "trunk" else "freelist_leaf"
        elif role in ("schema", "table", "index"):
            try:
                bp = btree_header(buf, p)
                btype, ncells = bp.type, bp.n_cells
                free += _free_entries(buf, p, usable, "db", off, None)
            except _PageError:
                role = "unreadable"
                unreadable.add(p)
        pages.append(
            PageEntry(
                page=p,
                file_offset=off,
                role=role or "unaccounted",
                owner=owner,
                btree_type=btype,
                n_cells=ncells,
                wal_frames=tuple(frames_by_page.get(p, ())),
            )
        )
    return pages, free, unreadable


def _frame_list(
    db: bytes, header: DbHeader, wal: Wal, main: State, cur: State | None
) -> tuple[list[WalFrame], list[FreeSpace]]:
    usable = header.page_size - header.reserved_bytes
    n_pages = page_count(header)
    frames: list[WalFrame] = []
    free: list[FreeSpace] = []
    cur_owner = cur.owner if cur else {}
    for f in wal.frames:
        img = wal.page(f)
        compare: Literal["differs", "same", "beyond_db"] = "beyond_db"
        if 1 <= f.page <= n_pages:
            o = (f.page - 1) * header.page_size
            compare = "same" if db[o : o + header.page_size] == img else "differs"
        own = cur_owner.get(f.page) or main.owner.get(f.page)
        frames.append(
            WalFrame(
                frame=f.n,
                page=f.page,
                commit_size=f.commit_size,
                salt1=f.salt1,
                salt2=f.salt2,
                frame_offset=f.frame_offset,
                page_offset=f.page_offset,
                state=f.state,
                current=wal.current.get(f.page) is f,
                compare=compare,
                owner=own[0] if own else None,
            )
        )
        if f.state in ("committed", "after_last_commit") and f.page >= 1:
            with contextlib.suppress(_PageError):
                free += _free_entries(img, f.page, usable, "wal", f.page_offset, f.n)
    return frames, free


def _freelist_list(
    db: bytes, header: DbHeader, freelist: list[tuple[int, str]]
) -> list[FreelistPage]:
    usable = header.page_size - header.reserved_bytes
    out = []
    for p, kind in freelist:
        off = (p - 1) * header.page_size
        buf = db[off : off + header.page_size]
        out.append(
            FreelistPage(
                page=p,
                file_offset=off,
                kind="trunk" if kind == "trunk" else "leaf",
                nonzero_bytes=_nonzero(buf[_trunk_len(buf, usable) :] if kind == "trunk" else buf),
            )
        )
    return out


def inspect(db: bytes, wal_bytes: bytes | None = None) -> Inspection:
    header = read_header(db)
    n_pages = page_count(header)
    main_pager = Pager(db, header, None, n_pages)
    enc = header.text_encoding
    main = read_state(main_pager, enc)
    wal = read_wal(wal_bytes, header.page_size) if wal_bytes is not None else None
    cur: State | None = None
    if wal is not None and wal.usable:
        cur = read_state(Pager(db, header, wal, max(n_pages, *wal.current, 0)), enc)
    freelist, freelist_ok = read_freelist(main_pager, header)
    frames_by_page: dict[int, list[int]] = {}
    for f in wal.frames if wal else []:
        frames_by_page.setdefault(f.page, []).append(f.n)
    pages, free, unreadable = _page_list(db, header, main, freelist, frames_by_page)
    frames: list[WalFrame] = []
    if wal is not None:
        frames, wal_free = _frame_list(db, header, wal, main, cur)
        free += wal_free
    unreadable |= set(main.unreadable) | set(cur.unreadable if cur else ())
    return Inspection(
        header=header,
        wal=wal,
        tables=_table_entries(main, cur),
        pages=pages,
        rows=_rows(main, cur, wal),
        free=free,
        freelist=_freelist_list(db, header, freelist),
        unreadable=sorted(unreadable),
        freelist_ok=freelist_ok,
        frames=frames,
        current_roles={p: r for p, (_, r) in (cur or main).owner.items()},
    )


def capped(items: list[Any]) -> tuple[tuple[Any, ...], bool]:
    return tuple(items[:LIST_MAX]), len(items) > LIST_MAX


# -- page view --------------------------------------------------------------------------------


def _btree_regions(buf: bytes, pgno: int, usable: int) -> list[PageRegion]:
    bp = btree_header(buf, pgno)
    out: list[PageRegion] = []
    if pgno == 1:
        out.append(PageRegion(kind="db_header", offset=0, length=100))
    out.append(PageRegion(kind="page_header", offset=bp.hdr, length=bp.header_len))
    if bp.n_cells:
        out.append(
            PageRegion(kind="cell_pointers", offset=bp.hdr + bp.header_len, length=2 * bp.n_cells)
        )
    for p in bp.pointers:
        try:
            c = parse_cell(buf, p, bp.type, usable)
        except _PageError:
            continue
        out.append(PageRegion(kind="cell", offset=p, length=c.size, rowid=c.rowid))
    try:
        for kind, off, size, _ in free_space(buf, pgno, usable):
            out.append(
                PageRegion(kind="gap" if kind == "gap" else "freeblock", offset=off, length=size)
            )
    except _PageError:
        pass
    return sorted(out, key=lambda r: r.offset)


def page_regions(buf: bytes, pgno: int, role: PageRole, usable: int) -> list[PageRegion]:
    if role in ("schema", "table", "index") or role == "unaccounted":
        try:
            return _btree_regions(buf, pgno, usable)
        except _PageError:
            return []
    if role == "freelist_trunk":
        return [
            PageRegion(kind="trunk_header", offset=0, length=min(_trunk_len(buf, usable), len(buf)))
        ]
    if role == "overflow":
        return [PageRegion(kind="overflow_pointer", offset=0, length=4)]
    return []


def page_role(insp: Inspection, source: Literal["db", "wal"], pgno: int) -> PageRole:
    if source == "db":
        entry = next((p for p in insp.pages if p.page == pgno), None)
        return entry.role if entry else "unreadable"
    return insp.current_roles.get(pgno, "unaccounted")
