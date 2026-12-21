"""Read-only MP4 (ISO-BMFF) box parser and per-stream timing map (BT02, experimental).

Pure Python, standard library only. No frame is decoded: only the container's boxes are read.
The meaning of every output field is in `schemas/video_timing.py`; reason codes are listed
in `docs/notes/BT02.md`.

Reading, per track (stream index = position among the `trak` boxes of `moov`):
- time base: `1/timescale` from `mdhd` (versions 0 and 1);
- decode times from `stts`; composition offsets from `ctts` (version 0 read as written,
  unsigned per the specification, version 1 signed); a version-0 offset of 2^31 or more is
  read as negative (as FFmpeg does) and the map is marked ambiguous;
- the edit list (`edts/elst`, versions 0 and 1): empty edits move presentation later; a media
  edit presents the frames whose display interval meets its media range, a frame that starts
  before the range is shown from the edit's start (`clipped`); only rate 1 is supported;
- sync samples (`stss`; none = every sample is a sync sample), sample sizes (`stsz`) and
  positions (`stsc` with `stco`/`co64`) for a digest of each coded sample's bytes.

All arithmetic on times is exact (`fractions.Fraction` and integers). A presentation time that
is not an integer number of time-base units is not rounded: its PTS is withheld and the map is
ambiguous (`edit_not_representable`).
"""

from __future__ import annotations

import hashlib
import struct
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any

from ..schemas.video_timing import (
    FRAMES_MAX,
    GAP_FACTOR,
    LIST_MAX,
    DurationCount,
    EditEntry,
    MapStatus,
    StreamTiming,
    TimingFrame,
    TimingGap,
    TimingReason,
)

MP4_TIMING_VERSION = "2"
"""2: a track whose sample tables can't place every coded sample inside the file is
`unavailable` (`track_tables_malformed`), not a map whose digests are missing."""
MAX_SAMPLES = 1_000_000
MAX_BOXES = 200_000
MAX_DEPTH = 12

_UNAVAILABLE: frozenset[str] = frozenset(
    {
        "not_video_track",
        "timescale_zero",
        "stts_missing",
        "no_samples",
        "sample_count_mismatch",
        "ctts_count_mismatch",
        "unsupported_box_version",
        "edit_rate_unsupported",
        "too_many_samples",
        "track_tables_malformed",
        "fragmented_unsupported",
    }
)
_CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts"}
_TOP_LEVEL_START = {b"ftyp", b"moov", b"mdat", b"free", b"skip", b"wide", b"pdin"}


class Mp4Error(ValueError):
    """The file is not a readable MP4 container. `code` and the message are fixed text."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class _TrackError(Exception):
    def __init__(self, reason: TimingReason) -> None:
        super().__init__(reason)
        self.reason: TimingReason = reason


# -- boxes ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Box:
    type: bytes
    body: int
    """Offset of the first byte after the header."""
    end: int


class _Counter:
    def __init__(self) -> None:
        self.n = 0

    def tick(self) -> None:
        self.n += 1
        if self.n > MAX_BOXES:
            raise Mp4Error("unusable_content", "The container has too many boxes.")


def iter_boxes(data: bytes, start: int, end: int, count: _Counter | None = None) -> Iterator[Box]:
    """The boxes between `start` and `end`. A size that leaves the parent is an error."""
    pos = start
    while pos < end:
        if count is not None:
            count.tick()
        if end - pos < 8:
            raise Mp4Error("unusable_content", "A box header is cut short.")
        size, typ = struct.unpack_from(">I4s", data, pos)
        header = 8
        if size == 1:
            if end - pos < 16:
                raise Mp4Error("unusable_content", "A box header is cut short.")
            (size,) = struct.unpack_from(">Q", data, pos + 8)
            header = 16
        elif size == 0:
            size = end - pos
        if typ == b"uuid":
            header += 16
        if size < header or pos + size > end:
            raise Mp4Error("unusable_content", "A box size does not fit its container.")
        yield Box(typ, pos + header, pos + size)
        pos += size


def _children(data: bytes, box: Box, count: _Counter) -> list[Box]:
    return list(iter_boxes(data, box.body, box.end, count))


def _first(boxes: list[Box], typ: bytes) -> Box | None:
    return next((b for b in boxes if b.type == typ), None)


def _fourcc(raw: bytes) -> str:
    """A four-character code as ASCII letters, digits and spaces only (else '?')."""
    return "".join(chr(c) if 32 <= c < 127 and (chr(c).isalnum() or c == 32) else "?" for c in raw)


# -- track tables -----------------------------------------------------------------------------


@dataclass
class TrackTables:
    """One `trak` as read. `reasons` holds table problems found while reading it."""

    stream_index: int
    track_id: int | None = None
    handler: str = "????"
    codec: str | None = None
    width: int | None = None
    height: int | None = None
    timescale: int | None = None
    stts: list[tuple[int, int]] | None = None
    ctts_version: int | None = None
    ctts: list[tuple[int, int]] | None = None
    cslg: bool = False
    stss: list[int] | None = None
    sizes: list[int] | None = None
    sample_count: int | None = None
    stsc: list[tuple[int, int]] | None = None
    chunk_offsets: list[int] | None = None
    edits: list[EditEntry] | None = None
    reasons: list[TimingReason] = field(default_factory=list)


@dataclass(frozen=True)
class Mp4Container:
    major_brand: str | None
    movie_timescale: int | None
    fragmented: bool
    tracks: tuple[TrackTables, ...]


def _full(data: bytes, box: Box, versions: tuple[int, ...] = (0, 1)) -> tuple[int, int]:
    """(version, offset after version and flags) of a full box."""
    if box.end - box.body < 4:
        raise _TrackError("track_tables_malformed")
    version = data[box.body]
    if version not in versions:
        raise _TrackError("unsupported_box_version")
    return version, box.body + 4


def _entries(
    data: bytes, box: Box, fmt: str, versions: tuple[int, ...] = (0,)
) -> list[tuple[int, ...]]:
    """A full box holding `entry_count` then that many fixed-size entries."""
    _, pos = _full(data, box, versions)
    if box.end - pos < 4:
        raise _TrackError("track_tables_malformed")
    (n,) = struct.unpack_from(">I", data, pos)
    pos += 4
    size = struct.calcsize(fmt)
    if n > MAX_SAMPLES:
        raise _TrackError("too_many_samples")
    if pos + n * size > box.end:
        raise _TrackError("track_tables_malformed")
    return [struct.unpack_from(fmt, data, pos + i * size) for i in range(n)]


def _read_track(data: bytes, trak: Box, index: int, count: _Counter) -> TrackTables:
    t = TrackTables(stream_index=index)
    try:
        _read_track_tables(data, trak, t, count)
    except _TrackError as e:
        t.reasons.append(e.reason)
    return t


def _need(ok: bool) -> None:
    if not ok:
        raise _TrackError("track_tables_malformed")


def _u32_after_times(data: bytes, box: Box) -> int:
    """The 32-bit field after creation and modification times (tkhd track id, mdhd scale)."""
    version, pos = _full(data, box)
    off = pos + (16 if version == 1 else 8)
    _need(off + 4 <= box.end)
    value: int = struct.unpack_from(">I", data, off)[0]
    return value


def _read_edits(data: bytes, elst: Box) -> list[EditEntry]:
    version, _ = _full(data, elst)
    fmt = ">QqhH" if version == 1 else ">IihH"
    return [
        EditEntry(segment_duration=d, media_time=m, rate_integer=ri, rate_fraction=rf)
        for d, m, ri, rf in _entries(data, elst, fmt, (0, 1))
    ]


def _read_stsd(data: bytes, stsd: Box, t: TrackTables) -> None:
    _, pos = _full(data, stsd, (0,))
    if pos + 12 > stsd.end:
        return
    t.codec = _fourcc(data[pos + 8 : pos + 12])
    entry = pos + 4
    if t.handler == "vide" and entry + 36 <= stsd.end:
        t.width, t.height = struct.unpack_from(">HH", data, entry + 32)


def _read_stsz(data: bytes, stsz: Box, t: TrackTables) -> None:
    _, pos = _full(data, stsz, (0,))
    _need(pos + 8 <= stsz.end)
    fixed, n = struct.unpack_from(">II", data, pos)
    if n > MAX_SAMPLES:
        raise _TrackError("too_many_samples")
    t.sample_count = n
    if fixed:
        t.sizes = [fixed] * n
        return
    _need(pos + 8 + 4 * n <= stsz.end)
    t.sizes = list(struct.unpack_from(f">{n}I", data, pos + 8))


def _read_ctts(data: bytes, ctts: Box, t: TrackTables) -> None:
    version, _ = _full(data, ctts)
    t.ctts_version = version
    fmt = ">II" if version == 0 else ">Ii"
    t.ctts = [(c, o) for c, o in _entries(data, ctts, fmt, (0, 1))]


def _read_sample_tables(data: bytes, sk: list[Box], t: TrackTables) -> None:
    t.cslg = any(b.type == b"cslg" for b in sk)
    if (stsd := _first(sk, b"stsd")) is not None:
        _read_stsd(data, stsd, t)
    if (stts := _first(sk, b"stts")) is not None:
        t.stts = [(c, d) for c, d in _entries(data, stts, ">II")]
    if (ctts := _first(sk, b"ctts")) is not None:
        _read_ctts(data, ctts, t)
    if (stss := _first(sk, b"stss")) is not None:
        t.stss = [n for (n,) in _entries(data, stss, ">I")]
    if (stsz := _first(sk, b"stsz")) is not None:
        _read_stsz(data, stsz, t)
    if (stsc := _first(sk, b"stsc")) is not None:
        t.stsc = [(first, per) for first, per, _ in _entries(data, stsc, ">III")]
    if (stco := _first(sk, b"stco")) is not None:
        t.chunk_offsets = [o for (o,) in _entries(data, stco, ">I")]
    elif (co64 := _first(sk, b"co64")) is not None:
        t.chunk_offsets = [o for (o,) in _entries(data, co64, ">Q")]


def _read_track_tables(data: bytes, trak: Box, t: TrackTables, count: _Counter) -> None:
    kids = _children(data, trak, count)
    if (tkhd := _first(kids, b"tkhd")) is not None:
        t.track_id = _u32_after_times(data, tkhd)
    edts = _first(kids, b"edts")
    elst = _first(_children(data, edts, count), b"elst") if edts is not None else None
    if elst is not None:
        t.edits = _read_edits(data, elst)
    mdia = _first(kids, b"mdia")
    _need(mdia is not None)
    assert mdia is not None
    mk = _children(data, mdia, count)
    if (hdlr := _first(mk, b"hdlr")) is not None:
        _, pos = _full(data, hdlr, (0,))
        _need(pos + 8 <= hdlr.end)
        t.handler = _fourcc(data[pos + 4 : pos + 8])
    mdhd = _first(mk, b"mdhd")
    _need(mdhd is not None)
    assert mdhd is not None
    t.timescale = _u32_after_times(data, mdhd)
    minf = _first(mk, b"minf")
    stbl = _first(_children(data, minf, count), b"stbl") if minf is not None else None
    _need(stbl is not None)
    assert stbl is not None
    _read_sample_tables(data, _children(data, stbl, count), t)


def parse_container(data: bytes) -> Mp4Container:
    """The container's top-level facts and every track's tables. Mp4Error when the file is
    not an MP4 container this reader can walk (no `moov`, a box that leaves its parent)."""
    count = _Counter()
    top = list(iter_boxes(data, 0, len(data), count))
    if not top or top[0].type not in _TOP_LEVEL_START:
        raise Mp4Error("unusable_content", "The file does not start with an MP4 box.")
    ftyp = _first(top, b"ftyp")
    brand = _fourcc(data[ftyp.body : ftyp.body + 4]) if ftyp and ftyp.end - ftyp.body >= 4 else None
    moov = _first(top, b"moov")
    if moov is None:
        raise Mp4Error("unusable_content", "The file has no movie box (moov).")
    mk = _children(data, moov, count)
    fragmented = any(b.type == b"moof" for b in top) or any(b.type == b"mvex" for b in mk)
    movie_ts: int | None = None
    mvhd = _first(mk, b"mvhd")
    if mvhd is not None and mvhd.end - mvhd.body >= 4 and data[mvhd.body] in (0, 1):
        off = mvhd.body + 4 + (16 if data[mvhd.body] == 1 else 8)
        if off + 4 <= mvhd.end:
            (movie_ts,) = struct.unpack_from(">I", data, off)
    traks = [b for b in mk if b.type == b"trak"]
    if len(traks) > 100:
        raise Mp4Error("unusable_content", "The file has too many tracks.")
    tracks = tuple(_read_track(data, b, i, count) for i, b in enumerate(traks))
    return Mp4Container(brand, movie_ts, fragmented, tracks)


def is_mp4_video(data: bytes) -> bool:
    """True when the bytes are an MP4 container with at least one video track."""
    if len(data) < 8 or data[4:8] not in _TOP_LEVEL_START:
        return False
    try:
        c = parse_container(data)
    except Mp4Error:
        return False
    return any(t.handler == "vide" for t in c.tracks)


# -- timing map -------------------------------------------------------------------------------


def seconds_exact(f: Fraction) -> str:
    return str(f.numerator) if f.denominator == 1 else f"{f.numerator}/{f.denominator}"


def seconds_text(f: Fraction) -> str:
    """6 decimal places, rounded half to even from the exact value (no float)."""
    q = round(f * 1_000_000)
    sign = "-" if q < 0 else ""
    q = abs(q)
    return f"{sign}{q // 1_000_000}.{q % 1_000_000:06d}"


@dataclass(frozen=True)
class PresentedFrame:
    """A presented frame with exact times, for correspondence and locators."""

    display_index: int
    decode_index: int
    pts: int | None
    start: Fraction
    end: Fraction
    digest: str | None


@dataclass(frozen=True)
class TrackTiming:
    stream: StreamTiming
    presented: tuple[PresentedFrame, ...] = ()


@dataclass(frozen=True)
class TimingRead:
    container: Mp4Container
    streams: tuple[TrackTiming, ...]

    def video(self) -> list[TrackTiming]:
        return [s for s in self.streams if s.stream.handler == "vide"]

    def locatable_frames(self) -> frozenset[tuple[int, int, int, int]]:
        """(stream_index, pts, time_base_num, time_base_den) of every frame a VideoFrameLocator
        can name: available maps only (unique PTS by construction)."""
        out: set[tuple[int, int, int, int]] = set()
        for s in self.streams:
            st = s.stream
            if st.status != "available" or st.timescale is None:
                continue
            out.update(
                (st.stream_index, f.pts, 1, st.timescale) for f in s.presented if f.pts is not None
            )
        return frozenset(out)


def sample_positions(t: TrackTables, n: int) -> list[tuple[int, int]] | None:
    """(first byte, size) of each of the `n` samples in decode order, from `stsz`, `stsc` and
    `stco`/`co64`. None when a table is missing or the chunks place fewer than `n` samples."""
    if t.sizes is None or len(t.sizes) != n or not t.stsc or t.chunk_offsets is None:
        return None
    out: list[tuple[int, int]] = []
    runs = t.stsc
    k = 0
    for ci, base in enumerate(t.chunk_offsets, start=1):
        while k + 1 < len(runs) and runs[k + 1][0] <= ci:
            k += 1
        per = runs[k][1] if runs[k][0] <= ci else 0
        pos = base
        for _ in range(per):
            if len(out) >= n:
                break
            size = t.sizes[len(out)]
            out.append((pos, size))
            pos += size
        if len(out) >= n:
            break
    return out if len(out) == n else None


def samples_outside(t: TrackTables, n: int, n_bytes: int) -> bool:
    """True when the tables are present but can't place every sample inside the file."""
    if t.sizes is None and not t.stsc and t.chunk_offsets is None:
        return False
    pos = sample_positions(t, n)
    return pos is None or any(o + z > n_bytes for o, z in pos)


def _sample_digests(t: TrackTables, data: bytes, n: int) -> list[str | None]:
    """SHA-256 of each sample's coded bytes (None where its position is not known)."""
    pos = sample_positions(t, n)
    if pos is None:
        return [None] * n
    return [
        hashlib.sha256(data[o : o + z]).hexdigest() if o + z <= len(data) else None
        for o, z in pos
    ]


def _status(reasons: list[TimingReason]) -> MapStatus:
    if any(r in _UNAVAILABLE for r in reasons):
        return "unavailable"
    return "ambiguous" if reasons else "available"


def _dedupe(reasons: list[TimingReason]) -> tuple[TimingReason, ...]:
    return tuple(dict.fromkeys(reasons))


def _as_units(f: Fraction, ts: int) -> int | None:
    """`f` seconds as an integer count of 1/ts units, or None when it is not one."""
    v = f * ts
    return v.numerator if v.denominator == 1 else None


Shown = dict[int, tuple[Fraction, Fraction, bool]]
"""decode index -> (presentation start, end, clipped), in seconds."""


@dataclass
class _Build:
    """One video track's map while it is built. `reasons` collects ambiguity codes; an
    unavailable map stops the build with `_TrackError`."""

    t: TrackTables
    data: bytes
    movie_timescale: int | None
    ts: int
    reasons: list[TimingReason]
    dts: list[int] = field(default_factory=list)
    dur: list[int] = field(default_factory=list)

    def sync(self, i: int) -> bool:
        return self.t.stss is None or (i + 1) in set(self.t.stss)

    def decode_times(self, stts: list[tuple[int, int]]) -> None:
        acc = 0
        for count, delta in stts:
            for _ in range(count):
                self.dts.append(acc)
                self.dur.append(delta)
                acc += delta

    def composition(self) -> list[int]:
        t = self.t
        if t.ctts is None:
            if t.cslg:
                self.reasons.append("ctts_missing")
            return list(self.dts)
        offs: list[int] = []
        for count, raw in t.ctts:
            if len(offs) + count > MAX_SAMPLES:
                raise _TrackError("too_many_samples")
            off = raw
            if t.ctts_version == 0 and raw >= 1 << 31:
                self.reasons.append("ctts_v0_offset_sign")
                off = raw - (1 << 32)
            offs.extend([off] * count)
        if len(offs) != len(self.dts):
            raise _TrackError("ctts_count_mismatch")
        return [d + o for d, o in zip(self.dts, offs, strict=True)]

    def present(self, cts: list[int]) -> tuple[Shown, list[tuple[Fraction, Fraction]]]:
        """Each presented sample's interval, and the empty edits."""
        n, ts = len(cts), self.ts
        order = sorted(range(n), key=lambda i: (cts[i], i))
        start = {i: Fraction(cts[i], ts) for i in order}
        end = {
            i: Fraction(cts[order[k + 1]] if k + 1 < n else cts[i] + self.dur[i], ts)
            for k, i in enumerate(order)
        }
        if not self.t.edits:
            return {i: (start[i], end[i], False) for i in order}, []
        if not self.movie_timescale:
            raise _TrackError("timescale_zero")
        shown: Shown = {}
        empty: list[tuple[Fraction, Fraction]] = []
        cursor = Fraction(0)
        media_last = max(end.values())
        for e in self.t.edits:
            seg = Fraction(e.segment_duration, self.movie_timescale)
            if e.media_time == -1:
                empty.append((cursor, cursor + seg))
                cursor += seg
                continue
            if (e.rate_integer, e.rate_fraction) != (1, 0):
                raise _TrackError("edit_rate_unsupported")
            ms = Fraction(e.media_time, ts)
            if e.segment_duration == 0:
                self.reasons.append("edit_duration_zero")
                seg = max(media_last - ms, Fraction(0))
            self._media_edit(order, start, end, (cursor, ms, ms + seg), shown)
            cursor += seg
        return shown, empty

    def _media_edit(
        self,
        order: list[int],
        start: dict[int, Fraction],
        end: dict[int, Fraction],
        edit: tuple[Fraction, Fraction, Fraction],
        shown: Shown,
    ) -> None:
        """Present the samples whose display interval meets the edit's media range; a sample
        that starts before it is shown from the edit's start (clipped)."""
        cursor, ms, me = edit
        for i in order:
            s, en = start[i], end[i]
            if not (ms <= s < me or s < ms < en):
                continue
            if i in shown:
                self.reasons.append("edit_list_repeats_media")
                continue
            shown[i] = (cursor + max(s, ms) - ms, cursor + min(en, me) - ms, s < ms)

    def _frame(self, i: int, digest: str | None, **times: Any) -> TimingFrame:
        sizes = self.t.sizes
        return TimingFrame(
            decode_index=i,
            dts=self.dts[i],
            sync=self.sync(i),
            size=sizes[i] if sizes is not None else None,
            sample_digest=digest[:12] if digest else None,
            **times,
        )

    def frames(self, shown: Shown) -> tuple[list[PresentedFrame], list[TimingFrame]]:
        """Presented frames in display order, then the samples no edit presents."""
        digests = _sample_digests(self.t, self.data, len(self.dts))
        presented: list[PresentedFrame] = []
        frames: list[TimingFrame] = []
        for k, i in enumerate(sorted(shown, key=lambda i: (shown[i][0], i))):
            start, end, clipped = shown[i]
            pts, length = _as_units(start, self.ts), _as_units(end - start, self.ts)
            if pts is None or length is None:
                self.reasons.append("edit_not_representable")
            presented.append(PresentedFrame(k, i, pts, start, end, digests[i]))
            frames.append(
                self._frame(
                    i,
                    digests[i],
                    display_index=k,
                    pts=pts,
                    seconds=seconds_exact(start),
                    seconds_text=seconds_text(start),
                    duration=length,
                    clipped=clipped,
                )
            )
        if not presented:
            self.reasons.append("no_frame_presented")
        frames += [self._frame(i, digests[i]) for i in range(len(self.dts)) if i not in shown]
        return presented, frames

    def empty_edit_gaps(
        self, empty: list[tuple[Fraction, Fraction]], presented: list[PresentedFrame]
    ) -> list[TimingGap]:
        out = []
        for a, b in empty:
            pa, pb = _as_units(a, self.ts), _as_units(b, self.ts)
            if pa is None or pb is None:
                self.reasons.append("edit_not_representable")
                continue
            after = max((p.display_index for p in presented if p.end <= a), default=None)
            out.append(
                TimingGap(
                    kind="empty_edit",
                    after_display_index=after,
                    start_pts=pa,
                    end_pts=pb,
                    seconds=seconds_exact(b - a),
                )
            )
        return out

    def long_intervals(
        self, presented: list[PresentedFrame], durations: list[int | None], mode: int
    ) -> list[TimingGap]:
        return [
            TimingGap(
                kind="long_interval",
                after_display_index=p.display_index,
                start_pts=p.pts,
                end_pts=p.pts + d,
                seconds=seconds_exact(Fraction(d, self.ts)),
            )
            for p, d in zip(presented, durations, strict=True)
            if d is not None and p.pts is not None and d > GAP_FACTOR * mode
        ]


def _base_fields(t: TrackTables) -> dict[str, Any]:
    return {
        "stream_index": t.stream_index,
        "track_id": t.track_id,
        "handler": t.handler,
        "codec": t.codec,
        "width": t.width or None,
        "height": t.height or None,
        "timescale": t.timescale or None,
        "time_base_num": 1 if t.timescale else None,
        "time_base_den": t.timescale or None,
        "edit_list": tuple((t.edits or [])[:LIST_MAX]),
        "n_sync": len(t.stss) if t.stss is not None else None,
    }


def _unavailable(t: TrackTables, data: bytes, reasons: list[TimingReason]) -> TrackTiming:
    """A map that can't be built: a video track's samples are listed in decode order with no
    time (none when its tables could not be read)."""
    n = t.sample_count if t.sample_count is not None else sum(c for c, _ in t.stts or [])
    n = min(n, MAX_SAMPLES)
    frames: tuple[TimingFrame, ...] = ()
    if t.handler == "vide" and not t.reasons:
        digests = _sample_digests(t, data, n)
        sizes = t.sizes if t.sizes is not None and len(t.sizes) == n else None
        sync = set(t.stss) if t.stss is not None else None
        frames = tuple(
            TimingFrame(
                decode_index=i,
                sync=sync is None or (i + 1) in sync,
                size=sizes[i] if sizes else None,
                sample_digest=digest[:12] if (digest := digests[i]) else None,
            )
            for i in range(min(n, FRAMES_MAX))
        )
    return TrackTiming(
        StreamTiming(
            **_base_fields(t),
            status="unavailable",
            reasons=_dedupe(reasons),
            n_samples=n,
            frames=frames,
            frames_truncated=n > len(frames) and bool(frames),
        )
    )


def _precheck(t: TrackTables, fragmented: bool) -> TimingReason | None:
    """Why no map can be built from these tables, before any time is computed."""
    if t.handler != "vide":
        return "not_video_track"
    if fragmented:
        return "fragmented_unsupported"
    if t.reasons:
        return t.reasons[0]
    if not t.timescale:
        return "timescale_zero"
    if t.stts is None:
        return "stts_missing"
    n = sum(c for c, _ in t.stts)
    if n > MAX_SAMPLES:
        return "too_many_samples"
    if t.sample_count is not None and t.sample_count != n:
        return "sample_count_mismatch"
    return "no_samples" if n == 0 else None


def track_timing(
    t: TrackTables, data: bytes, movie_timescale: int | None, fragmented: bool
) -> TrackTiming:
    """The timing map of one track (module docstring)."""
    why = _precheck(t, fragmented)
    if why is not None or not t.timescale or t.stts is None:
        return _unavailable(t, data, [*t.reasons, why or "track_tables_malformed"])
    if samples_outside(t, sum(c for c, _ in t.stts), len(data)):
        return _unavailable(t, data, ["track_tables_malformed"])
    b = _Build(t, data, movie_timescale, t.timescale, [])
    try:
        b.decode_times(t.stts)
        cts = b.composition()
        if len(set(cts)) != len(cts):
            b.reasons.append("duplicate_pts")
        shown, empty = b.present(cts)
    except _TrackError as e:
        return _unavailable(t, data, [e.reason])
    presented, frames = b.frames(shown)
    gap_list = b.empty_edit_gaps(empty, presented)
    durations = [f.duration for f in frames[: len(presented)]]
    inner = [x for x in durations[:-1] if x is not None]
    counts = Counter(inner or [x for x in durations if x is not None])
    status = _status(b.reasons)
    gaps: tuple[TimingGap, ...] | None = None
    if status == "available":
        if inner:
            mode = min(counts, key=lambda d: (-counts[d], d))
            gap_list += b.long_intervals(presented, durations, mode)
        gaps = tuple(sorted(gap_list, key=lambda g: g.start_pts)[:LIST_MAX])
    first = presented[0].start if presented else None
    last = presented[-1].end if presented else None
    decode_seq = [p.decode_index for p in presented]
    stream = StreamTiming(
        **_base_fields(t),
        status=status,
        reasons=_dedupe(b.reasons),
        n_samples=len(b.dts),
        n_presented=len(presented),
        reordered=decode_seq != sorted(decode_seq),
        variable_frame_rate=len(set(inner)) > 1 if inner else None,
        first_pts=_as_units(first, b.ts) if first is not None else None,
        end_pts=_as_units(last, b.ts) if last is not None else None,
        presented_seconds=seconds_exact(last - first)
        if first is not None and last is not None
        else None,
        frame_durations=tuple(
            DurationCount(duration=d, seconds=seconds_exact(Fraction(d, b.ts)), count=c)
            for d, c in sorted(counts.items())
        )[:LIST_MAX],
        gaps=gaps,
        frames=tuple(frames[:FRAMES_MAX]),
        frames_truncated=len(frames) > FRAMES_MAX,
    )
    return TrackTiming(stream, tuple(presented))


def read_timing(data: bytes) -> TimingRead:
    """Every track's timing map. Mp4Error when the container can't be walked."""
    c = parse_container(data)
    return TimingRead(
        c, tuple(track_timing(t, data, c.movie_timescale, c.fragmented) for t in c.tracks)
    )
