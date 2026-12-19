"""BT02 video-timing oracle (SYNTHETIC ONLY). Deterministic, standard library only.

    uv run python scripts/make_video_timing.py
    # -> tests/fixtures/synthetic_only/video_timing/

A minimal MP4 box writer builds files whose presentation is known by construction: no codec
data (each "frame" is a short labelled byte string under an `avc1` sample entry without
`avcC`), so nothing can be decoded and nothing needs to be. The writer here shares no code with
the reader (`textstyle_core.ingest.mp4_timing`).

`expected.json` is the oracle. Every expected presentation time, display order, gap, status,
reason and frame correspondence in it is written by hand below (derived on paper from the
scenario), never computed by the reader.

Exhibits (upload in this order so the labels match; `declaration` as given):
- E1 original-vfr.mp4         stream 0 audio, stream 1 video at 1/90000, variable frame rate,
                              one long interval (missing frames), sync samples 1 and 7.
- E2 remux.mp4                the same coded samples (same bytes) re-muxed at 1/180000 with a
                              one-entry edit list; declared transcode of E1.
- E3 transcode-15fps.mp4      re-encoded at 15 fps (1/15000), B-frame reordering (ctts) and an
                              edit list removing the composition delay; declared transcode of
                              E1: drops, a duplicated original, in-frame offsets, one frame
                              after the original ends.
- E4 duplicate-pts.mp4        two samples with the same presentation time -> ambiguous.
- E5 absent-timestamps.mp4    no decode-time table (stts) -> unavailable.
- E6 missing-ctts.mp4         a composition shift box (cslg), no composition offsets -> ambiguous.
- E7 broken-edit.mp4          an edit at rate 2 -> unavailable.
- E8 transcode-of-absent.mp4  a valid stream declared a transcode of E5 -> correspondence withheld.
"""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures" / "synthetic_only" / "video_timing"
MOVIE_TIMESCALE = 600

# -- box writer -------------------------------------------------------------------------------


def box(typ: bytes, *parts: bytes) -> bytes:
    body = b"".join(parts)
    return struct.pack(">I4s", 8 + len(body), typ) + body


def full(typ: bytes, version: int, flags: int, *parts: bytes) -> bytes:
    return box(typ, struct.pack(">I", (version << 24) | flags), *parts)


@dataclass
class Track:
    handler: bytes
    timescale: int
    samples: list[bytes]
    stts: list[tuple[int, int]] | None
    ctts: list[tuple[int, int]] | None = None
    ctts_version: int = 0
    edits: list[tuple[int, int, int, int]] | None = None
    """(segment_duration in the movie timescale, media_time, rate_integer, rate_fraction)"""
    elst_version: int = 0
    stss: list[int] | None = None
    cslg: bool = False
    width: int = 64
    height: int = 48
    extra_stbl: list[bytes] = field(default_factory=list)


def _sample_entry(t: Track) -> bytes:
    if t.handler == b"vide":
        body = (
            bytes(6)
            + struct.pack(">H", 1)
            + bytes(16)
            + struct.pack(">HHIIIH", t.width, t.height, 0x00480000, 0x00480000, 0, 1)
            + bytes(32)
            + struct.pack(">Hh", 0x18, -1)
        )
        return box(b"avc1", body)
    body = (
        bytes(6)
        + struct.pack(">H", 1)
        + bytes(8)
        + struct.pack(">HHHHI", 2, 16, 0, 0, t.timescale << 16)
    )
    return box(b"mp4a", body)


def _stbl(t: Track, chunk_offset: int) -> bytes:
    parts = [full(b"stsd", 0, 0, struct.pack(">I", 1), _sample_entry(t))]
    if t.stts is not None:
        parts.append(
            full(
                b"stts",
                0,
                0,
                struct.pack(">I", len(t.stts)),
                *(struct.pack(">II", c, d) for c, d in t.stts),
            )
        )
    if t.ctts is not None:
        fmt = ">II" if t.ctts_version == 0 else ">Ii"
        parts.append(
            full(
                b"ctts",
                t.ctts_version,
                0,
                struct.pack(">I", len(t.ctts)),
                *(struct.pack(fmt, c, o) for c, o in t.ctts),
            )
        )
    if t.cslg:
        parts.append(full(b"cslg", 0, 0, struct.pack(">iiiii", 0, 0, 0, 0, 0)))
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
    parts.append(full(b"stsc", 0, 0, struct.pack(">I", 1), struct.pack(">III", 1, len(sizes), 1)))
    parts.append(full(b"stco", 0, 0, struct.pack(">I", 1), struct.pack(">I", chunk_offset)))
    parts.extend(t.extra_stbl)
    return box(b"stbl", *parts)


def _duration(t: Track) -> int:
    return sum(c * d for c, d in t.stts or [])


def _trak(t: Track, track_id: int, chunk_offset: int) -> bytes:
    media_duration = _duration(t)
    movie_duration = media_duration * MOVIE_TIMESCALE // t.timescale
    tkhd = full(
        b"tkhd",
        0,
        3,
        struct.pack(">IIIII", 0, 0, track_id, 0, movie_duration),
        bytes(8),
        struct.pack(">hhhH", 0, 0, 0x0100 if t.handler == b"soun" else 0, 0),
        struct.pack(">9I", 0x00010000, 0, 0, 0, 0x00010000, 0, 0, 0, 0x40000000),
        struct.pack(
            ">II",
            t.width << 16 if t.handler == b"vide" else 0,
            t.height << 16 if t.handler == b"vide" else 0,
        ),
    )
    parts = [tkhd]
    if t.edits is not None:
        fmt = ">IihH" if t.elst_version == 0 else ">QqhH"
        parts.append(
            box(
                b"edts",
                full(
                    b"elst",
                    t.elst_version,
                    0,
                    struct.pack(">I", len(t.edits)),
                    *(struct.pack(fmt, *e) for e in t.edits),
                ),
            )
        )
    mdhd = full(b"mdhd", 0, 0, struct.pack(">IIIIHH", 0, 0, t.timescale, media_duration, 0x55C4, 0))
    hdlr = full(b"hdlr", 0, 0, struct.pack(">I", 0), t.handler, bytes(12), b"synthetic\x00")
    header = (
        full(b"vmhd", 0, 1, bytes(8)) if t.handler == b"vide" else full(b"smhd", 0, 0, bytes(4))
    )
    dinf = box(b"dinf", full(b"dref", 0, 0, struct.pack(">I", 1), full(b"url ", 0, 1)))
    minf = box(b"minf", header, dinf, _stbl(t, chunk_offset))
    parts.append(box(b"mdia", mdhd, hdlr, minf))
    return box(b"trak", *parts)


def mp4(tracks: list[Track], *, brand: bytes = b"isom") -> bytes:
    """ftyp, moov, mdat: one chunk per track, in track order."""
    ftyp = box(b"ftyp", brand, struct.pack(">I", 0x200), b"isom", b"iso2", b"avc1", b"mp41")

    def moov(offsets: list[int]) -> bytes:
        mvhd = full(
            b"mvhd",
            0,
            0,
            struct.pack(">IIII", 0, 0, MOVIE_TIMESCALE, 0),
            struct.pack(">IH", 0x00010000, 0x0100),
            bytes(10),
            struct.pack(">9I", 0x00010000, 0, 0, 0, 0x00010000, 0, 0, 0, 0x40000000),
            bytes(24),
            struct.pack(">I", len(tracks) + 1),
        )
        return box(b"moov", mvhd, *(_trak(t, i + 1, offsets[i]) for i, t in enumerate(tracks)))

    first = moov([0] * len(tracks))
    pos = len(ftyp) + len(first) + 8
    offsets = []
    for t in tracks:
        offsets.append(pos)
        pos += sum(len(s) for s in t.samples)
    payload = b"".join(b"".join(t.samples) for t in tracks)
    return ftyp + moov(offsets) + box(b"mdat", payload)


def frames(tag: str, n: int) -> list[bytes]:
    """n distinct synthetic sample payloads (not codec data)."""
    return [f"BT02 synthetic {tag} sample {i:03d} ".encode().ljust(48, b".") for i in range(n)]


# -- scenarios --------------------------------------------------------------------------------

# E1: original, variable frame rate at 1/90000. Decode = display order (no ctts).
ORIG_DELTAS = [3000, 3000, 3000, 6000, 3000, 3000, 4500, 4500, 3000, 15000, 3000, 3000]
ORIG_PTS = [0, 3000, 6000, 9000, 15000, 18000, 21000, 25500, 30000, 33000, 48000, 51000]
ORIG_SAMPLES = frames("original", 12)
AUDIO = Track(b"soun", 48000, frames("audio", 5), [(5, 1024)])

# E3: 15 fps at 1/15000, decode order I0 P3 B1 B2 P6 B4 B5 P9 B7 B8 (display indexes),
# composition delay 2000 removed by the edit list (media_time 2000).
TRANSCODE_DISPLAY_OF_DECODE = [0, 3, 1, 2, 6, 4, 5, 9, 7, 8]
TRANSCODE_CTTS = [2000, 4000, 1000, 1000, 4000, 1000, 1000, 4000, 1000, 1000]


def scenarios() -> list[tuple[str, str, dict[str, Any] | None, bytes]]:
    e1 = mp4(
        [AUDIO, Track(b"vide", 90000, ORIG_SAMPLES, [(1, d) for d in ORIG_DELTAS], stss=[1, 7])]
    )
    e2 = mp4(
        [
            Track(
                b"vide",
                180000,
                ORIG_SAMPLES,
                [(1, 2 * d) for d in ORIG_DELTAS],
                edits=[(360, 0, 1, 0)],  # 0.6 s at 1/600
                elst_version=1,
                stss=[1, 7],
            )
        ]
    )
    e3 = mp4(
        [
            Track(
                b"vide",
                15000,
                frames("transcode", 10),
                [(10, 1000)],
                ctts=[(1, o) for o in TRANSCODE_CTTS],
                edits=[(400, 2000, 1, 0)],  # 2/3 s at 1/600
                stss=[1],
            )
        ],
        brand=b"mp42",
    )
    e4 = mp4(
        [Track(b"vide", 30000, frames("dup", 6), [(6, 1001)], ctts=[(2, 0), (1, 1001), (3, 0)])]
    )
    e5 = mp4([Track(b"vide", 30000, frames("absent", 5), None, stss=[1])])
    e6 = mp4([Track(b"vide", 30000, frames("noctts", 6), [(6, 1001)], cslg=True)])
    e7 = mp4([Track(b"vide", 30000, frames("rate", 6), [(6, 1001)], edits=[(120, 0, 2, 0)])])
    e8 = mp4([Track(b"vide", 30000, frames("of-absent", 4), [(4, 1001)])])
    link = {"transcode_of": "E1"}
    return [
        ("E1", "original-vfr.mp4", None, e1),
        ("E2", "remux.mp4", link, e2),
        ("E3", "transcode-15fps.mp4", link, e3),
        ("E4", "duplicate-pts.mp4", None, e4),
        ("E5", "absent-timestamps.mp4", None, e5),
        ("E6", "missing-ctts.mp4", None, e6),
        ("E7", "broken-edit.mp4", None, e7),
        ("E8", "transcode-of-absent.mp4", {"transcode_of": "E5"}, e8),
    ]


# -- the oracle (hand-derived) ----------------------------------------------------------------

EXPECTED_STREAMS: dict[str, list[dict[str, Any]]] = {
    "E1": [
        {
            "stream_index": 0,
            "handler": "soun",
            "status": "unavailable",
            "reasons": ["not_video_track"],
        },
        {
            "stream_index": 1,
            "handler": "vide",
            "status": "available",
            "reasons": [],
            "time_base": [1, 90000],
            "pts_in_display_order": ORIG_PTS,
            "decode_index_in_display_order": list(range(12)),
            "end_pts": 54000,
            "variable_frame_rate": True,
            "reordered": False,
            "sync_decode_indexes": [0, 6],
            # frame 9 is shown 15000/90000 s, more than twice the modal 3000
            "gaps": [
                {
                    "kind": "long_interval",
                    "after_display_index": 9,
                    "start_pts": 33000,
                    "end_pts": 48000,
                }
            ],
        },
    ],
    "E2": [
        {
            "stream_index": 0,
            "handler": "vide",
            "status": "available",
            "reasons": [],
            "time_base": [1, 180000],
            "pts_in_display_order": [2 * p for p in ORIG_PTS],
            "decode_index_in_display_order": list(range(12)),
            "end_pts": 108000,
            "variable_frame_rate": True,
            "reordered": False,
            "sync_decode_indexes": [0, 6],
            "gaps": [
                {
                    "kind": "long_interval",
                    "after_display_index": 9,
                    "start_pts": 66000,
                    "end_pts": 96000,
                }
            ],
        }
    ],
    "E3": [
        {
            "stream_index": 0,
            "handler": "vide",
            "status": "available",
            "reasons": [],
            "time_base": [1, 15000],
            "pts_in_display_order": [k * 1000 for k in range(10)],
            # display k is decode index d where TRANSCODE_DISPLAY_OF_DECODE[d] == k
            "decode_index_in_display_order": [0, 2, 3, 1, 5, 6, 4, 8, 9, 7],
            "end_pts": 10000,
            "variable_frame_rate": False,
            "reordered": True,
            "sync_decode_indexes": [0],
            "gaps": [],
        }
    ],
    "E4": [
        {
            "stream_index": 0,
            "handler": "vide",
            "status": "ambiguous",
            "reasons": ["duplicate_pts"],
            "gaps": None,
        }
    ],
    "E5": [
        {
            "stream_index": 0,
            "handler": "vide",
            "status": "unavailable",
            "reasons": ["stts_missing"],
            "gaps": None,
        }
    ],
    "E6": [
        {
            "stream_index": 0,
            "handler": "vide",
            "status": "ambiguous",
            "reasons": ["ctts_missing"],
            "gaps": None,
        }
    ],
    "E7": [
        {
            "stream_index": 0,
            "handler": "vide",
            "status": "unavailable",
            "reasons": ["edit_rate_unsupported"],
            "gaps": None,
        }
    ],
    "E8": [
        {
            "stream_index": 0,
            "handler": "vide",
            "status": "available",
            "reasons": [],
            "time_base": [1, 30000],
            "pts_in_display_order": [0, 1001, 2002, 3003],
            "decode_index_in_display_order": [0, 1, 2, 3],
            "end_pts": 4004,
            "variable_frame_rate": False,
            "reordered": False,
            "gaps": [],
        }
    ],
}

# Original E1 display intervals in seconds: 0, 1/30, 2/30, 3/30, 5/30, 6/30, 7/30, 8.5/30,
# 10/30, 11/30, 16/30, 17/30, ending 18/30.
EXPECTED_CORRESPONDENCE: dict[str, dict[str, Any]] = {
    "E2": {
        "original": "E1",
        "status": "available",
        "reasons": [],
        # [transcode display index, original display index or None, kind, same coded bytes]
        "matches": [[k, k, "exact", True] for k in range(12)],
        "dropped_original": [],
        "duplicated_original": [],
        "disagreements": ["time_base_differs"],
    },
    "E3": {
        "original": "E1",
        "status": "available",
        "reasons": [],
        # transcode frame k is at 2k/30 s
        "matches": [
            [0, 0, "exact", False],
            [1, 2, "exact", False],
            [2, 3, "within_frame", False],  # 4/30 in [3/30, 5/30)
            [3, 5, "exact", False],
            [4, 6, "within_frame", False],  # 8/30 in [7/30, 8.5/30)
            [5, 8, "exact", False],
            [6, 9, "within_frame", False],  # 12/30 in [11/30, 16/30)
            [7, 9, "within_frame", False],  # 14/30: the same original frame again
            [8, 10, "exact", False],
            [9, None, "unmatched", None],  # 18/30: the original has ended
        ],
        "dropped_original": [1, 4, 7, 11],
        "duplicated_original": [9],
        "disagreements": [
            "time_base_differs",
            "frame_count_differs",
            "presented_duration_differs",
            "time_offset_within_frame",
            "duplicated_original",
            "dropped_original",
            "unmatched_transcode",
            "coded_bytes_differ",
        ],
    },
    "E8": {"original": "E5", "status": "withheld", "reasons": ["original_timing_unavailable"]},
}

# The gate's drill-down: E3's display frame 6 (12/30 s) is shown over E1's frame 9.
DRILLDOWN = {
    "transcode": "E3",
    "transcode_display_index": 6,
    "transcode_pts": 6000,
    "original": "E1",
    "stream_index": 1,
    "pts": 33000,
    "time_base_num": 1,
    "time_base_den": 90000,
    "locator_key": "v1.33000",
}


def build() -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    exhibits = []
    for label, name, decl, data in scenarios():
        out[name] = data
        exhibits.append(
            {"file_id": label, "filename": name, "reader": "mp4_timing", "declaration": decl}
        )
    expected = {
        "note": "Synthetic BT02 oracle. Hand-derived; see scripts/make_video_timing.py.",
        "exhibits": exhibits,
        "streams": EXPECTED_STREAMS,
        "correspondence": EXPECTED_CORRESPONDENCE,
        "drilldown": DRILLDOWN,
    }
    out["expected.json"] = (json.dumps(expected, indent=2, sort_keys=True) + "\n").encode()
    return out


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, data in build().items():
        (OUT / name).write_bytes(data)
    print(f"wrote {len(build())} files to {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
