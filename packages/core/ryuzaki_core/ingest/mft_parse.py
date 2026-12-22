"""Read-only NTFS `$MFT` export parser with byte offsets (version `mft-parse-1`).

Input: the `$MFT` metadata file exported from an NTFS volume (the raw MFT entries back to back,
as forensic tools export it). Layout follows the documented NTFS format (libyal libfsntfs,
"New Technologies File System (NTFS)"): each entry is `FILE` with its update sequence (fixup)
array, the entry header, then attributes until the 0xFFFFFFFF end marker.

- The entry size is read from the first entry's allocated-size field (1024 or 4096).
- Fixups are applied to a private copy of each entry (never to the source); a sector whose last
  two bytes do not match the update sequence number is a `fixup_mismatch` error and the entry's
  attributes are still read from the copy, with the error attached.
- Listed attributes: every attribute header; `$STANDARD_INFORMATION` and `$FILE_NAME` times
  (each kept separately, raw FILETIME, basis `windows_filetime_utc`), `$FILE_NAME` parent
  reference, namespace and name, `$DATA` sizes and residency. Resident data is withheld (byte
  count and digest); non-resident data runs are not followed (the volume is not part of the
  export).
- States are what the entry header says: `in_use`, `not_in_use` (flag clear: not "deleted"),
  `bad_signature` (`BAAD`), `unknown_signature`. All-zero entries are counted, not listed.
"""

from __future__ import annotations

from ..schemas.exported_artifacts import RawField, TimeField
from .exported_common import Budget, Parsed, digest16, filetime_field, raw_field

MFT_PARSE_VERSION = "mft-parse-1"
MFT_MAGIC = b"FILE"
ATTRIBUTE_TYPES = {
    0x10: "$STANDARD_INFORMATION",
    0x20: "$ATTRIBUTE_LIST",
    0x30: "$FILE_NAME",
    0x40: "$OBJECT_ID",
    0x50: "$SECURITY_DESCRIPTOR",
    0x60: "$VOLUME_NAME",
    0x70: "$VOLUME_INFORMATION",
    0x80: "$DATA",
    0x90: "$INDEX_ROOT",
    0xA0: "$INDEX_ALLOCATION",
    0xB0: "$BITMAP",
    0xC0: "$REPARSE_POINT",
    0xD0: "$EA_INFORMATION",
    0xE0: "$EA",
    0x100: "$LOGGED_UTILITY_STREAM",
}
NAMESPACES = {0: "POSIX", 1: "Win32", 2: "DOS", 3: "Win32 & DOS"}
_TIMES = ("created", "modified", "entry_modified", "accessed")
_ENTRY_SIZES = (1024, 4096)


def is_mft(data: bytes) -> bool:
    return data.startswith(MFT_MAGIC)


def _u(b: bytes | bytearray, o: int, n: int) -> int:
    return int.from_bytes(b[o : o + n], "little")


def _ref(v: int) -> str:
    return f"{v & 0xFFFFFFFFFFFF}-{v >> 48}"


def entry_size(data: bytes) -> int:
    size = _u(data, 28, 4) if len(data) >= 32 else 0
    return size if size in _ENTRY_SIZES else 1024


def fixed_entry(
    data: bytes, off: int, size: int
) -> tuple[bytearray, list[tuple[str, str, int, int]]]:
    """A copy of one entry with its fixups applied, and the problems found (code, message,
    absolute offset, length)."""
    rec = bytearray(data[off : off + size])
    issues: list[tuple[str, str, int, int]] = []
    usa, count = _u(rec, 4, 2), _u(rec, 6, 2)
    if count < 2 or usa < 8 or usa + 2 * count > size or size % (count - 1):
        issues.append(
            ("fixup_invalid", "The update sequence array is outside the entry.", off + 4, 4)
        )
        return rec, issues
    stride = size // (count - 1)
    usn = bytes(rec[usa : usa + 2])
    for k in range(1, count):
        pos = k * stride - 2
        if bytes(rec[pos : pos + 2]) != usn:
            issues.append(
                (
                    "fixup_mismatch",
                    f"Sector {k} does not end with the update sequence number.",
                    off + pos,
                    2,
                )
            )
        rec[pos : pos + 2] = rec[usa + 2 * k : usa + 2 * k + 2]
    return rec, issues


def _ft(name: str, rec: bytearray, at: int, base: int) -> TimeField:
    t = filetime_field(name, bytes(rec[at : at + 8]), 0)
    return t.model_copy(update={"offset": base + at})


class _Mft:
    def __init__(self, data: bytes, out: Parsed) -> None:
        self.d = data
        self.out = out

    def run(self) -> None:
        d, out = self.d, self.out
        size = entry_size(d)
        out.header.append(RawField(name="entry_size", offset=28, length=4, value=size))
        n, rest = divmod(len(d), size)
        out.header.append(RawField(name="entry_count", offset=0, length=len(d) - rest, value=n))
        if rest:
            out.error(
                "trailing_bytes",
                "The file does not end on an entry boundary; the tail is not read.",
                n * size,
                rest,
            )
        zero = 0
        try:
            for i in range(n):
                out.step()
                off = i * size
                if not any(d[off : off + size]):
                    zero += 1
                    continue
                self.entry(i, off, size)
        except Budget:
            out.budget_exhausted = True
            out.error("budget_exhausted", "The parse stopped at its work budget.", 0)
        out.header.append(RawField(name="all_zero_entries", offset=0, length=0, value=zero))

    def entry(self, i: int, off: int, size: int) -> None:
        d, out = self.d, self.out
        sig = d[off : off + 4]
        if sig != MFT_MAGIC:
            state = "bad_signature" if sig == b"BAAD" else "unknown_signature"
            idx = out.add(
                path=f"#{i}",
                kind="entry",
                type_name=sig.decode("latin-1"),
                offset=off,
                length=size,
                value_kind="none",
                state=state,
                fields=(raw_field("signature", d, off, 4, sig.hex()),),
            )
            if state == "unknown_signature":
                out.error(
                    "unknown_signature", "The entry does not start with FILE or BAAD.", off, 4, idx
                )
            return
        rec, issues = fixed_entry(d, off, size)
        flags = _u(rec, 22, 2)
        first, used, alloc = _u(rec, 20, 2), _u(rec, 24, 4), _u(rec, 28, 4)
        fields = [
            raw_field("signature", d, off, 4, "FILE"),
            raw_field("update_sequence_offset", d, off + 4, 2, _u(rec, 4, 2)),
            raw_field("update_sequence_count", d, off + 6, 2, _u(rec, 6, 2)),
            raw_field("logfile_sequence_number", d, off + 8, 8, _u(rec, 8, 8)),
            raw_field("sequence", d, off + 16, 2, _u(rec, 16, 2)),
            raw_field("link_count", d, off + 18, 2, _u(rec, 18, 2)),
            raw_field("first_attribute_offset", d, off + 20, 2, first),
            raw_field("flags", d, off + 22, 2, flags),
            raw_field("used_size", d, off + 24, 4, used),
            raw_field("allocated_size", d, off + 28, 4, alloc),
            RawField(
                name="base_record",
                offset=off + 32,
                length=8,
                value=_ref(_u(rec, 32, 8)),
                raw_hex=d[off + 32 : off + 40].hex(),
            ),
        ]
        if first >= 48:
            fields.append(raw_field("entry_number", d, off + 44, 4, _u(rec, 44, 4)))
        kind_word = "directory" if flags & 0x2 else "file"
        idx = out.add(
            path=f"#{i}",
            kind="entry",
            type_name=f"FILE ({kind_word})",
            offset=off,
            length=size,
            value_kind="container",
            n_children=0,
            state="in_use" if flags & 0x1 else "not_in_use",
            fields=tuple(fields),
        )
        for code, msg, at, ln in issues:
            out.error(code, msg, at, ln, idx)
        if first >= 48 and _u(rec, 44, 4) != i:
            out.error(
                "entry_number_mismatch",
                f"The entry stores number {_u(rec, 44, 4)} at position {i}.",
                off + 44,
                4,
                idx,
            )
        if any(c == "fixup_invalid" for c, *_ in issues):
            return
        if used > size or first >= size or first < 24:
            out.error(
                "header_invalid",
                "The used size or first attribute offset is outside the entry.",
                off + 20,
                8,
                idx,
            )
            return
        count, names = self.attributes(rec, off, first, used, i, idx)
        e = out.entries[idx] if idx < len(out.entries) else None
        if e is not None:
            extra = (
                (RawField(name="name", offset=e.offset, length=0, value=names[0]),) if names else ()
            )
            out.entries[idx] = e.model_copy(
                update={"n_children": count, "fields": e.fields + extra}
            )

    def attributes(
        self, rec: bytearray, off: int, first: int, used: int, i: int, idx: int
    ) -> tuple[int, list[str]]:
        """Walk the attributes of one entry: (count read, its non-DOS file names)."""
        out = self.out
        a, count = first, 0
        names: list[str] = []
        seen: dict[int, int] = {}
        while a + 8 <= used:
            out.step()
            atype = _u(rec, a, 4)
            if atype == 0xFFFFFFFF:
                return count, names
            alen = _u(rec, a + 4, 4)
            if alen < 24 or alen % 8 or a + alen > used:
                msg = "An attribute's length is outside the entry; the rest is not read."
                out.error("attribute_length", msg, off + a + 4, 4, idx)
                return count, names
            nth = seen.get(atype, 0)
            seen[atype] = nth + 1
            name = self.attribute(rec, off, a, alen, atype, nth, i, idx)
            if name:
                names.append(name)
            count += 1
            a += alen
        msg = "The attributes end without the 0xFFFFFFFF marker."
        out.error("end_marker_missing", msg, off + a, 4, idx)
        return count, names

    def attribute(
        self, rec: bytearray, off: int, a: int, alen: int, atype: int, nth: int, i: int, parent: int
    ) -> str | None:
        out = self.out
        tname = ATTRIBUTE_TYPES.get(atype, f"0x{atype:X}")
        nonres = rec[a + 8]
        nlen, noff = rec[a + 9], _u(rec, a + 10, 2)
        aname = (
            bytes(rec[a + noff : a + noff + 2 * nlen]).decode("utf-16-le", "replace")
            if nlen
            else ""
        )
        base = off + a
        fields: list[RawField] = [
            RawField(
                name="type", offset=base, length=4, value=atype, raw_hex=bytes(rec[a : a + 4]).hex()
            ),
            RawField(name="length", offset=base + 4, length=4, value=alen),
            RawField(name="non_resident", offset=base + 8, length=1, value=bool(nonres)),
            RawField(name="attribute_id", offset=base + 14, length=2, value=_u(rec, a + 14, 2)),
        ]
        if aname:
            fields.append(
                RawField(name="attribute_name", offset=base + noff, length=2 * nlen, value=aname)
            )
        path = f"#{i}/{tname}[{nth}]" + (f":{aname}" if aname else "")
        common = dict(
            parent=parent, path=path, kind="attribute", type_name=tname, offset=base, length=alen
        )
        if nonres:
            real = _u(rec, a + 48, 8)
            fields += [
                RawField(
                    name="allocated_size", offset=base + 40, length=8, value=_u(rec, a + 40, 8)
                ),
                RawField(name="real_size", offset=base + 48, length=8, value=real),
                RawField(
                    name="initialized_size", offset=base + 56, length=8, value=_u(rec, a + 56, 8)
                ),
                RawField(
                    name="data_runs_offset", offset=base + 32, length=2, value=_u(rec, a + 32, 2)
                ),
            ]
            out.add(**common, value_kind="none", state="non_resident", fields=tuple(fields))
            return None
        csize, coff = _u(rec, a + 16, 4), _u(rec, a + 20, 2)
        c = a + coff
        if coff < 24 or c + csize > a + alen:
            idx = out.add(**common, value_kind="none", fields=tuple(fields))
            out.error(
                "content_outside",
                "The resident content lies outside its attribute.",
                base + 16,
                6,
                idx,
            )
            return None
        fields.append(RawField(name="content_size", offset=base + 16, length=4, value=csize))
        cb = off + c
        if atype == 0x10 and csize >= 36:
            times = tuple(_ft(n, rec, c + 8 * k, off) for k, n in enumerate(_TIMES))
            fields.append(
                RawField(
                    name="file_attributes",
                    offset=cb + 32,
                    length=4,
                    value=_u(rec, c + 32, 4),
                    raw_hex=bytes(rec[c + 32 : c + 36]).hex(),
                )
            )
            out.add(
                **common,
                data_offset=cb,
                data_length=csize,
                value_kind="none",
                times=times,
                fields=tuple(fields),
            )
            return None
        if atype == 0x30 and csize >= 66:
            ln, ns = rec[c + 64], rec[c + 65]
            if 66 + 2 * ln > csize:
                idx = out.add(**common, value_kind="none", fields=tuple(fields))
                out.error(
                    "name_truncated", "The file name runs past its attribute.", cb + 64, 2, idx
                )
                return None
            fname = bytes(rec[c + 66 : c + 66 + 2 * ln]).decode("utf-16-le", "replace")
            times = tuple(_ft(n, rec, c + 8 + 8 * k, off) for k, n in enumerate(_TIMES))
            fields += [
                RawField(
                    name="parent",
                    offset=cb,
                    length=8,
                    value=_ref(_u(rec, c, 8)),
                    raw_hex=bytes(rec[c : c + 8]).hex(),
                ),
                RawField(name="allocated_size", offset=cb + 40, length=8, value=_u(rec, c + 40, 8)),
                RawField(name="real_size", offset=cb + 48, length=8, value=_u(rec, c + 48, 8)),
                RawField(
                    name="file_attributes", offset=cb + 56, length=4, value=_u(rec, c + 56, 4)
                ),
                RawField(
                    name="namespace", offset=cb + 65, length=1, value=NAMESPACES.get(ns, str(ns))
                ),
                RawField(name="name", offset=cb + 66, length=2 * ln, value=fname),
            ]
            out.add(
                **common,
                data_offset=cb,
                data_length=csize,
                value_kind="none",
                times=times,
                fields=tuple(fields),
            )
            return fname if ns != 2 else None
        content = bytes(rec[c : c + csize])
        idx = out.add(
            **common,
            data_offset=cb,
            data_length=csize,
            value_kind="bytes",
            value_bytes=csize,
            value_digest=digest16(content),
            state="resident",
            fields=tuple(fields),
        )
        out.keep(idx, content.hex(), "bytes", "resident content in hex, fixups applied")
        return None


def parse_mft(data: bytes) -> Parsed:
    out = Parsed("ntfs_mft", "mft_parse", MFT_PARSE_VERSION)
    _Mft(data, out).run()
    return out
