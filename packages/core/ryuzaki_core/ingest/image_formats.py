"""Header readers for JPEG, WebP, TIFF and HEIC exhibits (FF02), stdlib only, no pixel decoded.

Each format is an explicit importer profile. `sniff(data)` names the format from magic bytes
only (never the file name). `read_header(fmt, data)` walks the container with every length,
offset and count bounded and returns the stored pixel grid, the orientation the file declares,
the page list (TIFF), the codec as the container names it and the EXIF TIFF structure, which
`image_metadata.read_exif` reads (the same capture time, location and orientation reader as PNG).

- **JPEG**: markers from SOI to the first SOS. The first SOFn gives the grid and the coding
  process (baseline, extended, progressive, lossless, arithmetic, hierarchical); the first
  `APP1 Exif` segment is the EXIF.
- **WebP**: the RIFF chunks. `VP8 ` (lossy) and `VP8L` (lossless) give the grid; `VP8X` gives
  the canvas, the animation flag and the `EXIF` chunk.
- **TIFF**: classic TIFF in either byte order (BigTIFF is refused with its own code). The IFD
  chain is walked, at most `TIFF_MAX_PAGES` pages, with loop detection; each page keeps its
  grid, compression and whether it is a reduced-resolution copy (NewSubfileType bit 0). The
  file is its own EXIF structure.
- **HEIC**: the ISOBMFF `ftyp` brand and the `meta` box: the primary item (`pitm`), its type
  (`iinf`), its `ispe` grid and `irot`/`imir` transforms (`iprp`/`ipma`), and the `Exif` item's
  bytes through `iloc` (construction method 0 only). The HEIF transforms are the orientation
  (MIAF: they are applied by a reader); an EXIF Orientation tag in a HEIC is informational.

Errors carry fixed codes; nothing read here is logged or put in an error.
"""

from __future__ import annotations

import struct
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray

ImageFormat = Literal["jpeg", "webp", "tiff", "heic"]
OrientationSource = Literal["exif", "heif_transform"]
HeaderErrorCode = Literal["corrupt", "format_unsupported", "bigtiff_unsupported", "too_many_pages"]

TIFF_MAX_PAGES = 256
JPEG_MAX_SEGMENTS = 4096
EXIF_MAX_BYTES = 256 * 1024
BOX_MAX_DEPTH = 6
MAX_SIDE = (1 << 31) - 1

_HEIC_BRANDS = frozenset({b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1"})
_JPEG_SOF = {
    0xC0: "baseline_dct",
    0xC1: "extended_dct",
    0xC2: "progressive_dct",
    0xC3: "lossless",
    0xC5: "hierarchical_dct",
    0xC6: "hierarchical_progressive_dct",
    0xC7: "hierarchical_lossless",
    0xC9: "extended_dct_arithmetic",
    0xCA: "progressive_dct_arithmetic",
    0xCB: "lossless_arithmetic",
    0xCD: "hierarchical_dct_arithmetic",
    0xCE: "hierarchical_progressive_arithmetic",
    0xCF: "hierarchical_lossless_arithmetic",
}
_TIFF_COMPRESSION = {
    1: "none",
    2: "ccitt_rle",
    3: "ccitt_g3",
    4: "ccitt_g4",
    5: "lzw",
    6: "old_jpeg",
    7: "jpeg",
    8: "deflate",
    32773: "packbits",
    32946: "deflate",
    34925: "lzma",
    50000: "zstd",
    50001: "webp",
}


class ImageHeaderError(ValueError):
    """The header can't be read. `code` is fixed text."""

    def __init__(self, code: HeaderErrorCode) -> None:
        super().__init__(code)
        self.code: HeaderErrorCode = code


@dataclass(frozen=True)
class PageHeader:
    width: int
    height: int
    codec: str
    reduced_resolution: bool = False


@dataclass(frozen=True)
class ImageHeader:
    format: ImageFormat
    pages: tuple[PageHeader, ...]
    """At least one. Page 0 is the image every format has; only TIFF has more."""
    exif: bytes | None = None
    """The EXIF TIFF structure, read by `image_metadata.read_exif`."""
    animated: bool = False
    heif_orientation: int | None = None
    """HEIC only: the `irot`/`imir` transform as an EXIF orientation value (1 = none)."""

    @property
    def width(self) -> int:
        return self.pages[0].width

    @property
    def height(self) -> int:
        return self.pages[0].height

    @property
    def codec(self) -> str:
        return self.pages[0].codec


def _bad() -> ImageHeaderError:
    return ImageHeaderError("corrupt")


def _grid(w: int, h: int) -> None:
    if not (0 < w <= MAX_SIDE and 0 < h <= MAX_SIDE):
        raise _bad()


def sniff(data: bytes) -> ImageFormat | None:
    """The format from its magic bytes, or None."""
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:4] in (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"):
        return "tiff"
    if len(data) >= 12 and data[4:8] == b"ftyp":
        (size,) = struct.unpack(">I", data[:4])
        brands = [data[8:12]] + [data[i : i + 4] for i in range(16, min(size, len(data), 64), 4)]
        # An AVIF also lists `mif1`; it is not a HEIC and gets no image profile here.
        if any(b in _HEIC_BRANDS for b in brands) and not {b"avif", b"avis"} & set(brands):
            return "heic"
    return None


def read_header(fmt: ImageFormat, data: bytes) -> ImageHeader:
    try:
        if fmt == "jpeg":
            return _jpeg(data)
        if fmt == "webp":
            return _webp(data)
        if fmt == "tiff":
            return _tiff(data)
        return _heic(data)
    except (struct.error, IndexError):
        raise _bad() from None


# -- JPEG -------------------------------------------------------------------------------------


def _jpeg(data: bytes) -> ImageHeader:
    if not data.startswith(b"\xff\xd8"):
        raise ImageHeaderError("format_unsupported")
    at, exif, page = 2, None, None
    for _ in range(JPEG_MAX_SEGMENTS):
        while at < len(data) and data[at] == 0xFF and at + 1 < len(data) and data[at + 1] == 0xFF:
            at += 1  # fill bytes
        if at + 4 > len(data) or data[at] != 0xFF:
            raise _bad()
        marker = data[at + 1]
        if marker == 0xD9 or (0xD0 <= marker <= 0xD7) or marker == 0x01:
            raise _bad()  # EOI or a standalone marker before any scan
        (n,) = struct.unpack(">H", data[at + 2 : at + 4])
        body = data[at + 4 : at + 2 + n]
        if n < 2 or len(body) != n - 2:
            raise _bad()
        if marker == 0xE1 and exif is None and body.startswith(b"Exif\x00\x00"):
            exif = body[6 : 6 + EXIF_MAX_BYTES]
        elif marker in _JPEG_SOF and page is None:
            if len(body) < 6:
                raise _bad()
            h, w = struct.unpack(">HH", body[1:5])
            _grid(w, h)  # h == 0 (DNL-defined height) is refused: no grid before the scan
            page = PageHeader(w, h, _JPEG_SOF[marker])
        elif marker == 0xDA:
            if page is None:
                raise _bad()
            return ImageHeader("jpeg", (page,), exif)
        at += 2 + n
    raise _bad()


# -- WebP -------------------------------------------------------------------------------------


@dataclass
class _WebpRead:
    exif: bytes | None = None
    page: PageHeader | None = None
    canvas: tuple[int, int] | None = None
    animated: bool = False


def _webp_chunk(r: _WebpRead, kind: bytes, body: bytes) -> None:
    n = len(body)
    if kind == b"VP8X":
        if n < 10:
            raise _bad()
        r.animated = r.animated or bool(body[0] & 0x02)
        r.canvas = (
            1 + int.from_bytes(body[4:7], "little"),
            1 + int.from_bytes(body[7:10], "little"),
        )
    elif kind == b"VP8 " and r.page is None:
        if n < 10 or body[3:6] != b"\x9d\x01\x2a":
            raise _bad()
        w, h = struct.unpack("<HH", body[6:10])
        r.page = PageHeader(w & 0x3FFF, h & 0x3FFF, "vp8")
    elif kind == b"VP8L" and r.page is None:
        if n < 5 or body[0] != 0x2F:
            raise _bad()
        bits = int.from_bytes(body[1:5], "little")
        r.page = PageHeader((bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1, "vp8l")
    elif kind == b"EXIF" and r.exif is None:
        exif = body[:EXIF_MAX_BYTES]
        r.exif = exif[6:] if exif.startswith(b"Exif\x00\x00") else exif
    elif kind == b"ANMF":
        r.animated = True


def _webp(data: bytes) -> ImageHeader:
    (riff_size,) = struct.unpack("<I", data[4:8])
    end = min(len(data), 8 + riff_size)
    if riff_size < 4 or 8 + riff_size > len(data) + 1:
        raise _bad()  # truncated (a single pad byte short is tolerated)
    r, at = _WebpRead(), 12
    while at + 8 <= end:
        (n,) = struct.unpack("<I", data[at + 4 : at + 8])
        body = data[at + 8 : at + 8 + n]
        if len(body) != n:
            raise _bad()
        _webp_chunk(r, data[at : at + 4], body)
        at += 8 + n + (n & 1)
    if r.canvas is not None:
        _grid(*r.canvas)
        codec = r.page.codec if r.page is not None else ("animation" if r.animated else "")
        if not codec:
            raise _bad()
        return ImageHeader("webp", (PageHeader(*r.canvas, codec),), r.exif, r.animated)
    if r.page is None:
        raise _bad()
    _grid(r.page.width, r.page.height)
    return ImageHeader("webp", (r.page,), r.exif, r.animated)


# -- TIFF -------------------------------------------------------------------------------------


class _TiffIfds:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.e = "<" if data[:2] == b"II" else ">"

    def u16(self, at: int) -> int:
        return int(struct.unpack(self.e + "H", self.data[at : at + 2])[0])

    def u32(self, at: int) -> int:
        return int(struct.unpack(self.e + "I", self.data[at : at + 4])[0])

    def value(self, entry: int) -> int:
        typ, count = self.u16(entry + 2), self.u32(entry + 4)
        if count < 1:
            raise _bad()
        if typ == 3:
            return self.u16(entry + 8)
        if typ in (4, 13):
            return self.u32(entry + 8)
        raise _bad()

    def page(self, at: int) -> tuple[PageHeader, int]:
        """The page whose IFD starts at `at`, and the next IFD's offset (0: none)."""
        n = self.u16(at)
        if n == 0 or at + 2 + 12 * n + 4 > len(self.data):
            raise _bad()
        tags: dict[int, int] = {}
        for k in range(n):
            entry = at + 2 + 12 * k
            tag = self.u16(entry)
            if tag in (254, 256, 257, 259) and tag not in tags:
                tags[tag] = self.value(entry)
        if 256 not in tags or 257 not in tags:
            raise _bad()
        _grid(tags[256], tags[257])
        comp = tags.get(259, 1)
        codec = _TIFF_COMPRESSION.get(comp, f"compression_{comp}")
        found = PageHeader(tags[256], tags[257], codec, bool(tags.get(254, 0) & 1))
        return found, self.u32(at + 2 + 12 * n)


def _tiff(data: bytes) -> ImageHeader:
    if data[:4] in (b"II+\x00", b"MM\x00+"):
        raise ImageHeaderError("bigtiff_unsupported")
    t = _TiffIfds(data)
    pages: list[PageHeader] = []
    seen: set[int] = set()
    at = t.u32(4)
    while at:
        if at in seen or at < 8 or at + 2 > len(data):
            raise _bad()
        if len(pages) >= TIFF_MAX_PAGES:
            raise ImageHeaderError("too_many_pages")
        seen.add(at)
        found, at = t.page(at)
        pages.append(found)
    if not pages:
        raise _bad()
    return ImageHeader("tiff", tuple(pages), data)


# -- HEIC -------------------------------------------------------------------------------------


def _boxes(data: bytes, start: int, end: int) -> list[tuple[bytes, int, int]]:
    """(type, body start, body end) of each box in [start, end)."""
    out: list[tuple[bytes, int, int]] = []
    at = start
    while at + 8 <= end:
        (size,) = struct.unpack(">I", data[at : at + 4])
        kind = data[at + 4 : at + 8]
        head = 8
        if size == 1:
            (size,) = struct.unpack(">Q", data[at + 8 : at + 16])
            head = 16
        elif size == 0:
            size = end - at
        if size < head or at + size > end:
            raise _bad()
        out.append((kind, at + head, at + size))
        at += size
    if at != end:
        raise _bad()
    return out


def _child(boxes: list[tuple[bytes, int, int]], kind: bytes) -> tuple[int, int] | None:
    for k, s, e in boxes:
        if k == kind:
            return s, e
    return None


def _uint(data: bytes, at: int, size: int) -> int:
    if size == 0:
        return 0
    if at + size > len(data):
        raise _bad()
    return int.from_bytes(data[at : at + size], "big")


def _heic(data: bytes) -> ImageHeader:
    top = _boxes(data, 0, len(data))
    meta = _child(top, b"meta")
    if top[0][0] != b"ftyp" or meta is None:
        raise _bad()
    inner = _boxes(data, meta[0] + 4, meta[1])  # FullBox: version + flags
    pitm, iinf, iloc, iprp = (_child(inner, k) for k in (b"pitm", b"iinf", b"iloc", b"iprp"))
    if pitm is None or iinf is None or iprp is None:
        raise _bad()
    primary = _uint(data, pitm[0] + 4, 2 if data[pitm[0]] == 0 else 4)
    types = _item_types(data, iinf)
    props = _properties(data, iprp, primary)
    if "ispe" not in props:
        raise _bad()
    w, h = props["ispe"]
    _grid(w, h)
    orientation = _heif_orientation(props.get("irot", (0,))[0], props.get("imir"))
    exif_id = next((i for i, t in types.items() if t == b"Exif"), None)
    exif = None
    if exif_id is not None and iloc is not None:
        raw = _iloc_bytes(data, iloc, exif_id)
        if raw is not None and len(raw) >= 4:
            (skip,) = struct.unpack(">I", raw[:4])  # exif_tiff_header_offset
            exif = raw[4 + skip : 4 + skip + EXIF_MAX_BYTES] if 4 + skip <= len(raw) else None
    codec = {b"hvc1": "hevc", b"av01": "av1", b"grid": "hevc_grid", b"jpeg": "jpeg"}.get(
        types.get(primary, b""), "unknown"
    )
    return ImageHeader("heic", (PageHeader(w, h, codec),), exif, False, orientation)


def _item_types(data: bytes, iinf: tuple[int, int]) -> dict[int, bytes]:
    version = data[iinf[0]]
    count_size = 2 if version == 0 else 4
    out: dict[int, bytes] = {}
    for kind, s, _e in _boxes(data, iinf[0] + 4 + count_size, iinf[1]):
        if kind != b"infe":
            continue
        v = data[s]
        if v < 2:
            continue
        id_size = 2 if v == 2 else 4
        item = _uint(data, s + 4, id_size)
        at = s + 4 + id_size + 2  # item_protection_index
        out[item] = data[at : at + 4]
    return out


def _properties(data: bytes, iprp: tuple[int, int], primary: int) -> dict[str, tuple[int, ...]]:
    boxes = _boxes(data, *iprp)
    ipco, ipma = _child(boxes, b"ipco"), _child(boxes, b"ipma")
    if ipco is None or ipma is None:
        raise _bad()
    listed = _boxes(data, *ipco)
    version, flags = data[ipma[0]], _uint(data, ipma[0] + 1, 3)
    (n,) = struct.unpack(">I", data[ipma[0] + 4 : ipma[0] + 8])
    at, wanted = ipma[0] + 8, []
    for _ in range(min(n, 4096)):
        item = _uint(data, at, 2 if version < 1 else 4)
        at += 2 if version < 1 else 4
        k = data[at]
        at += 1
        for _ in range(k):
            wide = bool(flags & 1)
            raw = _uint(data, at, 2 if wide else 1)
            at += 2 if wide else 1
            index = raw & (0x7FFF if wide else 0x7F)
            if item == primary and index:
                wanted.append(index)
    out: dict[str, tuple[int, ...]] = {}
    for index in wanted:
        if index > len(listed):
            raise _bad()
        kind, s, _e = listed[index - 1]
        if kind == b"ispe":
            out["ispe"] = struct.unpack(">II", data[s + 4 : s + 12])
        elif kind == b"irot":
            out["irot"] = (data[s] & 0x3,)
        elif kind == b"imir":
            out["imir"] = (data[s] & 0x1,)
    return out


_SAMPLE = np.arange(6).reshape(2, 3)
EXIF_DISPLAY: dict[int, Callable[[NDArray[Any]], NDArray[Any]]] = {
    1: lambda a: a,
    2: np.fliplr,
    3: lambda a: np.rot90(a, 2),
    4: np.flipud,
    5: lambda a: a.T,
    6: lambda a: np.rot90(a, -1),
    7: lambda a: np.rot90(a, 2).T,
    8: lambda a: np.rot90(a, 1),
}
"""How each EXIF orientation turns the stored grid into the picture to show (TIFF 6.0 tag 274)."""


def _heif_orientation(rot: int, mirror: tuple[int, ...] | None) -> int:
    """The EXIF value showing the same picture as HEIF's `irot` (anticlockwise quarter turns)
    followed by `imir` (axis 0: a vertical axis, a left-right flip; 1: a horizontal axis), the
    order MIAF writes them in."""
    shown = np.rot90(_SAMPLE, rot)
    if mirror is not None:
        shown = np.fliplr(shown) if mirror[0] == 0 else np.flipud(shown)
    for value, turn in EXIF_DISPLAY.items():
        out = turn(_SAMPLE)
        if out.shape == shown.shape and bool((out == shown).all()):
            return value
    raise _bad()  # pragma: no cover - the eight cover every rotation and mirror


def _iloc_bytes(data: bytes, iloc: tuple[int, int], item: int) -> bytes | None:
    s = iloc[0]
    version = data[s]
    sizes = data[s + 4]
    off_size, len_size = sizes >> 4, sizes & 0xF
    sizes2 = data[s + 5]
    base_size, idx_size = sizes2 >> 4, (sizes2 & 0xF if version in (1, 2) else 0)
    at = s + 6
    count = _uint(data, at, 2 if version < 2 else 4)
    at += 2 if version < 2 else 4
    for _ in range(min(count, 4096)):
        iid = _uint(data, at, 2 if version < 2 else 4)
        at += 2 if version < 2 else 4
        method = 0
        if version in (1, 2):
            method = _uint(data, at, 2) & 0xF
            at += 2
        at += 2  # data_reference_index
        base = _uint(data, at, base_size)
        at += base_size
        extents = _uint(data, at, 2)
        at += 2
        parts = []
        for _ in range(extents):
            at += idx_size
            off = _uint(data, at, off_size)
            at += off_size
            ln = _uint(data, at, len_size)
            at += len_size
            parts.append((base + off, ln))
        if iid == item:
            if method != 0 or not parts:
                return None
            out = b""
            for off, ln in parts:
                if ln == 0 or off + ln > len(data) or len(out) + ln > EXIF_MAX_BYTES + 64:
                    return None
                out += data[off : off + ln]
            return out
    return None
