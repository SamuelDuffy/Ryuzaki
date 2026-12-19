"""Read-only inspection of a SQLite database exhibit and its write-ahead log (experimental).

The inspector (`ryuzaki_core.ingest.sqlite_pages`) parses the file bytes directly: no SQL from
the evidence is ever executed and the SQLite library never opens the exhibit. It reports:

- the database header, the schema (`sqlite_master`) and every page's role;
- every row of every rowid table with its exact location: source file, page number, cell offset
  inside the page and absolute byte offset inside the file (and, for a row read from the WAL,
  the frame number);
- the WAL header and every frame (number, page, commit size, salts, offset), whether it is
  committed, after the last commit, or invalid (other salts, bad checksum), and whether its page
  image differs from the main database's page;
- unallocated space inside b-tree pages (freeblocks, non-zero gaps) and freelist pages, by
  offset only.

Status words are only what the format proves. Unallocated space is "unallocated, status
unknown": the format does not say whether it held a deleted record. A row is
`absent_after_commit` only when the main database holds its rowid and the table's b-tree in the
latest committed WAL state does not; `added_in_wal` and `changed_in_wal` are the same comparison
the other way. Values are never carried here: text and blobs appear as storage classes, a length
and a short digest. Bytes are shown only by the audited page view.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .evidence import AnalysisResult, CaseSnapshot, _Frozen

SQLITE_INSPECT_FEATURE = "sqlite_inspection"
SQLITE_INSPECT_PAYLOAD_VERSION: Literal["sqlite-inspect-v1"] = "sqlite-inspect-v1"
LIST_MAX = 2000
"""Each list (pages, rows, frames, free space, freelist) carries at most this many entries; the
full count and a truncation flag travel with it."""

SQLITE_INSPECT_NOTICE = (
    "Experimental. Read from the file's bytes by a versioned parser; no SQL from the evidence is "
    "run. Unallocated space and freelist pages are listed by offset only: the file format does "
    "not show whether they held a deleted record, so their status is unknown. A row is called "
    "absent after a commit only when the committed WAL state no longer has its rowid."
)

TextEncoding = Literal["utf-8", "utf-16le", "utf-16be"]
Source = Literal["db", "wal"]
PageRole = Literal[
    "schema",
    "table",
    "index",
    "overflow",
    "freelist_trunk",
    "freelist_leaf",
    "unaccounted",
    "unreadable",
]
RowState = Literal["allocated", "changed_in_wal", "added_in_wal", "absent_after_commit"]
FrameState = Literal[
    "committed", "after_last_commit", "salt_mismatch", "checksum_invalid", "after_invalid"
]
"""`after_invalid`: the frame has the header's salts but follows an invalid frame, where
SQLite stops reading the log (its own checksum is not evaluated)."""
FrameCompare = Literal["differs", "same", "beyond_db"]
RegionKind = Literal[
    "db_header",
    "page_header",
    "cell_pointers",
    "cell",
    "freeblock",
    "gap",
    "trunk_header",
    "overflow_pointer",
]


class DbHeader(_Frozen):
    page_size: int = Field(ge=512, le=65536)
    page_count_header: int = Field(ge=0)
    page_count_file: int = Field(ge=0)
    write_version: int
    read_version: int
    reserved_bytes: int = Field(ge=0)
    change_counter: int = Field(ge=0)
    version_valid_for: int = Field(ge=0)
    freelist_trunk: int = Field(ge=0)
    freelist_count: int = Field(ge=0)
    schema_cookie: int = Field(ge=0)
    schema_format: int = Field(ge=0)
    text_encoding: TextEncoding
    user_version: int
    application_id: int
    sqlite_version_number: int = Field(ge=0)
    wal_mode: bool


class TableEntry(_Frozen):
    """One `sqlite_master` entry. `sql` is the schema statement as stored (structure, not row
    content), cut at 4000 characters."""

    name: str = Field(max_length=300)
    type: Literal["table", "index", "view", "trigger"]
    tbl_name: str = Field(max_length=300)
    root_page: int | None = None
    sql: str | None = Field(default=None, max_length=4000)
    sql_truncated: bool = False
    without_rowid: bool = False
    in_main: bool
    in_current: bool
    n_rows_main: int | None = None
    n_rows_current: int | None = None


class PageEntry(_Frozen):
    page: int = Field(ge=1)
    file_offset: int = Field(ge=0)
    role: PageRole
    owner: str | None = Field(default=None, max_length=300)
    btree_type: int | None = None
    n_cells: int | None = None
    wal_frames: tuple[int, ...] = ()
    """Every WAL frame that carries this page (any state)."""


class CellLocation(_Frozen):
    source: Source
    page: int = Field(ge=1)
    frame: int | None = Field(default=None, ge=1)
    cell_offset: int = Field(ge=0)
    """Offset of the cell inside its page."""
    file_offset: int = Field(ge=0)
    """Absolute offset of the cell inside the database file (source db) or the WAL file."""


class RowEntry(_Frozen):
    table: str = Field(max_length=300)
    rowid: int
    state: RowState
    current: CellLocation | None
    """Where the row is in the latest committed state (None when absent)."""
    main: CellLocation | None
    """Where the row is in the main database file (None when only in the WAL)."""
    payload_bytes: int = Field(ge=0)
    local_bytes: int = Field(ge=0)
    overflow_pages: tuple[int, ...] = ()
    n_columns: int = Field(ge=0)
    storage: tuple[Literal["null", "int", "real", "text", "blob", "invalid"], ...]
    payload_digest: str = Field(pattern=r"^[0-9a-f]{16}$")
    proved_by_frame: int | None = None
    """absent/changed/added: the committed frame that carries the row's page now, when known."""


class FreeSpace(_Frozen):
    """Unallocated bytes inside a b-tree page. Status is always unknown."""

    source: Source
    page: int = Field(ge=1)
    frame: int | None = None
    kind: Literal["freeblock", "gap"]
    offset: int = Field(ge=0)
    size: int = Field(ge=0)
    file_offset: int = Field(ge=0)
    nonzero_bytes: int = Field(ge=0)
    status: Literal["unallocated_status_unknown"] = "unallocated_status_unknown"


class FreelistPage(_Frozen):
    page: int = Field(ge=1)
    file_offset: int = Field(ge=0)
    kind: Literal["trunk", "leaf"]
    nonzero_bytes: int = Field(ge=0)
    status: Literal["possible_remnants"] = "possible_remnants"


class WalHeader(_Frozen):
    magic: str = Field(pattern=r"^0x[0-9a-f]{8}$")
    checksum_byte_order: Literal["big", "little"]
    format_version: int
    page_size: int
    checkpoint_seq: int
    salt1: int
    salt2: int
    checksum_valid: bool


class WalFrame(_Frozen):
    frame: int = Field(ge=1)
    page: int = Field(ge=0)
    commit_size: int = Field(ge=0)
    """Database size in pages after this commit; 0 for a frame that is not a commit."""
    salt1: int
    salt2: int
    frame_offset: int = Field(ge=0)
    page_offset: int = Field(ge=0)
    state: FrameState
    current: bool
    """The latest committed frame for its page: what a reader of the database sees."""
    compare: FrameCompare
    owner: str | None = Field(default=None, max_length=300)


class WalInfo(_Frozen):
    file_id: str
    file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    n_bytes: int = Field(ge=0)
    usable: bool
    unusable_reason: str | None = None
    header: WalHeader | None
    n_frames: int = Field(ge=0)
    frames_truncated: bool
    frames: tuple[WalFrame, ...] = Field(max_length=LIST_MAX)


class SqliteInspectPayload(_Frozen):
    version: Literal["sqlite-inspect-v1"] = SQLITE_INSPECT_PAYLOAD_VERSION
    status: Literal["experimental"] = "experimental"
    notice: str = SQLITE_INSPECT_NOTICE
    parser: Literal["sqlite_pages"] = "sqlite_pages"
    parser_version: str
    sql_executed: Literal[False] = False
    file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    n_bytes: int = Field(ge=0)
    header: DbHeader
    wal: WalInfo | None
    tables: tuple[TableEntry, ...] = Field(max_length=LIST_MAX)
    n_pages: int = Field(ge=0)
    pages_truncated: bool
    pages: tuple[PageEntry, ...] = Field(max_length=LIST_MAX)
    n_rows: int = Field(ge=0)
    rows_truncated: bool
    rows: tuple[RowEntry, ...] = Field(max_length=LIST_MAX)
    n_free_space: int = Field(ge=0)
    free_space_truncated: bool
    free_space: tuple[FreeSpace, ...] = Field(max_length=LIST_MAX)
    n_freelist: int = Field(ge=0)
    freelist_truncated: bool
    freelist: tuple[FreelistPage, ...] = Field(max_length=LIST_MAX)
    unreadable_pages: tuple[int, ...] = Field(default=(), max_length=LIST_MAX)


class SqliteInspectResult(AnalysisResult):
    """`AnalysisResult` with the SQLite inspection payload typed (same JSON and `result_id`)."""

    payload: SqliteInspectPayload  # type: ignore[assignment]


class CaseSqliteInspectResponse(_Frozen):
    snapshot: CaseSnapshot
    result: SqliteInspectResult


class PageRegion(_Frozen):
    kind: RegionKind
    offset: int = Field(ge=0)
    length: int = Field(ge=0)
    rowid: int | None = None


class SqlitePageView(_Frozen):
    """One page's bytes (audited as viewed before they are returned) with its region map."""

    file_id: str
    file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source: Source
    page: int = Field(ge=1)
    frame: int | None = None
    file_offset: int = Field(ge=0)
    page_size: int
    role: PageRole
    bytes_hex: str
    regions: tuple[PageRegion, ...]
    parser_version: str
