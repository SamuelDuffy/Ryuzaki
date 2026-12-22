"""Read-only Windows registry hive parser with byte offsets (version `regf-parse-1`).

Reads one exported primary hive file (the `regf` format of NTUSER.DAT, SYSTEM, SOFTWARE,
UsrClass.dat and similar), following the published format description (Maxim Suhanov,
"Windows registry file format specification"; libyal libregf): the 4096-byte base block with
its checksum and sequence numbers, the hive bins and their cells, then the key tree from the
root cell: key nodes (`nk`), subkey lists (`lf`, `lh`, `li`, `ri`), value lists, value keys
(`vk`) and big data (`db`).

Every key and value is listed with its cell's absolute byte offset; a value's data keeps its
own offset (or `resident`, stored in the value key itself). Key last-written times are the
stored FILETIME with basis `windows_filetime_utc`. Transaction logs (`.LOG1`/`.LOG2`) are not
applied: unequal sequence numbers are reported, the bytes are read as they are. Cells that are
not allocated are listed by offset with the signature their first bytes carry; they are not
parsed into keys or values and their status is unknown.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..schemas.exported_artifacts import RawField, Scalar, ValueKind
from .exported_common import (
    DEPTH_MAX,
    Budget,
    Parsed,
    digest16,
    filetime_field,
    raw_field,
)

REGF_PARSE_VERSION = "regf-parse-1"
REGF_MAGIC = b"regf"
BASE_BLOCK = 4096
BIG_DATA_SEGMENT = 16344
VALUE_TYPES = {
    0: "REG_NONE",
    1: "REG_SZ",
    2: "REG_EXPAND_SZ",
    3: "REG_BINARY",
    4: "REG_DWORD",
    5: "REG_DWORD_BIG_ENDIAN",
    6: "REG_LINK",
    7: "REG_MULTI_SZ",
    8: "REG_RESOURCE_LIST",
    9: "REG_FULL_RESOURCE_DESCRIPTOR",
    10: "REG_RESOURCE_REQUIREMENTS_LIST",
    11: "REG_QWORD",
}
_TEXT_TYPES = {1, 2, 6, 7}
KEY_COMP_NAME = 0x0020
VALUE_COMP_NAME = 0x0001


def is_regf(data: bytes) -> bool:
    return data.startswith(REGF_MAGIC)


def _u16(d: bytes, o: int) -> int:
    return int.from_bytes(d[o : o + 2], "little")


def _u32(d: bytes, o: int) -> int:
    return int.from_bytes(d[o : o + 4], "little")


def _typed(vtype: int, data: bytes | None) -> tuple[ValueKind, Scalar]:
    """The value's kind and, for integer types, its value (text and bytes are withheld)."""
    if data is None:
        return "none", None
    if vtype in (4, 5) and len(data) >= 4:
        return "integer", int.from_bytes(data[:4], "little" if vtype == 4 else "big")
    if vtype == 11 and len(data) >= 8:
        return "integer", int.from_bytes(data[:8], "little")
    return ("text" if vtype in _TEXT_TYPES else "bytes"), None


@dataclass(frozen=True)
class _Cell:
    at: int
    """Absolute offset of the cell's size field."""
    size: int
    allocated: bool

    @property
    def data(self) -> int:
        return self.at + 4


class _Hive:
    def __init__(self, data: bytes, out: Parsed) -> None:
        self.d = data
        self.out = out
        self.cells: dict[int, _Cell] = {}
        self.minor = 0
        self.seen: set[int] = set()

    # -- layout ---------------------------------------------------------------------------

    def run(self) -> None:
        d, out = self.d, self.out
        if len(d) < BASE_BLOCK:
            out.header.append(raw_field("signature", d, 0, 4, "regf"))
            out.error("truncated", "The file ends inside the 4096-byte base block.", len(d))
            return
        names = (
            ("primary_sequence", 4),
            ("secondary_sequence", 8),
            ("major_version", 20),
            ("minor_version", 24),
            ("file_type", 28),
            ("file_format", 32),
            ("root_cell_offset", 36),
            ("hive_bins_data_size", 40),
            ("clustering_factor", 44),
        )
        vals = {n: _u32(d, o) for n, o in names}
        out.header.append(raw_field("signature", d, 0, 4, "regf"))
        out.header += [raw_field(n, d, o, 4, vals[n]) for n, o in names]
        fname = d[48:112].decode("utf-16-le", "replace").split("\x00", 1)[0]
        out.header.append(RawField(name="file_name", offset=48, length=64, value=fname))
        stored = _u32(d, 508)
        out.header.append(raw_field("checksum", d, 508, 4, stored))
        out.header_times.append(filetime_field("last_written", d, 12))
        self.minor = vals["minor_version"]
        x = 0
        for i in range(127):
            x ^= _u32(d, i * 4)
        x = 1 if x == 0 else (0xFFFFFFFE if x == 0xFFFFFFFF else x)
        if x != stored:
            out.error(
                "checksum_invalid", "The base block checksum does not match its bytes.", 508, 4
            )
        if vals["primary_sequence"] != vals["secondary_sequence"]:
            out.error(
                "sequence_mismatch",
                "The sequence numbers differ: changes may sit in transaction logs, "
                "which are not applied.",
                4,
                8,
            )
        if vals["major_version"] != 1 or vals["file_type"] != 0:
            out.error(
                "unsupported_version",
                "Only primary hive files of major version 1 are read.",
                20,
                12,
            )
            return
        try:
            self.bins(vals["hive_bins_data_size"])
            self.key(vals["root_cell_offset"], None, "", 0, expect_root=True)
            self.unallocated()
        except Budget:
            out.budget_exhausted = True
            out.error("budget_exhausted", "The parse stopped at its work budget.", 0)

    def bins(self, declared: int) -> None:
        d, out = self.d, self.out
        end = BASE_BLOCK + declared
        if end > len(d):
            out.error("bins_truncated", "The file ends before the declared hive bins data.", len(d))
            end = len(d) - (len(d) - BASE_BLOCK) % 4096
        at = BASE_BLOCK
        while at + 32 <= end:
            out.step()
            if d[at : at + 4] != b"hbin":
                out.error(
                    "hbin_signature",
                    "A hive bin does not start with 'hbin'; the rest is not read.",
                    at,
                    4,
                )
                return
            size = _u32(d, at + 8)
            if size < 4096 or size % 4096 or at + size > end:
                out.error(
                    "hbin_size", "A hive bin's size is impossible; the rest is not read.", at + 8, 4
                )
                return
            if _u32(d, at + 4) != at - BASE_BLOCK:
                out.error(
                    "hbin_offset",
                    "A hive bin's stored offset differs from its position.",
                    at + 4,
                    4,
                )
            c = at + 32
            while c + 4 <= at + size:
                out.step()
                raw = int.from_bytes(d[c : c + 4], "little", signed=True)
                n = -raw if raw < 0 else raw
                if n < 8 or n % 8 or c + n > at + size:
                    out.error(
                        "cell_size",
                        "A cell's size is impossible; the rest of its bin is not read.",
                        c,
                        4,
                    )
                    break
                self.cells[c - BASE_BLOCK] = _Cell(c, n, raw < 0)
                c += n
            at += size

    def cell(self, rel: int, want: bytes | None, parent: int | None) -> _Cell | None:
        c = self.cells.get(rel)
        if c is None:
            self.out.error(
                "cell_not_found",
                f"Offset {rel} is not the start of a cell.",
                min(BASE_BLOCK + rel, len(self.d)),
                entry=parent,
            )
            return None
        if not c.allocated:
            self.out.error(
                "cell_not_allocated", "A reference points at an unallocated cell.", c.at, 4, parent
            )
            return None
        if want is not None and self.d[c.data : c.data + 2] != want:
            self.out.error(
                "cell_signature", f"Expected a '{want.decode()}' cell.", c.data, 2, parent
            )
            return None
        return c

    # -- keys and values --------------------------------------------------------------------

    def key(
        self, rel: int, parent: int | None, base: str, depth: int, expect_root: bool = False
    ) -> None:
        out, d = self.out, self.d
        out.step()
        if rel in self.seen:
            out.error(
                "key_loop",
                "A key is referenced twice; it is listed once.",
                BASE_BLOCK + rel,
                entry=parent,
            )
            return
        if depth >= DEPTH_MAX:
            out.error(
                "depth_exceeded",
                "Key nesting deeper than the parser's limit.",
                BASE_BLOCK + rel,
                entry=parent,
            )
            return
        c = self.cell(rel, b"nk", parent)
        if c is None:
            return
        self.seen.add(rel)
        k = c.data
        if c.size < 4 + 76:
            out.error(
                "cell_truncated",
                "The key node is shorter than its fixed fields.",
                c.at,
                c.size,
                parent,
            )
            return
        flags = _u16(d, k + 2)
        nlen = _u16(d, k + 72)
        raw_name = d[k + 76 : k + 76 + nlen]
        if k + 76 + nlen > c.at + c.size:
            out.error("name_truncated", "The key name runs past its cell.", k + 76, nlen, parent)
        name = (
            raw_name.decode("latin-1")
            if flags & KEY_COMP_NAME
            else raw_name.decode("utf-16-le", "replace")
        )
        path = name if not base else f"{base}\\{name}"
        n_sub, n_val = _u32(d, k + 20), _u32(d, k + 36)
        fields = (
            raw_field("cell_size", d, c.at, 4, -c.size),
            raw_field("flags", d, k + 2, 2, flags),
            raw_field("parent_offset", d, k + 16, 4, _u32(d, k + 16)),
            raw_field("subkey_count", d, k + 20, 4, n_sub),
            raw_field("subkeys_list_offset", d, k + 28, 4, _u32(d, k + 28)),
            raw_field("value_count", d, k + 36, 4, n_val),
            raw_field("values_list_offset", d, k + 40, 4, _u32(d, k + 40)),
            raw_field("security_offset", d, k + 44, 4, _u32(d, k + 44)),
            raw_field("class_name_length", d, k + 74, 2, _u16(d, k + 74)),
            RawField(name="name", offset=k + 76, length=nlen, value=name),
        )
        idx = out.add(
            parent=parent,
            path=path,
            kind="key",
            type_name="nk",
            offset=c.at,
            length=c.size,
            value_kind="container",
            n_children=n_sub + n_val,
            state="allocated",
            times=(filetime_field("last_written", d, k + 4),),
            fields=fields,
        )
        if expect_root and not flags & 0x0004:
            out.error(
                "root_flag_missing",
                "The root cell is not flagged as the hive's root key.",
                k + 2,
                2,
                idx,
            )
        if n_val:
            self.values(_u32(d, k + 40), n_val, idx, path)
        if n_sub:
            kids: list[int] = []
            self.subkeys(_u32(d, k + 28), idx, kids, 0)
            if len(kids) != n_sub:
                out.error(
                    "subkey_count_mismatch",
                    f"The key lists {len(kids)} subkeys; it declares {n_sub}.",
                    k + 20,
                    4,
                    idx,
                )
            for r in kids:
                self.key(r, idx, path, depth + 1)

    def subkeys(self, rel: int, parent: int, kids: list[int], depth: int) -> None:
        out, d = self.out, self.d
        out.step()
        c = self.cell(rel, None, parent)
        if c is None:
            return
        sig = d[c.data : c.data + 2]
        n = _u16(d, c.data + 2)
        at = c.data + 4
        width = 8 if sig in (b"lf", b"lh") else 4
        if sig not in (b"lf", b"lh", b"li", b"ri"):
            out.error(
                "cell_signature", "Expected a subkey list (lf, lh, li or ri).", c.data, 2, parent
            )
            return
        if at + n * width > c.at + c.size:
            out.error(
                "list_truncated", "The subkey list runs past its cell.", c.data + 2, 2, parent
            )
            n = max(0, (c.at + c.size - at) // width)
        for i in range(n):
            r = _u32(d, at + i * width)
            if sig == b"ri":
                if depth >= 4:
                    out.error("depth_exceeded", "Index roots nest too deep.", c.data, 2, parent)
                    return
                self.subkeys(r, parent, kids, depth + 1)
            else:
                kids.append(r)

    def values(self, rel: int, n: int, parent: int, path: str) -> None:
        out, d = self.out, self.d
        c = self.cell(rel, None, parent)
        if c is None:
            return
        if c.data + 4 * n > c.at + c.size:
            out.error(
                "list_truncated", "The value list runs past its cell.", c.data, c.size - 4, parent
            )
            n = (c.size - 4) // 4
        for i in range(n):
            self.value(_u32(d, c.data + 4 * i), parent, path)

    def value(self, rel: int, parent: int, path: str) -> None:
        out, d = self.out, self.d
        out.step()
        c = self.cell(rel, b"vk", parent)
        if c is None:
            return
        v = c.data
        if c.size < 4 + 20:
            out.error(
                "cell_truncated",
                "The value key is shorter than its fixed fields.",
                c.at,
                c.size,
                parent,
            )
            return
        nlen, size_raw, doff, vtype, flags = (
            _u16(d, v + 2),
            _u32(d, v + 4),
            _u32(d, v + 8),
            _u32(d, v + 12),
            _u16(d, v + 16),
        )
        raw_name = d[v + 20 : v + 20 + nlen]
        name = (
            raw_name.decode("latin-1")
            if flags & VALUE_COMP_NAME
            else raw_name.decode("utf-16-le", "replace")
        )
        resident = bool(size_raw & 0x80000000)
        size = size_raw & 0x7FFFFFFF
        tname = VALUE_TYPES.get(vtype, f"REG_UNKNOWN_{vtype}")
        data, data_at, note = self.value_data(resident, size, doff, v, parent)
        fields = (
            raw_field("cell_size", d, c.at, 4, -c.size),
            raw_field("data_size", d, v + 4, 4, size_raw),
            raw_field("data_offset", d, v + 8, 4, doff),
            raw_field("data_type", d, v + 12, 4, vtype),
            raw_field("flags", d, v + 16, 2, flags),
            RawField(name="name", offset=v + 20, length=nlen, value=name),
            RawField(name="data_storage", offset=v + 4, length=4, value=note),
        )
        vk, value = _typed(vtype, data)
        idx = out.add(
            parent=parent,
            path=f"{path}:{name or '(default)'}",
            kind="value",
            type_name=tname,
            offset=c.at,
            length=c.size,
            data_offset=data_at,
            data_length=len(data) if data is not None else None,
            value_kind=vk,
            value=value,
            value_bytes=len(data) if data is not None and vk in ("text", "bytes") else None,
            value_digest=digest16(data) if data is not None and vk in ("text", "bytes") else None,
            state="allocated",
            fields=fields,
        )
        if data is None:
            return
        if vk == "text":
            parts = data.decode("utf-16-le", "replace").split("\x00")
            if vtype == 7:
                strings = [p for p in parts if p]
                out.keep(
                    idx,
                    "\n".join(strings),
                    "text",
                    f"UTF-16LE, {len(strings)} strings, one per line",
                )
            else:
                out.keep(idx, parts[0], "text", "UTF-16LE up to the first NUL")
            if len(data) % 2:
                out.error(
                    "string_odd_length",
                    "A UTF-16 string has an odd byte count.",
                    data_at or v,
                    len(data),
                    idx,
                )
        elif vk == "bytes":
            out.keep(idx, data.hex(), "bytes", "value bytes in hex")
        elif vk == "integer":
            out.keep(idx, value, "integer", "little-endian" if vtype != 5 else "big-endian")

    def value_data(
        self, resident: bool, size: int, doff: int, v: int, parent: int
    ) -> tuple[bytes | None, int | None, str]:
        d, out = self.d, self.out
        if resident:
            if size > 4:
                out.error(
                    "resident_size", "A resident value is larger than 4 bytes.", v + 4, 4, parent
                )
                size = 4
            return d[v + 8 : v + 8 + size], v + 8, "resident"
        if size == 0:
            return b"", None, "empty"
        if size > BIG_DATA_SEGMENT and self.minor >= 4:
            c = self.cells.get(doff)
            if c and c.allocated and d[c.data : c.data + 2] == b"db":
                return self.big_data(c, size, parent)
        c = self.cell(doff, None, parent)
        if c is None:
            return None, None, "unreadable"
        if size > c.size - 4:
            out.error(
                "data_truncated", "The value data is larger than its cell.", c.at, c.size, parent
            )
            size = c.size - 4
        return d[c.data : c.data + size], c.data, "cell"

    def big_data(self, c: _Cell, size: int, parent: int) -> tuple[bytes | None, int | None, str]:
        d = self.d
        n = _u16(d, c.data + 2)
        lst = self.cell(_u32(d, c.data + 4), None, parent)
        if lst is None:
            return None, None, "unreadable"
        chunks: list[bytes] = []
        for i in range(min(n, (lst.size - 4) // 4)):
            seg = self.cell(_u32(d, lst.data + 4 * i), None, parent)
            if seg is None:
                return None, None, "unreadable"
            chunks.append(d[seg.data : seg.data + min(BIG_DATA_SEGMENT, seg.size - 4)])
        data = b"".join(chunks)[:size]
        if len(data) < size:
            self.out.error(
                "data_truncated",
                "The big-data segments hold less than the value size.",
                c.at,
                c.size,
                parent,
            )
        return data, c.data, f"big data, {n} segments (offset is the db cell)"

    def unallocated(self) -> None:
        for rel, c in sorted(self.cells.items()):
            if c.allocated:
                continue
            self.out.step()
            sig = self.d[c.data : c.data + 2]
            word = (
                sig.decode("latin-1")
                if sig in (b"nk", b"vk", b"sk", b"lf", b"lh", b"li", b"ri", b"db")
                else "none"
            )
            self.out.add(
                path=f"unallocated@{rel}",
                kind="unallocated_cell",
                type_name=word,
                offset=c.at,
                length=c.size,
                value_kind="none",
                state="unallocated_status_unknown",
                fields=(
                    raw_field("cell_size", self.d, c.at, 4, c.size),
                    RawField(name="signature_bytes", offset=c.data, length=2, value=word),
                ),
            )


def parse_regf(data: bytes) -> Parsed:
    out = Parsed("registry_hive", "regf_parse", REGF_PARSE_VERSION)
    _Hive(data, out).run()
    return out
