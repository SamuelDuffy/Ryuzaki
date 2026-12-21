"""Container and track structure of an MP4 exhibit, read-only (wave 7 gap 4, experimental).

Extends the BT02 reader (`ingest.mp4_timing`): the same box walk, plus what the structure review
needs. Pure Python, standard library only. No frame is decoded. The meaning of every output
field is in `schemas/video_structure.py`; the codes are listed in
`docs/notes/w7-video-structure.md`.

- Box layout: every box of the top level and of the movie tree (`moov`, `trak`, `edts`,
  `mdia`, `minf`, `dinf`, `stbl`, plus the `stsd` entries), with offset and size as written.
- File type (`ftyp`) and movie header (`mvhd`) as written. A time is a raw count of seconds since
  1904-01-01; its calendar reading is given without a zone, because the file does not state one.
- Per track: `tkhd`, `mdhd`, `hdlr`, every `stsd` entry with its configuration box (`avcC` and
  `hvcC` are parsed for profile, level and NAL length size), and the sample positions from
  `stsz`, `stsc` (with its sample description index) and `stco`/`co64`. A track whose samples
  can't all be placed inside the file is `failed`.
- Framing warnings for AVC/HEVC samples with a parsed configuration: the NAL length prefixes must
  add up to the sample size; the sync-sample table must agree with the IDR/IRAP NAL types.
- Discontinuity observations: BT02's long intervals and empty edits, joins between media edits
  whose media time jumps, and changes of sample description in decode order. Each carries the
  frames on both sides at exact display/decode index, PTS and byte offset, and its alternate
  explanations. Positional timing comes only from an `available` BT02 map.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from datetime import datetime, timedelta
from fractions import Fraction
from typing import Any

from ..schemas.video_structure import (
    BOXES_MAX,
    BRANDS_MAX,
    CANDIDATES_MAX,
    ENTRIES_MAX,
    EXPLANATIONS,
    BoxFact,
    CandidateKind,
    CandidatesWithheld,
    ContainerFacts,
    DiscontinuityCandidate,
    FramePosition,
    MovieHeader,
    SampleEntryFacts,
    StreamCandidates,
    StructureWarning,
    TrackFailure,
    TrackStructure,
    WarningCode,
    WarningLevel,
)
from ..schemas.video_timing import TimingFrame
from .mp4_timing import (
    MAX_SAMPLES,
    Box,
    Mp4Error,
    TimingRead,
    TrackTables,
    TrackTiming,
    _Counter,
    _fourcc,
    iter_boxes,
    read_timing,
    sample_positions,
    seconds_exact,
)

MP4_STRUCTURE_VERSION = "1"
"""Bump when the same bytes would give another structure reading."""

_TREE = {b"moov", b"trak", b"edts", b"mdia", b"minf", b"dinf", b"stbl", b"udta"}
_VIDEO_ENTRY_FIELDS = 78
"""Bytes of a VisualSampleEntry before its child boxes (ISO/IEC 14496-12)."""
_AUDIO_ENTRY_FIELDS = 28
_AVC = {"avc1", "avc3"}
_HEVC = {"hvc1", "hev1"}
_EPOCH_1904 = datetime(1904, 1, 1)
_LEVEL: dict[WarningCode, WarningLevel] = {
    "codec_config_missing": "warning",
    "codec_config_malformed": "warning",
    "codec_not_inspected": "note",
    "multiple_sample_descriptions": "note",
    "nal_length_mismatch": "warning",
    "sync_flag_disagrees": "warning",
    "zero_size_sample": "warning",
    "samples_overlap": "warning",
    "sample_outside_mdat": "warning",
    "decode_delta_zero": "warning",
}


@dataclass(frozen=True)
class StructureRead:
    container: ContainerFacts
    tracks: tuple[TrackStructure, ...]
    warnings: tuple[StructureWarning, ...]
    streams: tuple[StreamCandidates, ...]
    candidates: tuple[DiscontinuityCandidate, ...]
    candidates_truncated: bool
    timing: TimingRead


# -- box layout ---------------------------------------------------------------------------------


def _layout(data: bytes, count: _Counter) -> tuple[list[BoxFact], bool]:
    out: list[BoxFact] = []
    truncated = False

    def walk(start: int, end: int, prefix: str, depth: int) -> None:
        nonlocal truncated
        traks = 0
        for b in iter_boxes(data, start, end, count):
            name = _fourcc(b.type)
            pos = b.body - _box_header(data, b)
            label = name
            if b.type == b"trak":
                label = f"trak[{traks}]"
                traks += 1
            path = f"{prefix}/{label}" if prefix else label
            if len(out) < BOXES_MAX:
                out.append(
                    BoxFact(
                        path=path[:120],
                        type=name,
                        offset=pos,
                        size=b.end - pos,
                        header_size=b.body - pos,
                        depth=depth,
                    )
                )
            else:
                truncated = True
            if b.type in _TREE and depth < 8:
                walk(b.body, b.end, path, depth + 1)
            elif b.type == b"stsd" and b.end - b.body >= 8:
                walk(b.body + 8, b.end, path, depth + 1)

    walk(0, len(data), "", 0)
    return out, truncated


def _box_header(data: bytes, b: Box) -> int:
    """The header length of a box given its body offset (8, 16, or either plus 16 for uuid)."""
    for h in (8, 16, 24, 32):
        start = b.body - h
        if start < 0:
            break
        size, typ = struct.unpack_from(">I4s", data, start)
        if typ != b.type:
            continue
        expect = (16 if size == 1 else 8) + (16 if typ == b"uuid" else 0)
        if expect == h:
            return h
    return 8


# -- container facts ----------------------------------------------------------------------------


def _calendar(count: int | None) -> str | None:
    if not count:
        return None
    try:
        return (_EPOCH_1904 + timedelta(seconds=count)).strftime("%Y-%m-%d %H:%M:%S")
    except OverflowError:
        return None


def _movie_header(data: bytes, mvhd: Box) -> MovieHeader | None:
    if mvhd.end - mvhd.body < 4:
        return None
    v = data[mvhd.body]
    pos = mvhd.body + 4
    if v == 1 and pos + 28 + 4 <= mvhd.end:
        ct, mt, ts, dur = struct.unpack_from(">QQIQ", data, pos)
        pos += 28
    elif v == 0 and pos + 16 + 4 <= mvhd.end:
        ct, mt, ts, dur = struct.unpack_from(">IIII", data, pos)
        pos += 16
    else:
        return MovieHeader(version=v)
    nxt: int | None = None
    if pos + 80 <= mvhd.end:
        (nxt,) = struct.unpack_from(">I", data, pos + 76)
    return MovieHeader(
        version=v,
        timescale=ts or None,
        duration=dur,
        duration_seconds=seconds_exact(Fraction(dur, ts)) if ts else None,
        creation_time=ct,
        creation_time_text=_calendar(ct),
        modification_time=mt,
        modification_time_text=_calendar(mt),
        next_track_id=nxt,
    )


def _container(
    data: bytes, top: list[Box], boxes: list[BoxFact], truncated: bool, n_tracks: int, frag: bool
) -> ContainerFacts:
    major: str | None = None
    minor: int | None = None
    brands: list[str] = []
    ftyp = next((b for b in top if b.type == b"ftyp"), None)
    if ftyp is not None and ftyp.end - ftyp.body >= 8:
        major = _fourcc(data[ftyp.body : ftyp.body + 4])
        (minor,) = struct.unpack_from(">I", data, ftyp.body + 4)
        for p in range(ftyp.body + 8, ftyp.end - 3, 4):
            if len(brands) < BRANDS_MAX:
                brands.append(_fourcc(data[p : p + 4]))
    moov = next((i for i, b in enumerate(top) if b.type == b"moov"), None)
    mdats = [i for i, b in enumerate(top) if b.type == b"mdat"]
    movie = None
    if moov is not None:
        kids = list(iter_boxes(data, top[moov].body, top[moov].end))
        mvhd = next((b for b in kids if b.type == b"mvhd"), None)
        movie = _movie_header(data, mvhd) if mvhd is not None else None
    return ContainerFacts(
        major_brand=major,
        minor_version=minor,
        compatible_brands=tuple(brands),
        movie=movie,
        fragmented=frag,
        n_tracks=n_tracks,
        n_mdat=len(mdats),
        moov_before_mdat=(moov < mdats[0]) if moov is not None and mdats else None,
        n_free=sum(1 for b in top if b.type in (b"free", b"skip")),
        boxes=tuple(boxes),
        boxes_truncated=truncated,
    )


# -- per track ----------------------------------------------------------------------------------


@dataclass
class _Entry:
    index: int
    codec: str
    width: int | None
    height: int | None
    config: str | None = None
    profile: int | None = None
    level: int | None = None
    nal_length_size: int | None = None
    malformed: bool = False


@dataclass
class _TrackRaw:
    trak: Box
    enabled: bool | None = None
    track_duration: int | None = None
    width: int | None = None
    height: int | None = None
    media_duration: int | None = None
    language: str | None = None
    entries: list[_Entry] | None = None
    sdi: list[tuple[int, int, int]] | None = None
    """stsc as written: (first chunk, samples per chunk, sample description index)."""


def _find(data: bytes, box: Box, path: list[bytes]) -> Box | None:
    cur: Box | None = box
    for typ in path:
        if cur is None:
            return None
        try:
            cur = next((b for b in iter_boxes(data, cur.body, cur.end) if b.type == typ), None)
        except Mp4Error:
            return None
    return cur


def _config(data: bytes, e: _Entry, start: int, end: int) -> None:
    try:
        kids = list(iter_boxes(data, start, end))
    except Mp4Error:
        e.malformed = True
        return
    want = {b"avcC", b"hvcC", b"esds", b"av1C", b"vpcC", b"dOps", b"dac3", b"dec3"}
    box = next((b for b in kids if b.type in want), None)
    if box is None:
        return
    e.config = _fourcc(box.type)
    body = data[box.body : box.end]
    if box.type == b"avcC":
        if len(body) < 5 or body[0] != 1 or (body[4] & 3) == 2:
            e.malformed = True
            return
        e.profile, e.level, e.nal_length_size = body[1], body[3], (body[4] & 3) + 1
    elif box.type == b"hvcC":
        if len(body) < 23 or body[0] != 1 or (body[21] & 3) == 2:
            e.malformed = True
            return
        e.profile, e.level, e.nal_length_size = body[1] & 0x1F, body[12], (body[21] & 3) + 1


def _entries(data: bytes, stsd: Box, handler: str) -> list[_Entry] | None:
    if stsd.end - stsd.body < 8 or data[stsd.body] != 0:
        return None
    out: list[_Entry] = []
    try:
        boxes = list(iter_boxes(data, stsd.body + 8, stsd.end))
    except Mp4Error:
        return None
    for i, b in enumerate(boxes[:ENTRIES_MAX], start=1):
        e = _Entry(i, _fourcc(b.type), None, None)
        if handler == "vide":
            if b.body + _VIDEO_ENTRY_FIELDS > b.end:
                e.malformed = True
            else:
                e.width, e.height = struct.unpack_from(">HH", data, b.body + 24)
                _config(data, e, b.body + _VIDEO_ENTRY_FIELDS, b.end)
        elif handler == "soun" and b.body + _AUDIO_ENTRY_FIELDS <= b.end:
            _config(data, e, b.body + _AUDIO_ENTRY_FIELDS, b.end)
        out.append(e)
    return out


def _language(code: int) -> str | None:
    if code in (0, 0x7FFF):
        return None
    chars = [((code >> s) & 0x1F) + 0x60 for s in (10, 5, 0)]
    return "".join(map(chr, chars)) if all(0x61 <= c <= 0x7A for c in chars) else None


def _raw_track(data: bytes, trak: Box) -> _TrackRaw:
    r = _TrackRaw(trak)
    tkhd = _find(data, trak, [b"tkhd"])
    if tkhd is not None and tkhd.end - tkhd.body >= 4:
        v, flags = data[tkhd.body], int.from_bytes(data[tkhd.body + 1 : tkhd.body + 4], "big")
        r.enabled = bool(flags & 1)
        pos = tkhd.body + 4 + (16 if v == 1 else 8) + 8  # times, track id, reserved
        if v in (0, 1) and pos + (8 if v == 1 else 4) <= tkhd.end:
            (r.track_duration,) = struct.unpack_from(">Q" if v == 1 else ">I", data, pos)
        size_at = tkhd.body + 4 + (32 if v == 1 else 20) + 8 + 8 + 36
        if v in (0, 1) and size_at + 8 <= tkhd.end:
            w, h = struct.unpack_from(">II", data, size_at)
            r.width, r.height = (w >> 16) or None, (h >> 16) or None
    mdhd = _find(data, trak, [b"mdia", b"mdhd"])
    if mdhd is not None and mdhd.end - mdhd.body >= 4:
        v = data[mdhd.body]
        pos = mdhd.body + 4 + (16 if v == 1 else 8) + 4
        if v in (0, 1) and pos + (8 if v == 1 else 4) + 2 <= mdhd.end:
            (r.media_duration,) = struct.unpack_from(">Q" if v == 1 else ">I", data, pos)
            pos += 8 if v == 1 else 4
            (lang,) = struct.unpack_from(">H", data, pos)
            r.language = _language(lang)
    stbl = _find(data, trak, [b"mdia", b"minf", b"stbl"])
    hdlr = _find(data, trak, [b"mdia", b"hdlr"])
    handler = (
        _fourcc(data[hdlr.body + 8 : hdlr.body + 12])
        if hdlr is not None and hdlr.end - hdlr.body >= 12
        else "????"
    )
    if stbl is not None:
        stsd = _find(data, stbl, [b"stsd"])
        if stsd is not None:
            r.entries = _entries(data, stsd, handler)
        stsc = _find(data, stbl, [b"stsc"])
        if stsc is not None and stsc.end - stsc.body >= 8:
            (n,) = struct.unpack_from(">I", data, stsc.body + 4)
            if n <= MAX_SAMPLES and stsc.body + 8 + 12 * n <= stsc.end:
                r.sdi = [struct.unpack_from(">III", data, stsc.body + 8 + 12 * i) for i in range(n)]
    return r


def _sample_descriptions(raw: _TrackRaw, t: TrackTables, n: int) -> list[int] | None:
    """The sample description index (1-based) of each sample, in decode order."""
    if raw.sdi is None or t.chunk_offsets is None or t.sizes is None:
        return None
    out: list[int] = []
    k = 0
    for ci in range(1, len(t.chunk_offsets) + 1):
        while k + 1 < len(raw.sdi) and raw.sdi[k + 1][0] <= ci:
            k += 1
        first, per, sdi = raw.sdi[k]
        if first > ci:
            continue
        out.extend([sdi] * min(per, n - len(out)))
        if len(out) >= n:
            break
    return out if len(out) == n else None


@dataclass
class _Warn:
    code: WarningCode
    stream: int | None
    entry: int | None = None
    count: int = 0
    first: int | None = None
    byte: int | None = None

    def hit(self, i: int | None, byte: int | None = None) -> None:
        if self.count == 0:
            self.first, self.byte = i, byte
        self.count += 1

    def model(self) -> StructureWarning:
        return StructureWarning(
            code=self.code,
            level=_LEVEL[self.code],
            stream_index=self.stream,
            sample_entry=self.entry,
            count=self.count or None,
            first_decode_index=self.first,
            first_byte_offset=self.byte,
        )


def _nal_types(sample: bytes, nls: int) -> list[int] | None:
    """The NAL unit header bytes of one length-prefixed sample, None when the prefixes do not
    add up to the sample size."""
    pos, out = 0, []
    while pos < len(sample):
        if pos + nls > len(sample):
            return None
        n = int.from_bytes(sample[pos : pos + nls], "big")
        pos += nls
        if n == 0 or pos + n > len(sample):
            return None
        out.append(sample[pos])
        pos += n
    return out


def _framing(
    data: bytes,
    stream: int,
    entries: list[_Entry],
    sdis: list[int],
    positions: list[tuple[int, int]],
    sync: set[int] | None,
) -> list[_Warn]:
    """Length-prefix and sync-flag checks of AVC/HEVC samples with a parsed configuration."""
    by_index = {e.index: e for e in entries}
    mismatch = _Warn("nal_length_mismatch", stream)
    disagree = _Warn("sync_flag_disagrees", stream)
    for i, ((off, size), sdi) in enumerate(zip(positions, sdis, strict=True)):
        e = by_index.get(sdi)
        if e is None or e.nal_length_size is None or e.malformed or size == 0:
            continue
        heads = _nal_types(data[off : off + size], e.nal_length_size)
        if heads is None:
            mismatch.hit(i, off)
            continue
        if e.codec in _AVC:
            irap = any(h & 0x1F == 5 for h in heads)
        else:
            irap = any(16 <= (h >> 1) & 0x3F <= 23 for h in heads)
        flagged = sync is None or (i + 1) in sync
        if irap != flagged:
            disagree.hit(i, off)
    return [w for w in (mismatch, disagree) if w.count]


def _layout_warnings(
    stream: int, positions: list[tuple[int, int]], mdats: list[tuple[int, int]]
) -> list[_Warn]:
    zero = _Warn("zero_size_sample", stream)
    outside = _Warn("sample_outside_mdat", stream)
    for i, (off, size) in enumerate(positions):
        if size == 0:
            zero.hit(i, off)
        elif not any(a <= off and off + size <= b for a, b in mdats):
            outside.hit(i, off)
    return [w for w in (zero, outside) if w.count]


def _overlaps(tracks: list[tuple[int, list[tuple[int, int]]]]) -> list[_Warn]:
    spans = sorted(
        (off, off + size, stream, i)
        for stream, pos in tracks
        for i, (off, size) in enumerate(pos)
        if size
    )
    found: dict[int, _Warn] = {}
    reach = -1
    for off, end, stream, i in spans:
        if off < reach:
            found.setdefault(stream, _Warn("samples_overlap", stream)).hit(i, off)
        reach = max(reach, end)
    return [found[k] for k in sorted(found)]


# -- discontinuities ----------------------------------------------------------------------------


class _Frames:
    """One stream's frames by display and decode index, with their byte positions."""

    def __init__(
        self,
        stream: int,
        frames: tuple[TimingFrame, ...],
        positions: list[tuple[int, int]] | None,
        locatable: bool,
    ) -> None:
        self.stream = stream
        self.by_display = {f.display_index: f for f in frames if f.display_index is not None}
        self.by_decode = {f.decode_index: f for f in frames}
        self.positions = positions
        self.locatable = locatable

    def at_display(self, k: int | None) -> FramePosition | None:
        return self.pos(self.by_display.get(k)) if k is not None else None

    def at_decode(self, i: int) -> FramePosition | None:
        return self.pos(self.by_decode.get(i))

    def pos(self, f: TimingFrame | None) -> FramePosition | None:
        if f is None:
            return None
        loc = self.locatable
        return FramePosition(
            display_index=f.display_index,
            decode_index=f.decode_index,
            pts=f.pts if loc else None,
            seconds=f.seconds if loc else None,
            seconds_text=f.seconds_text if loc else None,
            byte_offset=self.positions[f.decode_index][0] if self.positions else None,
            size=f.size,
            locator_key=f"v{self.stream}.{f.pts}" if loc and f.pts is not None else None,
        )


def _candidate(kind: CandidateKind, **kw: Any) -> DiscontinuityCandidate:
    """A candidate with its kind's alternate explanations; its id is set once all are sorted."""
    return DiscontinuityCandidate(id="c1", kind=kind, explanations=EXPLANATIONS[kind], **kw)


def _units(f: Fraction, den: int) -> int | None:
    v = f * den
    return v.numerator if v.denominator == 1 else None


def _gap_candidates(tt: TrackTiming, fr: _Frames, den: int) -> list[DiscontinuityCandidate]:
    """BT02's long intervals and empty edits (an available map only)."""
    out = []
    for g in tt.stream.gaps or ():
        k = g.after_display_index
        out.append(
            _candidate(
                g.kind,
                stream_index=fr.stream,
                time_base_num=1,
                time_base_den=den,
                before=fr.at_display(k),
                after=fr.at_display(0 if k is None else k + 1),
                start_pts=g.start_pts,
                end_pts=g.end_pts,
                length_seconds=g.seconds,
            )
        )
    return out


def _edit_candidates(
    tt: TrackTiming, fr: _Frames, t: TrackTables, movie_ts: int | None
) -> list[DiscontinuityCandidate]:
    """Joins between consecutive media edits whose media time does not continue: the
    presentation runs on while the media jumps (an available map only)."""
    den = t.timescale or 0
    if not t.edits or not movie_ts or not den:
        return []
    out = []
    cursor = Fraction(0)
    media_end: Fraction | None = None
    for e in t.edits:
        seg = Fraction(e.segment_duration, movie_ts)
        if e.media_time == -1:
            cursor += seg
            continue
        ms = Fraction(e.media_time, den)
        if media_end is not None and ms != media_end:
            before = next((p for p in reversed(tt.presented) if p.start < cursor), None)
            after = next((p for p in tt.presented if p.start >= cursor), None)
            at = _units(cursor, den)
            out.append(
                _candidate(
                    "edit_boundary",
                    stream_index=fr.stream,
                    time_base_num=1,
                    time_base_den=den,
                    before=fr.at_display(before.display_index if before else None),
                    after=fr.at_display(after.display_index if after else None),
                    start_pts=at,
                    end_pts=at,
                    length_seconds=seconds_exact(ms - media_end),
                )
            )
        cursor += seg
        media_end = ms + seg
    return out


def _description_candidates(
    fr: _Frames, sdis: list[int], entries: list[_Entry], den: int | None
) -> list[DiscontinuityCandidate]:
    """Changes of sample description between consecutive samples in decode order. Listed
    whenever the track is readable; PTS only when the timing map is available."""
    codec = {e.index: e.codec for e in entries}
    out = []
    for i in range(1, len(sdis)):
        a, b = sdis[i - 1], sdis[i]
        if a == b:
            continue
        after = fr.at_decode(i)
        out.append(
            _candidate(
                "sample_description_change",
                stream_index=fr.stream,
                time_base_num=1 if fr.locatable else None,
                time_base_den=den if fr.locatable else None,
                before=fr.at_decode(i - 1),
                after=after,
                start_pts=after.pts if after else None,
                end_pts=after.pts if after else None,
                detail=f"{codec.get(a, '?')}#{a} -> {codec.get(b, '?')}#{b}",
            )
        )
    return out


# -- the reading --------------------------------------------------------------------------------

_KEEP: dict[str, TrackFailure] = {
    "track_tables_malformed": "track_tables_malformed",
    "unsupported_box_version": "unsupported_box_version",
    "too_many_samples": "too_many_samples",
}


def _failure(
    t: TrackTables, n: int, n_bytes: int, sdis: list[int] | None, entries: list[_Entry] | None
) -> list[TrackFailure]:
    reasons: list[TrackFailure] = [_KEEP[r] for r in t.reasons if r in _KEEP]
    if reasons:
        return reasons
    if not entries:
        reasons.append("sample_description_missing")
    if t.sizes is None or not t.stsc or t.chunk_offsets is None:
        return [*reasons, "sample_tables_missing"]
    pos = sample_positions(t, n)
    if pos is None:
        reasons.append("chunk_table_short")
    elif any(o + z > n_bytes for o, z in pos):
        reasons.append("sample_outside_file")
    if entries and sdis is not None and any(not 1 <= s <= len(entries) for s in sdis):
        reasons.append("sample_description_index_invalid")
    return reasons


def _codec_warnings(t: TrackTables, entries: list[_Entry]) -> list[_Warn]:
    out: list[_Warn] = []
    i = t.stream_index
    for e in entries:
        if t.handler != "vide":
            continue
        if e.codec in _AVC | _HEVC:
            want = "avcC" if e.codec in _AVC else "hvcC"
            if e.malformed:
                out.append(_Warn("codec_config_malformed", i, e.index))
            elif e.config != want:
                out.append(_Warn("codec_config_missing", i, e.index))
        else:
            out.append(_Warn("codec_not_inspected", i, e.index))
    if len(entries) > 1:
        out.append(_Warn("multiple_sample_descriptions", i, None, len(entries)))
    zero = _Warn("decode_delta_zero", i)
    acc = 0
    for c, d in t.stts or []:
        if d == 0 and c:
            zero.first = acc if zero.count == 0 else zero.first
            zero.count += c
        acc += c
    return [*out, zero] if zero.count else out


@dataclass
class _TrackOut:
    track: TrackStructure
    warnings: list[_Warn]
    stream: StreamCandidates
    candidates: list[DiscontinuityCandidate]
    positions: list[tuple[int, int]] | None


def _withheld(t: TrackTables, ok: bool, status: str) -> CandidatesWithheld | None:
    if t.handler != "vide":
        return "not_video_track"
    if not ok:
        return "track_failed"
    if status == "ambiguous":
        return "timing_map_ambiguous"
    return "timing_map_unavailable" if status != "available" else None


def _entry_facts(entries: list[_Entry], used: list[int] | None) -> tuple[SampleEntryFacts, ...]:
    return tuple(
        SampleEntryFacts(
            index=e.index,
            codec=e.codec,
            width=e.width or None,
            height=e.height or None,
            config=e.config,
            profile=e.profile,
            level=e.level,
            nal_length_size=e.nal_length_size,
            n_samples=used.count(e.index) if used is not None else None,
            first_decode_index=used.index(e.index) if used and e.index in used else None,
        )
        for e in entries
    )


def _track(
    data: bytes,
    t: TrackTables,
    trak: Box,
    tt: TrackTiming,
    mdats: list[tuple[int, int]],
    movie_ts: int | None,
) -> _TrackOut:
    raw = _raw_track(data, trak)
    i = t.stream_index
    n = t.sample_count if t.sample_count is not None else sum(c for c, _ in t.stts or [])
    entries = raw.entries or []
    sdis = _sample_descriptions(raw, t, n) if not t.reasons else None
    reasons = _failure(t, n, len(data), sdis, raw.entries)
    ok = not reasons
    positions = sample_positions(t, n) if ok else None
    spans = [(o, o + z) for o, z in positions or [] if z]
    track = TrackStructure(
        stream_index=i,
        track_id=t.track_id,
        handler=t.handler,
        enabled=raw.enabled,
        track_duration=raw.track_duration,
        width=raw.width,
        height=raw.height,
        timescale=t.timescale or None,
        media_duration=raw.media_duration,
        language=raw.language,
        sample_entries=_entry_facts(entries, sdis if ok else None),
        n_samples=n,
        n_chunks=len(t.chunk_offsets) if t.chunk_offsets is not None else None,
        sample_bytes_start=min((a for a, _ in spans), default=None),
        sample_bytes_end=max((b for _, b in spans), default=None),
        status="readable" if ok else "failed",
        reasons=tuple(dict.fromkeys(reasons)),
        timing_status=tt.stream.status if t.handler == "vide" else None,
    )
    warns = _codec_warnings(t, entries)
    if positions is not None:
        warns += _layout_warnings(i, positions, mdats)
        if t.handler == "vide" and sdis is not None:
            sync = set(t.stss) if t.stss is not None else None
            warns += _framing(data, i, entries, sdis, positions, sync)
    why = _withheld(t, ok, tt.stream.status)
    cands: list[DiscontinuityCandidate] = []
    if t.handler == "vide" and ok:
        available = tt.stream.status == "available"
        fr = _Frames(i, tt.stream.frames, positions, available)
        if available and t.timescale:
            cands += _gap_candidates(tt, fr, t.timescale)
            cands += _edit_candidates(tt, fr, t, movie_ts)
        if sdis is not None:
            cands += _description_candidates(fr, sdis, entries, t.timescale)
    stream = StreamCandidates(stream_index=i, status="withheld" if why else "listed", reason=why)
    return _TrackOut(track, warns, stream, cands, positions)


def _order(c: DiscontinuityCandidate) -> tuple[int, int, int]:
    f = c.after or c.before
    decode = f.decode_index if f else -1
    display = f.display_index if f and f.display_index is not None else decode
    return (c.stream_index, display, decode)


def read_structure(data: bytes) -> StructureRead:
    """The structure reading of one MP4 file. Mp4Error when the container can't be walked."""
    timing = read_timing(data)
    count = _Counter()
    top = list(iter_boxes(data, 0, len(data), count))
    boxes, truncated = _layout(data, count)
    c = timing.container
    container = _container(data, top, boxes, truncated, len(c.tracks), c.fragmented)
    moov = next(b for b in top if b.type == b"moov")
    traks = [b for b in iter_boxes(data, moov.body, moov.end) if b.type == b"trak"]
    mdats = [(b.body, b.end) for b in top if b.type == b"mdat"]
    outs = [
        _track(data, t, trak, tt, mdats, c.movie_timescale)
        for t, trak, tt in zip(c.tracks, traks, timing.streams, strict=True)
    ]
    warns = [w for o in outs for w in o.warnings]
    warns += _overlaps([(o.track.stream_index, o.positions) for o in outs if o.positions])
    found = sorted((x for o in outs for x in o.candidates), key=_order)
    return StructureRead(
        container=container,
        tracks=tuple(o.track for o in outs),
        warnings=tuple(w.model() for w in warns[:CANDIDATES_MAX]),
        streams=tuple(o.stream for o in outs),
        candidates=tuple(
            x.model_copy(update={"id": f"c{k}"})
            for k, x in enumerate(found[:CANDIDATES_MAX], start=1)
        ),
        candidates_truncated=len(found) > CANDIDATES_MAX,
        timing=timing,
    )
