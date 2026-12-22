"""Exported Windows and Apple artifact oracle (SYNTHETIC ONLY). Deterministic, standard library.

    uv run python scripts/make_exported_artifacts.py
    # -> tests/fixtures/synthetic_only/exported_artifacts/

Small writers build each file byte by byte, so every object, cell, entry and attribute offset is
known by construction. They share no code with the parsers (`ryuzaki_core.ingest.plist_parse`,
`regf_parse`, `mft_parse`). The two good property lists are read back with the standard
library's `plistlib` (an independent reader) to prove they are valid and hold the values written.

Known-answer files:
- `harbour-prefs.plist`      binary plist: dict with an ASCII string longer than 14 characters
                             (length continuation), int, real, true, date, data, an array with a
                             UTF-16 string and a negative 8-byte int, a nested dict with a UID.
- `harbour-prefs-xml.plist`  the same structure as an XML plist.
- `NTUSER-synthetic.DAT`     registry hive: ROOT\\Software\\Harbour with REG_SZ, resident
                             REG_DWORD, REG_QWORD, REG_BINARY, REG_MULTI_SZ and a default value;
                             one unallocated cell holding an old value key's bytes.
- `MFT-synthetic.bin`        `$MFT` export, 1024-byte entries: #0 in use ($MFT, non-resident
                             $DATA), #1 all zero, #2 a directory, #3 not in use with resident
                             $DATA crossing the first sector boundary (fixup applied), #4 BAAD,
                             #5 a file with Win32 and DOS names.

Malformed files (each derived from a good one; the change and where it is are in expected.json):
`bad-truncated.plist`, `bad-cycle.plist`, `bad-syntax.plist`, `bad-entity.plist`,
`bad-checksum.DAT`, `bad-cell.DAT`, `bad-truncated.DAT`, `bad-fixup-MFT.bin`,
`bad-truncated-MFT.bin`.
"""

from __future__ import annotations

import hashlib
import json
import plistlib
import struct
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures" / "synthetic_only" / "exported_artifacts"

T_CREATED = datetime(2026, 3, 1, 12, 0, 0, tzinfo=UTC)
T_MODIFIED = datetime(2026, 3, 2, 8, 30, 0, tzinfo=UTC)
T_FN = datetime(2025, 11, 20, 9, 15, 0, tzinfo=UTC)
APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=UTC)


def iso(dt: datetime) -> str:
    return dt.isoformat(timespec="microseconds").replace("+00:00", "Z")


def filetime(dt: datetime) -> int:
    return int((dt - datetime(1601, 1, 1, tzinfo=UTC)).total_seconds()) * 10_000_000


def d16(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()[:16]


# -- binary plist --------------------------------------------------------------------------


def bplist(objects: list[bytes], top: int = 0) -> tuple[bytes, list[int]]:
    """Objects (already encoded, refs one byte) -> file bytes and each object's offset."""
    buf = bytearray(b"bplist00")
    offsets = []
    for o in objects:
        offsets.append(len(buf))
        buf += o
    table = len(buf)
    for off in offsets:
        buf += off.to_bytes(2, "big")
    buf += bytes(6) + bytes([2, 1]) + len(objects).to_bytes(8, "big")
    buf += top.to_bytes(8, "big") + table.to_bytes(8, "big")
    return bytes(buf), offsets


def blen(hi: int, n: int) -> bytes:
    return bytes([hi << 4 | n]) if n < 15 else bytes([hi << 4 | 0xF, 0x10, n])


def make_bplist() -> tuple[bytes, dict[str, Any]]:
    keys = ["name", "count", "ratio", "enabled", "created", "avatar", "tags", "nested"]
    name = "Synthetic harbour profile"
    created = (T_CREATED - APPLE_EPOCH).total_seconds()
    objs: list[bytes] = [b""] * 21
    objs[0] = blen(0xD, 8) + bytes(range(1, 9)) + bytes(range(9, 17))
    for i, k in enumerate(keys, 1):
        objs[i] = blen(0x5, len(k)) + k.encode("ascii")
    objs[9] = blen(0x5, len(name)) + name.encode("ascii")
    objs[10] = b"\x10\x2a"
    objs[11] = b"\x23" + struct.pack(">d", 0.25)
    objs[12] = b"\x09"
    objs[13] = b"\x33" + struct.pack(">d", created)
    objs[14] = b"\x44" + bytes.fromhex("deadbeef")
    objs[15] = blen(0xA, 2) + bytes([17, 18])
    objs[16] = blen(0xD, 1) + bytes([20, 19])
    objs[17] = blen(0x6, 4) + "café".encode("utf-16-be")
    objs[18] = b"\x13" + (-3).to_bytes(8, "big", signed=True)
    objs[19] = b"\x80\x07"
    objs[20] = blen(0x5, 3) + b"uid"
    data, off = bplist(objs)
    back = plistlib.loads(data)
    assert back["name"] == name and back["count"] == 42 and back["tags"] == ["café", -3]
    assert back["nested"]["uid"] == plistlib.UID(7) and back["avatar"] == bytes.fromhex("deadbeef")
    ent = {
        "/": {"offset": off[0], "length": 17, "kind": "dict", "n_children": 8},
        "/name": {
            "offset": off[9],
            "length": 3 + len(name),
            "kind": "string",
            "value_bytes": len(name),
            "value_digest": d16(name.encode()),
            "decoded": name,
            "data_offset": off[9] + 3,
        },
        "/count": {"offset": off[10], "length": 2, "kind": "integer", "value": 42},
        "/ratio": {"offset": off[11], "length": 9, "kind": "real", "value": 0.25},
        "/enabled": {"offset": off[12], "length": 1, "kind": "boolean", "value": True},
        "/created": {
            "offset": off[13],
            "length": 9,
            "kind": "date",
            "time": {
                "raw": created,
                "basis": "apple_absolute_2001_utc",
                "utc": iso(T_CREATED),
                "offset": off[13] + 1,
            },
        },
        "/avatar": {
            "offset": off[14],
            "length": 5,
            "kind": "data",
            "value_bytes": 4,
            "value_digest": d16(bytes.fromhex("deadbeef")),
            "decoded": "deadbeef",
        },
        "/tags": {"offset": off[15], "length": 3, "kind": "array", "n_children": 2},
        "/tags/0": {
            "offset": off[17],
            "length": 9,
            "kind": "string",
            "decoded": "café",
            "value_digest": d16("café".encode("utf-16-be")),
        },
        "/tags/1": {"offset": off[18], "length": 9, "kind": "integer", "value": -3},
        "/nested": {"offset": off[16], "length": 3, "kind": "dict", "n_children": 1},
        "/nested/uid": {"offset": off[19], "length": 2, "kind": "uid", "value": 7},
    }
    return data, {"format": "plist_binary", "entries": ent, "n_entries": 12, "errors": []}


def make_bplist_cycle() -> tuple[bytes, dict[str, Any]]:
    data, off = bplist([blen(0xA, 1) + bytes([1]), blen(0xA, 1) + bytes([0])])
    return data, {
        "format": "plist_binary",
        "entries": {
            "/": {"offset": off[0], "length": 2, "kind": "array"},
            "/0": {"offset": off[1], "length": 2, "kind": "array"},
        },
        "errors": [{"code": "reference_cycle", "offset": off[0]}],
        "change": "object 1 (an array) references object 0, its own parent",
    }


# -- XML plist -----------------------------------------------------------------------------

XML_HEAD = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
    '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
    '<plist version="1.0">\n'
)


def make_xml() -> tuple[bytes, dict[str, Any]]:
    buf = bytearray(XML_HEAD.encode())
    ent: dict[str, Any] = {}

    def put(s: str) -> int:
        at = len(buf)
        buf.extend(s.encode("utf-8"))
        return at

    def value(path: str, tag: str, text: str | None, **extra: Any) -> None:
        if text is None:
            at = put(f"<{tag}/>")
            ent[path] = {"offset": at, "length": len(buf) - at, **extra}
            return
        at = put(f"<{tag}>")
        c0 = len(buf)
        put(text)
        c1 = len(buf)
        put(f"</{tag}>")
        ent[path] = {
            "offset": at,
            "length": len(buf) - at,
            "data_offset": c0,
            "data_length": c1 - c0,
            **extra,
        }

    name = "Synthetic harbour profile &amp; notes"
    dict_at = put("<dict>\n")
    put("\t<key>name</key>\n\t")
    value(
        "/name",
        "string",
        name,
        kind="string",
        decoded="Synthetic harbour profile & notes",
        value_digest=d16(b"Synthetic harbour profile & notes"),
    )
    put("\n\t<key>count</key>\n\t")
    value("/count", "integer", "42", kind="integer", value=42)
    put("\n\t<key>ratio</key>\n\t")
    value("/ratio", "real", "0.25", kind="real", value=0.25)
    put("\n\t<key>enabled</key>\n\t")
    value("/enabled", "true", None, kind="boolean", value=True)
    put("\n\t<key>created</key>\n\t")
    value(
        "/created",
        "date",
        "2026-03-01T12:00:00Z",
        kind="date",
        time={
            "raw": "2026-03-01T12:00:00Z",
            "basis": "iso8601_utc_as_written",
            "utc": "2026-03-01T12:00:00Z",
        },
    )
    put("\n\t<key>avatar</key>\n\t")
    value("/avatar", "data", "3q2+7w==", kind="data", value_bytes=4, decoded="deadbeef")
    put("\n\t<key>tags</key>\n\t")
    arr_at = put("<array>\n\t\t")
    value("/tags/0", "string", "café", kind="string", decoded="café")
    put("\n\t\t")
    value("/tags/1", "integer", "-3", kind="integer", value=-3)
    put("\n\t</array>")
    ent["/tags"] = {"offset": arr_at, "length": len(buf) - arr_at, "kind": "array", "n_children": 2}
    put("\n</dict>")
    ent["/"] = {"offset": dict_at, "length": len(buf) - dict_at, "kind": "dict", "n_children": 7}
    put("\n</plist>\n")
    data = bytes(buf)
    back = plistlib.loads(data)
    assert back["name"] == "Synthetic harbour profile & notes" and back["tags"] == ["café", -3]
    assert back["created"] == datetime(2026, 3, 1, 12, 0, 0) and back["avatar"] == bytes.fromhex(
        "deadbeef"
    )
    return data, {"format": "plist_xml", "entries": ent, "n_entries": 10, "errors": []}


# -- registry hive ---------------------------------------------------------------------------


class Bin:
    """One 4096-byte hive bin; `alloc` returns the cell's offset relative to the bins start."""

    def __init__(self) -> None:
        self.buf = bytearray(
            b"hbin" + (0).to_bytes(4, "little") + (4096).to_bytes(4, "little") + bytes(8)
        )
        self.buf += filetime(T_MODIFIED).to_bytes(8, "little") + bytes(4)

    def cell(self, body: bytes, allocated: bool = True) -> int:
        at = len(self.buf)
        size = (4 + len(body) + 7) // 8 * 8
        self.buf += (-size if allocated else size).to_bytes(4, "little", signed=True)
        self.buf += body + bytes(size - 4 - len(body))
        return at

    def patch(self, rel: int, field: int, value: int) -> None:
        o = rel + 4 + field
        self.buf[o : o + 4] = value.to_bytes(4, "little")

    def close(self) -> bytes:
        rest = 4096 - len(self.buf)
        self.buf += rest.to_bytes(4, "little") + bytes(rest - 4)
        return bytes(self.buf)


NONE = 0xFFFFFFFF


def nk(name: str, flags: int, parent: int) -> bytes:
    b = b"nk" + flags.to_bytes(2, "little") + filetime(T_MODIFIED).to_bytes(8, "little")
    b += bytes(4) + parent.to_bytes(4, "little")
    b += bytes(4) + bytes(4) + NONE.to_bytes(4, "little") + NONE.to_bytes(4, "little")
    b += (
        bytes(4)
        + NONE.to_bytes(4, "little")
        + NONE.to_bytes(4, "little")
        + NONE.to_bytes(4, "little")
    )
    b += bytes(16) + bytes(4) + len(name).to_bytes(2, "little") + bytes(2) + name.encode("latin-1")
    return b


def vk(name: str, vtype: int, size: int, doff: int) -> bytes:
    flags = 1 if name else 0
    return (
        b"vk"
        + len(name).to_bytes(2, "little")
        + size.to_bytes(4, "little")
        + doff.to_bytes(4, "little")
        + vtype.to_bytes(4, "little")
        + flags.to_bytes(2, "little")
        + bytes(2)
        + name.encode("latin-1")
    )


def make_hive() -> tuple[bytes, dict[str, Any]]:
    b = Bin()
    root = b.cell(nk("ROOT", 0x2C, 0))
    soft = b.cell(nk("Software", 0x20, root))
    harb = b.cell(nk("Harbour", 0x20, soft))
    b.patch(root, 20, 1)
    b.patch(root, 28, b.cell(b"lf\x01\x00" + soft.to_bytes(4, "little") + b"Soft"))
    b.patch(soft, 20, 1)
    b.patch(soft, 28, b.cell(b"lf\x01\x00" + harb.to_bytes(4, "little") + b"Harb"))
    sz = "Synthetic Examiner\x00".encode("utf-16-le")
    multi = "alpha\x00beta\x00\x00".encode("utf-16-le")
    blob = bytes.fromhex("0102030405ff")
    qword = filetime(T_CREATED)
    dflt = "Synthetic default\x00".encode("utf-16-le")
    vals: list[tuple[str, int, int, int, bytes]] = []
    c_sz = b.cell(sz)
    vals.append(("LastUser", 1, len(sz), c_sz, sz))
    vals.append(("Count", 4, 0x80000004, 3, (3).to_bytes(4, "little")))
    c_q = b.cell(qword.to_bytes(8, "little"))
    vals.append(("InstallTime", 11, 8, c_q, qword.to_bytes(8, "little")))
    c_b = b.cell(blob)
    vals.append(("Blob", 3, len(blob), c_b, blob))
    c_m = b.cell(multi)
    vals.append(("Recent", 7, len(multi), c_m, multi))
    c_d = b.cell(dflt)
    vals.append(("", 1, len(dflt), c_d, dflt))
    vk_cells = [b.cell(vk(n, t, s, o)) for n, t, s, o, _ in vals]
    vlist = b.cell(b"".join(c.to_bytes(4, "little") for c in vk_cells))
    b.patch(harb, 36, len(vals))
    b.patch(harb, 40, vlist)
    stale = b.cell(vk("OldValue", 1, 8, 0), allocated=False)
    bins = b.close()
    base = bytearray(4096)
    base[0:4] = b"regf"
    struct.pack_into("<II", base, 4, 7, 7)
    struct.pack_into("<Q", base, 12, filetime(T_MODIFIED))
    struct.pack_into("<IIIIIII", base, 20, 1, 5, 0, 1, root, len(bins), 1)
    name = "SYNTHETIC\\NTUSER.DAT".encode("utf-16-le")
    base[48 : 48 + len(name)] = name
    x = 0
    for i in range(127):
        x ^= struct.unpack_from("<I", base, i * 4)[0]
    struct.pack_into("<I", base, 508, x)
    data = bytes(base) + bins
    A = 4096
    ent: dict[str, Any] = {
        "ROOT": {
            "offset": A + root,
            "kind": "key",
            "n_children": 1,
            "time": {"raw": filetime(T_MODIFIED), "utc": iso(T_MODIFIED), "offset": A + root + 8},
        },
        "ROOT\\Software": {"offset": A + soft, "kind": "key"},
        "ROOT\\Software\\Harbour": {"offset": A + harb, "kind": "key", "n_children": len(vals)},
    }
    for (n, t, s, o, raw), cell in zip(vals, vk_cells, strict=True):
        e: dict[str, Any] = {"offset": A + cell, "kind": "value", "data_length": len(raw)}
        e["data_offset"] = A + cell + 4 + 8 if s & 0x80000000 else A + o + 4
        if t not in (4, 11):
            e["value_digest"] = d16(raw)
        ent[f"ROOT\\Software\\Harbour:{n or '(default)'}"] = e
    ent["ROOT\\Software\\Harbour:LastUser"] |= {
        "type_name": "REG_SZ",
        "decoded": "Synthetic Examiner",
    }
    ent["ROOT\\Software\\Harbour:Count"] |= {"type_name": "REG_DWORD", "value": 3}
    ent["ROOT\\Software\\Harbour:InstallTime"] |= {"type_name": "REG_QWORD", "value": qword}
    ent["ROOT\\Software\\Harbour:Blob"] |= {"type_name": "REG_BINARY", "decoded": blob.hex()}
    ent["ROOT\\Software\\Harbour:Recent"] |= {"type_name": "REG_MULTI_SZ", "decoded": "alpha\nbeta"}
    ent["ROOT\\Software\\Harbour:(default)"] |= {
        "type_name": "REG_SZ",
        "decoded": "Synthetic default",
    }
    ent[f"unallocated@{stale}"] = {
        "offset": A + stale,
        "kind": "unallocated_cell",
        "type_name": "vk",
    }
    return data, {
        "format": "registry_hive",
        "entries": ent,
        "header": {
            "root_cell_offset": root,
            "minor_version": 5,
            "last_written_raw": filetime(T_MODIFIED),
        },
        "harbour_nk_offset": A + harb,
        "errors": [],
    }


# -- $MFT export -----------------------------------------------------------------------------

ENTRY = 1024
USN = b"\x2a\x00"


def resident(atype: int, content: bytes, aid: int) -> bytes:
    length = (24 + len(content) + 7) // 8 * 8
    h = struct.pack("<IIBBHHHIHBB", atype, length, 0, 0, 24, 0, aid, len(content), 24, 0, 0)
    return h + content + bytes(length - 24 - len(content))


def nonresident(atype: int, real: int, aid: int) -> bytes:
    runs = bytes.fromhex("1101 2a00 0000 0000".replace(" ", ""))
    h = struct.pack("<IIBBHHH", atype, 64 + len(runs), 1, 0, 64, 0, aid)
    h += struct.pack("<QQHH4xQQQ", 0, 0, 64, 0, 4096, real, real)
    return h + runs


def si(t: list[datetime]) -> bytes:
    return (
        b"".join(filetime(x).to_bytes(8, "little") for x in t)
        + (0x20).to_bytes(4, "little")
        + bytes(44)
    )


def fn(parent: tuple[int, int], name: str, ns: int, t: list[datetime], size: int) -> bytes:
    ref = parent[0] | parent[1] << 48
    b = ref.to_bytes(8, "little") + b"".join(filetime(x).to_bytes(8, "little") for x in t)
    b += (
        struct.pack("<QQII", size, size, 0x20, 0)
        + bytes([len(name), ns])
        + name.encode("utf-16-le")
    )
    return b


def mft_entry(
    n: int, flags: int, seq: int, attrs: list[bytes], sig: bytes = b"FILE"
) -> tuple[bytes, list[int]]:
    """One entry with fixups applied for storage, and each attribute's offset in the entry."""
    rec = bytearray(ENTRY)
    first = 56
    a = first
    offs = []
    for at in attrs:
        offs.append(a)
        rec[a : a + len(at)] = at
        a += len(at)
    rec[a : a + 8] = b"\xff\xff\xff\xff" + bytes(4)
    used = a + 8
    rec[0:4] = sig
    struct.pack_into(
        "<HHQHHHHIIQHHI",
        rec,
        4,
        48,
        3,
        0x1000 + n,
        seq,
        1,
        first,
        flags,
        used,
        ENTRY,
        0,
        len(attrs),
        0,
        n,
    )
    usa = USN + bytes(rec[510:512]) + bytes(rec[1022:1024])
    rec[48:54] = usa
    rec[510:512] = USN
    rec[1022:1024] = USN
    return bytes(rec), offs


def make_mft() -> tuple[bytes, dict[str, Any]]:
    times = [T_CREATED, T_MODIFIED, T_MODIFIED, T_MODIFIED]
    fn_times = [T_FN, T_FN, T_FN, T_FN]
    note = ("Synthetic resident note. " * 20).encode("ascii")[:480]
    e0, o0 = mft_entry(
        0,
        0x1,
        1,
        [
            resident(0x10, si(times), 0),
            resident(0x30, fn((5, 5), "$MFT", 3, fn_times, 4096), 1),
            nonresident(0x80, 4096, 2),
        ],
    )
    e2, _ = mft_entry(
        2,
        0x3,
        2,
        [resident(0x10, si(times), 0), resident(0x30, fn((5, 5), "Harbour", 1, fn_times, 0), 1)],
    )
    e3, o3 = mft_entry(
        3,
        0x0,
        4,
        [
            resident(0x10, si(times), 0),
            resident(0x30, fn((2, 2), "notes.txt", 1, fn_times, len(note)), 1),
            resident(0x80, note, 2),
        ],
    )
    e4 = b"BAAD" + bytes(ENTRY - 4)
    e5, o5 = mft_entry(
        5,
        0x1,
        1,
        [
            resident(0x10, si(times), 0),
            resident(0x30, fn((2, 2), "REPORT~1.DOC", 2, fn_times, 9000), 1),
            resident(0x30, fn((2, 2), "report.docx", 1, fn_times, 9000), 2),
            nonresident(0x80, 9000, 3),
        ],
    )
    data = e0 + bytes(ENTRY) + e2 + e3 + e4 + e5
    data_at = 3 * ENTRY + o3[2] + 24
    assert data_at < 3 * ENTRY + 510 < data_at + len(note), (
        "the note must cross the sector boundary"
    )
    ent: dict[str, Any] = {
        "#0": {"offset": 0, "state": "in_use", "name": "$MFT"},
        "#2": {
            "offset": 2 * ENTRY,
            "state": "in_use",
            "type_name": "FILE (directory)",
            "name": "Harbour",
        },
        "#3": {"offset": 3 * ENTRY, "state": "not_in_use", "name": "notes.txt"},
        "#4": {"offset": 4 * ENTRY, "state": "bad_signature"},
        "#5": {"offset": 5 * ENTRY, "state": "in_use", "name": "report.docx"},
        "#0/$DATA[0]": {"offset": o0[2], "state": "non_resident", "real_size": 4096},
        "#3/$STANDARD_INFORMATION[0]": {
            "offset": 3 * ENTRY + o3[0],
            "times": {
                "created": {
                    "raw": filetime(T_CREATED),
                    "utc": iso(T_CREATED),
                    "offset": 3 * ENTRY + o3[0] + 24,
                },
                "modified": {
                    "raw": filetime(T_MODIFIED),
                    "utc": iso(T_MODIFIED),
                    "offset": 3 * ENTRY + o3[0] + 32,
                },
            },
        },
        "#3/$FILE_NAME[0]": {
            "offset": 3 * ENTRY + o3[1],
            "parent": "2-2",
            "namespace": "Win32",
            "times": {
                "created": {
                    "raw": filetime(T_FN),
                    "utc": iso(T_FN),
                    "offset": 3 * ENTRY + o3[1] + 24 + 8,
                }
            },
        },
        "#3/$DATA[0]": {
            "offset": 3 * ENTRY + o3[2],
            "data_offset": data_at,
            "data_length": len(note),
            "value_digest": d16(note),
            "decoded": note.hex(),
            "state": "resident",
        },
        "#5/$FILE_NAME[0]": {
            "offset": 5 * ENTRY + o5[1],
            "namespace": "DOS",
            "name": "REPORT~1.DOC",
        },
        "#5/$FILE_NAME[1]": {
            "offset": 5 * ENTRY + o5[2],
            "namespace": "Win32",
            "name": "report.docx",
        },
    }
    return data, {
        "format": "ntfs_mft",
        "entries": ent,
        "entry_size": ENTRY,
        "all_zero_entries": 1,
        "sector_tail_offset": 3 * ENTRY + 510,
        "usn_hex": USN.hex(),
        "errors": [],
    }


# -- write -------------------------------------------------------------------------------------


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    files: dict[str, tuple[bytes, dict[str, Any]]] = {}
    bp, bpe = make_bplist()
    files["harbour-prefs.plist"] = (bp, bpe)
    xp, xpe = make_xml()
    files["harbour-prefs-xml.plist"] = (xp, xpe)
    hv, hve = make_hive()
    files["NTUSER-synthetic.DAT"] = (hv, hve)
    mf, mfe = make_mft()
    files["MFT-synthetic.bin"] = (mf, mfe)

    cut = len(bp) - 20
    files["bad-truncated.plist"] = (
        bp[:cut],
        {
            "format": "plist_binary",
            "change": f"cut to {cut} bytes (the trailer is lost)",
            "errors": [{"code": "trailer_invalid"}],
        },
    )
    files["bad-cycle.plist"] = make_bplist_cycle()
    at = xp.index(b"</integer>")
    bad = xp[:at] + b"</string>" + xp[at + len(b"</integer>") :]
    files["bad-syntax.plist"] = (
        bad,
        {
            "format": "plist_xml",
            "change": f"</integer> replaced by </string> at byte {at}",
            "errors": [{"code": "xml_syntax", "tag_offset": at, "tag_length": len(b"</string>")}],
            "entries_before_error": ["/", "/name"],
        },
    )
    ent = b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist [<!ENTITY big "Synthetic">]>\n'
    ent += b'<plist version="1.0"><string>&big;</string></plist>\n'
    files["bad-entity.plist"] = (
        ent,
        {
            "format": "plist_xml",
            "change": "an internal entity declaration",
            "errors": [
                {
                    "code": "entity_refused",
                    "doctype_offset": ent.index(b"<!DOCTYPE"),
                    "doctype_end": ent.index(b"]>") + 2,
                }
            ],
        },
    )
    hb = bytearray(hv)
    hb[8:12] = (8).to_bytes(4, "little")
    files["bad-checksum.DAT"] = (
        bytes(hb),
        {
            "format": "registry_hive",
            "change": "secondary sequence set to 8, checksum not updated",
            "errors": [
                {"code": "checksum_invalid", "offset": 508},
                {"code": "sequence_mismatch", "offset": 4},
            ],
        },
    )
    hc = bytearray(hv)
    harb = hve["harbour_nk_offset"]
    hc[harb + 4 : harb + 6] = b"xx"
    files["bad-cell.DAT"] = (
        bytes(hc),
        {
            "format": "registry_hive",
            "change": f"the Harbour key's 'nk' signature at byte {harb + 4} replaced by 'xx'",
            "errors": [{"code": "cell_signature", "offset": harb + 4}],
            "missing": "ROOT\\Software\\Harbour",
        },
    )
    files["bad-truncated.DAT"] = (
        hv[: 4096 + 2048],
        {
            "format": "registry_hive",
            "change": "cut inside the first hive bin",
            "errors": [{"code": "bins_truncated"}, {"code": "cell_not_found"}],
        },
    )
    mb = bytearray(mf)
    tail = 2 * ENTRY + 510
    mb[tail] ^= 0xFF
    files["bad-fixup-MFT.bin"] = (
        bytes(mb),
        {
            "format": "ntfs_mft",
            "change": f"byte {tail} (entry 2, sector 1 tail) flipped",
            "errors": [{"code": "fixup_mismatch", "offset": tail}],
        },
    )
    mt = mf[: 3 * ENTRY + 100]
    files["bad-truncated-MFT.bin"] = (
        mt,
        {
            "format": "ntfs_mft",
            "change": "cut 100 bytes into entry 3",
            "errors": [{"code": "trailing_bytes", "offset": 3 * ENTRY, "length": 100}],
        },
    )

    oracle: dict[str, Any] = {"files": {}}
    for name, (data, exp) in files.items():
        (OUT / name).write_bytes(data)
        oracle["files"][name] = {
            "sha256": hashlib.sha256(data).hexdigest(),
            "n_bytes": len(data),
            **exp,
        }
    (OUT / "expected.json").write_text(
        json.dumps(oracle, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"wrote {len(files)} files to {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
