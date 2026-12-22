"""Bounded ZIP inspection (FF08): list members, flag unsafe names, open nested archives within
explicit limits, never extract to disk and never try a password.

- The central directory is read when present. A file without one (cut short) is listed from its
  local headers up to the cut, with status `truncated`; members whose data runs past the end are
  `truncated`.
- A member is read (hashed and type-detected) only when it is not encrypted, uses stored or
  deflate compression, its declared size and ratio are within `MailLimits`, the nesting depth
  allows it and the per-exhibit read budget has room. Bytes are read with a hard cap, so a
  member that lies about its size is still stopped (`over_member_limit`).
- A member that is itself a ZIP is listed one level deeper, up to `max_depth`.
- Names are shown as stored (control characters escaped) with the reasons they would be unsafe
  to extract: absolute, `..`, backslash, drive letter, NUL, control character, empty, duplicate.
"""

from __future__ import annotations

import hashlib
import io
import re
import struct
import zipfile
import zlib
from dataclasses import dataclass

from ..file_checks import detect_type
from ..schemas.mail import (
    ArchiveListing,
    ArchiveMember,
    ArchiveStatus,
    MailLimits,
    MemberReadState,
    PathIssue,
)

_METHODS = {0: "stored", 8: "deflate", 9: "deflate64", 12: "bzip2", 14: "lzma", 99: "aes"}
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_LOCAL = b"PK\x03\x04"
_DEPTH = "Not opened: nesting depth limit."


def is_zip(data: bytes) -> bool:
    return data.startswith((_LOCAL, b"PK\x05\x06"))


@dataclass
class Budget:
    limits: MailLimits
    read_bytes: int = 0
    members: int = 0


def _display(name: str) -> str:
    return _CONTROL.sub(lambda m: f"\\x{ord(m.group()):02x}", name)[:500]


def path_issues(name: str, seen: set[str]) -> list[PathIssue]:
    out: list[PathIssue] = []
    if not name:
        out.append("empty")
    if name.startswith(("/", "\\")):
        out.append("absolute")
    if ".." in re.split(r"[\\/]", name):
        out.append("parent_traversal")
    if "\\" in name:
        out.append("backslash")
    if re.match(r"^[A-Za-z]:", name):
        out.append("drive_letter")
    if "\x00" in name:
        out.append("nul_byte")
    if _CONTROL.search(name.replace("\x00", "")):
        out.append("control_character")
    if name in seen:
        out.append("duplicate_name")
    seen.add(name)
    return out


@dataclass(frozen=True)
class _Entry:
    name: str
    flags: int
    method: int
    crc: int
    csize: int
    size: int
    offset: int
    is_dir: bool


def _central(data: bytes) -> list[_Entry] | None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return [
                _Entry(
                    i.filename,
                    i.flag_bits,
                    i.compress_type,
                    i.CRC,
                    i.compress_size,
                    i.file_size,
                    i.header_offset,
                    i.is_dir(),
                )
                for i in z.infolist()
            ]
    except (zipfile.BadZipFile, OSError, ValueError, EOFError, NotImplementedError):
        return None


def _local_scan(data: bytes, cap: int) -> list[_Entry]:
    """Local headers in order, stopping at the first that is not complete or has no stated
    size (data descriptor)."""
    out: list[_Entry] = []
    pos = 0
    while len(out) < cap and data.startswith(_LOCAL, pos) and pos + 30 <= len(data):
        (_, _, flags, method, _, _, crc, csize, size, nlen, xlen) = struct.unpack_from(
            "<IHHHHHIIIHH", data, pos
        )
        name_b = data[pos + 30 : pos + 30 + nlen]
        if len(name_b) < nlen:
            break
        name = name_b.decode("utf-8" if flags & 0x800 else "cp437", "replace")
        out.append(_Entry(name, flags, method, crc, csize, size, pos, name.endswith("/")))
        if flags & 0x08:
            break
        pos += 30 + nlen + xlen + csize
    return out


def _member_bytes(data: bytes, e: _Entry, cap: int) -> bytes | MemberReadState:
    if e.offset + 30 > len(data):
        return "truncated"
    nlen, xlen = struct.unpack_from("<HH", data, e.offset + 26)
    start = e.offset + 30 + nlen + xlen
    raw = data[start : start + e.csize]
    if len(raw) < e.csize:
        return "truncated"
    if e.method == 0:
        out = raw[: cap + 1]
    else:
        d = zlib.decompressobj(-15)
        try:
            out = d.decompress(raw, cap + 1)
        except zlib.error:
            return "crc_mismatch"
    if len(out) > cap:
        return "over_member_limit"
    if zlib.crc32(out) != e.crc or len(out) != e.size:
        return "crc_mismatch"
    return out


def _read_state(e: _Entry, b: Budget) -> MemberReadState | None:
    lim = b.limits
    if e.is_dir:
        return "directory"
    if e.flags & 0x1 or e.method == 99:
        return "encrypted"
    if e.method not in (0, 8):
        return "unsupported_method"
    if e.size > lim.max_member_bytes:
        return "over_member_limit"
    if e.size > max(e.csize, 1) * lim.max_ratio:
        return "over_ratio_limit"
    if b.read_bytes + e.size > lim.max_read_bytes_total:
        return "over_total_limit"
    return None


def inspect_zip(data: bytes, budget: Budget, depth: int = 0) -> ArchiveListing:
    lim = budget.limits
    entries = _central(data)
    status: ArchiveStatus = "read"
    reason = None
    declared: int | None = None
    if entries is None:
        entries = _local_scan(data, lim.max_members_per_archive + 1)
        status = "truncated" if entries else "unreadable"
        reason = (
            "No central directory: listed from local headers up to where the file ends."
            if entries
            else "Not a readable ZIP archive."
        )
    else:
        declared = len(entries)
    members: list[ArchiveMember] = []
    seen: set[str] = set()
    not_listed = 0
    for i, e in enumerate(entries):
        if len(members) >= lim.max_members_per_archive or budget.members >= lim.max_members_total:
            not_listed = len(entries) - i
            break
        budget.members += 1
        members.append(_member(i, e, data, budget, depth, seen))
    return ArchiveListing(
        status=status,
        reason=reason,
        depth=depth,
        n_members_declared=declared,
        members=members,
        n_not_listed=not_listed,
        limits_hit=_hits(members, not_listed),
    )


_NOT_LIMITS = ("read", "directory", "encrypted", "truncated", "crc_mismatch", "unsupported_method")


def _hits(members: list[ArchiveMember], not_listed: int) -> list[str]:
    """The limits that stopped reading in this listing (not in nested ones)."""
    hits = {m.read_state for m in members if m.read_state not in _NOT_LIMITS}
    hits |= {"depth_limit" for m in members if m.archive and m.archive.reason == _DEPTH}
    if not_listed:
        hits.add("member_count_limit")
    return sorted(hits)


def _member(
    i: int, e: _Entry, data: bytes, budget: Budget, depth: int, seen: set[str]
) -> ArchiveMember:
    state = _read_state(e, budget)
    got: bytes | None = None
    if state is None:
        res = _member_bytes(data, e, budget.limits.max_member_bytes)
        if isinstance(res, bytes):
            got, state = res, "read"
            budget.read_bytes += len(res)
        else:
            state = res
    nested = None
    if got is not None and is_zip(got):
        if depth + 1 >= budget.limits.max_depth:
            nested = ArchiveListing(
                status="unreadable",
                reason=_DEPTH,
                depth=depth + 1,
                n_members_declared=None,
                members=[],
            )
        else:
            nested = inspect_zip(got, budget, depth + 1)
    return ArchiveMember(
        index=i,
        name=_display(e.name),
        issues=path_issues(e.name, seen),
        is_dir=e.is_dir,
        method=_METHODS.get(e.method, f"method {e.method}"),
        encrypted=bool(e.flags & 0x1) or e.method == 99,
        compressed_size=e.csize,
        declared_size=e.size,
        local_header_offset=e.offset,
        crc32=f"{e.crc:08x}",
        read_state=state,
        n_bytes=None if got is None else len(got),
        sha256=None if got is None else hashlib.sha256(got).hexdigest(),
        detected_type=None if got is None else detect_type(got).media_type,
        archive=nested,
    )


def member_bytes(data: bytes, index: int, limits: MailLimits) -> bytes | MemberReadState | None:
    """One member's bytes under the same rules as the listing (None: no such member)."""
    entries = _central(data)
    if entries is None:
        entries = _local_scan(data, limits.max_members_per_archive + 1)
    if index >= len(entries) or index >= limits.max_members_per_archive:
        return None
    e = entries[index]
    state = _read_state(e, Budget(limits))
    if state is not None:
        return state
    return _member_bytes(data, e, limits.max_member_bytes)
