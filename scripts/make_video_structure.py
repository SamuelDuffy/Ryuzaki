"""Video structure review oracle (wave 7 gap 4, SYNTHETIC ONLY). Deterministic, stdlib only.

    uv run python scripts/make_video_structure.py
    # -> tests/fixtures/synthetic_only/video_structure/

Builds small MP4 files whose structure is known by construction. The box primitives come from
the BT02 fixture writer (`scripts/make_video_timing.py`); like it, nothing here shares code with
the reader (`ryuzaki_core.ingest.mp4_structure`). Video samples are length-prefixed NAL units
(an IDR header byte 0x65 on sync samples, a non-IDR 0x41 otherwise) under an `avc1` entry with an
`avcC` box, so the framing checks have something to read. Nothing is decodable picture data.

`expected.json` is the oracle. Statuses, warnings, discontinuities, their frame and PTS positions
and lengths are written by hand below, derived on paper from each scenario. The sample byte
offsets are recorded by this writer as it places the samples (the writer's own truth), never
read back by the reader.

Exhibits (upload in this order so the labels match; `declaration` as given):
- E1 avc-original.mp4      audio stream 0, AVC stream 1 at 1/30000, 8 frames of 1001, sync at
                           decode 0 and 4, creation time set; clean: no warning, no candidate.
- E2 avc-remux.mp4         E1's coded samples, same bytes, at 1/90000, movie box after the media
                           data, brand mp42; declared transcode of E1.
- E3 avc-vfr-gap.mp4       variable frame rate; one frame shown 5005/30000 s (a long interval).
- E4 codec-change.mp4      two sample descriptions (64x48 baseline, then 128x96 high) in two
                           chunks: a sample description change at decode 4.
- E5 two-edits.mp4         an empty edit, then two media edits that skip media frames 4 and 5:
                           an empty edit and an edit boundary.
- E6 corrupt-track.mp4     the video track's chunk offset points past the end of the file:
                           the track fails; the audio track stays readable.
- E7 framing-warnings.mp4  a NAL length prefix that overruns its sample, and two samples whose
                           sync flag disagrees with their NAL type.
"""

from __future__ import annotations

import importlib.util
import json
import struct
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures" / "synthetic_only" / "video_structure"
MOVIE_TIMESCALE = 600
CREATION = 3_900_000_000
CREATION_TEXT = "2027-08-01 21:20:00"  # 1904-01-01 + 3.9e9 s, zone not stated


def _bt02_writer() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "make_video_timing", ROOT / "scripts" / "make_video_timing.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, mod)
    spec.loader.exec_module(mod)
    return mod


W = _bt02_writer()


def box(typ: bytes, *parts: bytes) -> bytes:
    out: bytes = W.box(typ, *parts)
    return out


def full(typ: bytes, version: int, flags: int, *parts: bytes) -> bytes:
    out: bytes = W.full(typ, version, flags, *parts)
    return out


# -- sample entries and samples -----------------------------------------------------------------


def avcc(profile: int, level: int) -> bytes:
    """An AVC decoder configuration with a 4-byte NAL length and no parameter sets."""
    return box(b"avcC", bytes([1, profile, 0, level, 0xFC | 3, 0xE0, 0x00]))


def avc1(width: int, height: int, config: bytes | None) -> bytes:
    fields = (
        bytes(6)
        + struct.pack(">H", 1)
        + bytes(16)
        + struct.pack(">HHIIIH", width, height, 0x00480000, 0x00480000, 0, 1)
        + bytes(32)
        + struct.pack(">Hh", 0x18, -1)
    )
    return box(b"avc1", fields, config or b"")


def mp4a(rate: int) -> bytes:
    return box(
        b"mp4a",
        bytes(6),
        struct.pack(">H", 1),
        bytes(8),
        struct.pack(">HHHHI", 2, 16, 0, 0, rate << 16),
    )


def nal(header: int, tag: str) -> bytes:
    payload = bytes([header]) + f"W7 synthetic {tag}".encode()
    return struct.pack(">I", len(payload)) + payload


def avc_samples(tag: str, n: int, idr: set[int]) -> list[bytes]:
    return [nal(0x65 if i in idr else 0x41, f"{tag} {i:03d}") for i in range(n)]


# -- tracks and the file ------------------------------------------------------------------------


@dataclass
class Track:
    handler: bytes
    timescale: int
    samples: list[bytes]
    deltas: list[int]
    entries: list[bytes]
    runs: list[tuple[int, int, int]]
    """stsc: (first chunk, samples per chunk, sample description index)."""
    chunks: list[int]
    """Samples per chunk, consistent with `runs`."""
    edits: list[tuple[int, int, int, int]] | None = None
    stss: list[int] | None = None
    offset_shift: int = 0
    width: int = 64
    height: int = 48


def _stbl(t: Track, offsets: list[int]) -> bytes:
    parts = [full(b"stsd", 0, 0, struct.pack(">I", len(t.entries)), *t.entries)]
    parts.append(
        full(
            b"stts",
            0,
            0,
            struct.pack(">I", len(t.deltas)),
            *(struct.pack(">II", 1, d) for d in t.deltas),
        )
    )
    if t.stss is not None:
        parts.append(
            full(
                b"stss",
                0,
                0,
                struct.pack(">I", len(t.stss)),
                *(struct.pack(">I", n) for n in t.stss),
            )
        )
    sizes = [len(s) for s in t.samples]
    parts.append(
        full(
            b"stsz", 0, 0, struct.pack(">II", 0, len(sizes)), *(struct.pack(">I", s) for s in sizes)
        )
    )
    parts.append(
        full(
            b"stsc",
            0,
            0,
            struct.pack(">I", len(t.runs)),
            *(struct.pack(">III", *r) for r in t.runs),
        )
    )
    parts.append(
        full(
            b"stco",
            0,
            0,
            struct.pack(">I", len(offsets)),
            *(struct.pack(">I", o + t.offset_shift) for o in offsets),
        )
    )
    return box(b"stbl", *parts)


def _trak(t: Track, track_id: int, offsets: list[int]) -> bytes:
    media = sum(t.deltas)
    vide = t.handler == b"vide"
    tkhd = full(
        b"tkhd",
        0,
        3,
        struct.pack(
            ">IIIII", CREATION, CREATION, track_id, 0, media * MOVIE_TIMESCALE // t.timescale
        ),
        bytes(8),
        struct.pack(">hhhH", 0, 0, 0 if vide else 0x0100, 0),
        struct.pack(">9I", 0x00010000, 0, 0, 0, 0x00010000, 0, 0, 0, 0x40000000),
        struct.pack(">II", t.width << 16 if vide else 0, t.height << 16 if vide else 0),
    )
    parts = [tkhd]
    if t.edits is not None:
        parts.append(
            box(
                b"edts",
                full(
                    b"elst",
                    0,
                    0,
                    struct.pack(">I", len(t.edits)),
                    *(struct.pack(">IihH", *e) for e in t.edits),
                ),
            )
        )
    # language "und" packed as three 5-bit letters
    und = ((ord("u") - 0x60) << 10) | ((ord("n") - 0x60) << 5) | (ord("d") - 0x60)
    mdhd = full(
        b"mdhd", 0, 0, struct.pack(">IIIIHH", CREATION, CREATION, t.timescale, media, und, 0)
    )
    hdlr = full(b"hdlr", 0, 0, struct.pack(">I", 0), t.handler, bytes(12), b"synthetic\x00")
    head = full(b"vmhd", 0, 1, bytes(8)) if vide else full(b"smhd", 0, 0, bytes(4))
    dinf = box(b"dinf", full(b"dref", 0, 0, struct.pack(">I", 1), full(b"url ", 0, 1)))
    parts.append(box(b"mdia", mdhd, hdlr, box(b"minf", head, dinf, _stbl(t, offsets))))
    return box(b"trak", *parts)


def _moov(tracks: list[Track], chunk_offsets: list[list[int]]) -> bytes:
    mvhd = full(
        b"mvhd",
        0,
        0,
        struct.pack(">IIII", CREATION, CREATION, MOVIE_TIMESCALE, 0),
        struct.pack(">IH", 0x00010000, 0x0100),
        bytes(10),
        struct.pack(">9I", 0x00010000, 0, 0, 0, 0x00010000, 0, 0, 0, 0x40000000),
        bytes(24),
        struct.pack(">I", len(tracks) + 1),
    )
    return box(b"moov", mvhd, *(_trak(t, i + 1, chunk_offsets[i]) for i, t in enumerate(tracks)))


def mp4(
    tracks: list[Track], *, brand: bytes = b"isom", moov_first: bool = True
) -> tuple[bytes, list[list[int]]]:
    """The file, and each track's sample offsets in decode order (where the writer put them)."""
    ftyp = box(b"ftyp", brand, struct.pack(">I", 0x200), b"isom", b"iso2", b"avc1", b"mp41")
    payload = b"".join(b"".join(t.samples) for t in tracks)
    size_moov = len(_moov(tracks, [[0] * len(t.chunks) for t in tracks]))
    data_at = len(ftyp) + (size_moov if moov_first else 0) + 8
    chunk_offsets: list[list[int]] = []
    sample_offsets: list[list[int]] = []
    pos = data_at
    for t in tracks:
        chunks, samples, k = [], [], 0
        for per in t.chunks:
            chunks.append(pos)
            for s in t.samples[k : k + per]:
                samples.append(pos)
                pos += len(s)
            k += per
        chunk_offsets.append(chunks)
        sample_offsets.append(samples)
    moov = _moov(tracks, chunk_offsets)
    mdat = box(b"mdat", payload)
    return (ftyp + moov + mdat if moov_first else ftyp + mdat + moov), sample_offsets


def _video(tag: str, ts: int, deltas: list[int], idr: set[int], **kw: Any) -> Track:
    n = len(deltas)
    return Track(
        b"vide",
        ts,
        kw.pop("samples", None) or avc_samples(tag, n, idr),
        deltas,
        kw.pop("entries", None) or [avc1(64, 48, avcc(100, 31))],
        kw.pop("runs", None) or [(1, n, 1)],
        kw.pop("chunks", None) or [n],
        stss=kw.pop("stss", sorted(i + 1 for i in idr)),
        **kw,
    )


AUDIO = Track(
    b"soun",
    48000,
    [b"W7 synthetic audio frame " + bytes([65 + i]) * 8 for i in range(4)],
    [1024] * 4,
    [mp4a(48000)],
    [(1, 4, 1)],
    [4],
)
ORIGINAL = avc_samples("original", 8, {0, 4})

# -- scenarios ----------------------------------------------------------------------------------


def scenarios() -> list[tuple[str, str, dict[str, Any] | None, bytes, dict[int, list[int]]]]:
    out = []

    def add(
        label: str, name: str, decl: dict[str, Any] | None, tracks: list[Track], **kw: Any
    ) -> None:
        data, offs = mp4(tracks, **kw)
        video = {
            i: o for i, (t, o) in enumerate(zip(tracks, offs, strict=True)) if t.handler == b"vide"
        }
        out.append((label, name, decl, data, video))

    add(
        "E1",
        "avc-original.mp4",
        None,
        [AUDIO, _video("original", 30000, [1001] * 8, {0, 4}, samples=ORIGINAL)],
    )
    add(
        "E2",
        "avc-remux.mp4",
        {"transcode_of": "E1"},
        [_video("original", 90000, [3003] * 8, {0, 4}, samples=ORIGINAL)],
        brand=b"mp42",
        moov_first=False,
    )
    add(
        "E3",
        "avc-vfr-gap.mp4",
        None,
        [_video("vfr", 30000, [1001, 1001, 2002, 1001, 1001, 1001, 5005, 1001], {0})],
    )
    add(
        "E4",
        "codec-change.mp4",
        None,
        [
            _video(
                "change",
                30000,
                [1001] * 8,
                {0, 4},
                entries=[avc1(64, 48, avcc(66, 30)), avc1(128, 96, avcc(100, 31))],
                runs=[(1, 4, 1), (2, 4, 2)],
                chunks=[4, 4],
            )
        ],
    )
    # empty edit 0.1 s (60/600); media 0 for 4/30 s (80/600); media 6000 (6/30 s) for 4/30 s
    add(
        "E5",
        "two-edits.mp4",
        None,
        [
            _video(
                "edits",
                30000,
                [1000] * 10,
                {0, 6},
                edits=[(60, -1, 1, 0), (80, 0, 1, 0), (80, 6000, 1, 0)],
            )
        ],
    )
    add(
        "E6",
        "corrupt-track.mp4",
        None,
        [AUDIO, _video("corrupt", 30000, [1001] * 6, {0}, offset_shift=100_000)],
    )
    framing = avc_samples("framing", 6, {0, 5})
    framing[2] = struct.pack(">I", 200) + framing[2][4:]  # the prefix claims more than the sample
    add(
        "E7",
        "framing-warnings.mp4",
        None,
        [_video("framing", 30000, [1001] * 6, {0, 5}, samples=framing, stss=[1, 4])],
    )
    return out


# -- the oracle (hand-derived) ------------------------------------------------------------------


def _f(display: int | None, decode: int, pts: int | None) -> dict[str, Any]:
    return {"display_index": display, "decode_index": decode, "pts": pts}


EXPECTED: dict[str, dict[str, Any]] = {
    "E1": {
        "container": {
            "major_brand": "isom",
            "moov_before_mdat": True,
            "n_mdat": 1,
            "creation_time": CREATION,
            "creation_time_text": CREATION_TEXT,
        },
        "tracks": [
            {
                "stream_index": 0,
                "handler": "soun",
                "status": "readable",
                "reasons": [],
                "codecs": ["mp4a"],
            },
            {
                "stream_index": 1,
                "handler": "vide",
                "status": "readable",
                "reasons": [],
                "codecs": ["avc1"],
                "timing_status": "available",
                "profile_level": [[100, 31]],
                "language": "und",
            },
        ],
        "warnings": [],
        "streams": [[0, "withheld", "not_video_track"], [1, "listed", None]],
        "candidates": [],
        "frames": {"1": [[k, k, 1001 * k] for k in range(8)]},
    },
    "E2": {
        "container": {"major_brand": "mp42", "moov_before_mdat": False, "n_mdat": 1},
        "tracks": [
            {
                "stream_index": 0,
                "handler": "vide",
                "status": "readable",
                "reasons": [],
                "codecs": ["avc1"],
                "timing_status": "available",
            }
        ],
        "warnings": [],
        "streams": [[0, "listed", None]],
        "candidates": [],
        "frames": {"0": [[k, k, 3003 * k] for k in range(8)]},
        # same coded bytes as E1 stream 1, in the same order
        "same_samples_as": ["E1", 1],
    },
    "E3": {
        "tracks": [
            {
                "stream_index": 0,
                "handler": "vide",
                "status": "readable",
                "reasons": [],
                "codecs": ["avc1"],
                "timing_status": "available",
            }
        ],
        "warnings": [],
        "streams": [[0, "listed", None]],
        # modal interval 1001; display frame 6 is shown 5005 > 2 x 1001
        "candidates": [
            {
                "kind": "long_interval",
                "stream_index": 0,
                "before": _f(6, 6, 7007),
                "after": _f(7, 7, 12012),
                "start_pts": 7007,
                "end_pts": 12012,
                "length_seconds": "1001/6000",
                "time_base": [1, 30000],
            },
        ],
        "frames": {
            "0": [
                [0, 0, 0],
                [1, 1, 1001],
                [2, 2, 2002],
                [3, 3, 4004],
                [4, 4, 5005],
                [5, 5, 6006],
                [6, 6, 7007],
                [7, 7, 12012],
            ]
        },
    },
    "E4": {
        "tracks": [
            {
                "stream_index": 0,
                "handler": "vide",
                "status": "readable",
                "reasons": [],
                "codecs": ["avc1", "avc1"],
                "timing_status": "available",
                "profile_level": [[66, 30], [100, 31]],
                "entry_samples": [[4, 0], [4, 4]],
                "entry_sizes": [[64, 48], [128, 96]],
            }
        ],
        "warnings": [
            {
                "code": "multiple_sample_descriptions",
                "level": "note",
                "stream_index": 0,
                "count": 2,
                "first_decode_index": None,
            }
        ],
        "streams": [[0, "listed", None]],
        "candidates": [
            {
                "kind": "sample_description_change",
                "stream_index": 0,
                "before": _f(3, 3, 3003),
                "after": _f(4, 4, 4004),
                "start_pts": 4004,
                "end_pts": 4004,
                "length_seconds": None,
                "detail": "avc1#1 -> avc1#2",
                "time_base": [1, 30000],
            },
        ],
        "frames": {"0": [[k, k, 1001 * k] for k in range(8)]},
    },
    "E5": {
        "tracks": [
            {
                "stream_index": 0,
                "handler": "vide",
                "status": "readable",
                "reasons": [],
                "codecs": ["avc1"],
                "timing_status": "available",
            }
        ],
        "warnings": [],
        "streams": [[0, "listed", None]],
        # empty edit: 0 .. 3000 (0.1 s); frames 0-3 at 3000..6000; frames 6-9 at 7000..10000.
        # The second media edit starts at media 6/30 s where the first ended at 4/30 s: 1/15 s.
        "candidates": [
            {
                "kind": "empty_edit",
                "stream_index": 0,
                "before": None,
                "after": _f(0, 0, 3000),
                "start_pts": 0,
                "end_pts": 3000,
                "length_seconds": "1/10",
                "time_base": [1, 30000],
            },
            {
                "kind": "edit_boundary",
                "stream_index": 0,
                "before": _f(3, 3, 6000),
                "after": _f(4, 6, 7000),
                "start_pts": 7000,
                "end_pts": 7000,
                "length_seconds": "1/15",
                "time_base": [1, 30000],
            },
        ],
        "frames": {
            "0": [
                [0, 0, 3000],
                [1, 1, 4000],
                [2, 2, 5000],
                [3, 3, 6000],
                [4, 6, 7000],
                [5, 7, 8000],
                [6, 8, 9000],
                [7, 9, 10000],
            ]
        },
    },
    "E6": {
        "tracks": [
            {
                "stream_index": 0,
                "handler": "soun",
                "status": "readable",
                "reasons": [],
                "codecs": ["mp4a"],
            },
            {
                "stream_index": 1,
                "handler": "vide",
                "status": "failed",
                "reasons": ["sample_outside_file"],
                "codecs": ["avc1"],
                "timing_status": "unavailable",
            },
        ],
        "timing_reasons": {"1": ["track_tables_malformed"]},
        "warnings": [],
        "streams": [[0, "withheld", "not_video_track"], [1, "withheld", "track_failed"]],
        "candidates": [],
        "frames": {},
    },
    "E7": {
        "tracks": [
            {
                "stream_index": 0,
                "handler": "vide",
                "status": "readable",
                "reasons": [],
                "codecs": ["avc1"],
                "timing_status": "available",
            }
        ],
        # decode 2: the prefix (200) overruns the sample; decode 3 is flagged sync but non-IDR;
        # decode 5 is IDR but not flagged sync
        "warnings": [
            {
                "code": "nal_length_mismatch",
                "level": "warning",
                "stream_index": 0,
                "count": 1,
                "first_decode_index": 2,
            },
            {
                "code": "sync_flag_disagrees",
                "level": "warning",
                "stream_index": 0,
                "count": 2,
                "first_decode_index": 3,
            },
        ],
        "streams": [[0, "listed", None]],
        "candidates": [],
        "frames": {"0": [[k, k, 1001 * k] for k in range(6)]},
    },
}

EXPLANATIONS = {
    "long_interval": [
        "frames_not_captured",
        "variable_rate_encoding",
        "recording_paused",
        "frames_removed_after_recording",
    ],
    "empty_edit": ["start_aligned_by_muxer", "segment_removed_after_recording"],
    "edit_boundary": [
        "trimmed_by_editing_tool",
        "segments_joined_by_device",
        "encoder_priming_adjustment",
    ],
    "sample_description_change": [
        "encoder_reconfigured",
        "recordings_concatenated",
        "description_rewritten_by_remux",
    ],
}


def build() -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    exhibits = []
    offsets: dict[str, dict[str, list[int]]] = {}
    for label, name, decl, data, video in scenarios():
        out[name] = data
        exhibits.append(
            {"file_id": label, "filename": name, "reader": "mp4_timing", "declaration": decl}
        )
        offsets[label] = {str(k): v for k, v in video.items()}
    expected = {
        "note": "Synthetic video-structure oracle. Hand-derived: scripts/make_video_structure.py.",
        "exhibits": exhibits,
        "expected": EXPECTED,
        "explanations": EXPLANATIONS,
        "sample_offsets": offsets,
    }
    out["expected.json"] = (json.dumps(expected, indent=2, sort_keys=True) + "\n").encode()
    return out


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    files = build()
    for name, data in files.items():
        (OUT / name).write_bytes(data)
    print(f"wrote {len(files)} files to {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
