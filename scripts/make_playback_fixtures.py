"""FF03 media playback fixtures (SYNTHETIC ONLY). Deterministic, standard library only.

    uv run python scripts/make_playback_fixtures.py            # committed fixtures
    uv run python scripts/make_playback_fixtures.py --long OUT # the long clip (not committed)

The coded samples come from `tests/fixtures/synthetic_only/playback/seed/` (browser WebCodecs
output of a drawn test pattern and a tone, `scripts/make_playback_seed.mjs`). This script only
muxes them into MP4 files with its own box writer (moov before mdat, one chunk per track). It
shares no code with the reader (`ryuzaki_core.ingest.mp4_timing`) or the playback profile.

`expected.json` is the oracle: every time, PTS and reason in it is written by hand below from the
construction, never computed by the reader.

Exhibits (upload in this order so the labels match):
- E1 short-av.mp4       3 s: H.264 320x180 at 10 fps (time base 1/90000, 9000 per frame) as
                        stream 0 and AAC-LC 48 kHz mono as stream 1 (1/48000, 1024 per frame).
- E2 vfr.mp4            the first 30 coded frames at a variable frame rate (durations below).
- E3 hevc-original.mp4  an `hvc1` (HEVC) sample entry with E1's video timing; the samples are
                        placeholders. HEVC is not in the declared playback set.
- E4 proxy-h264.mp4     E1's H.264 frames at time base 1/1000 (100 per frame), declared a
                        transcode of E3: the documented proxy for E3.
- E5 truncated.mp4      E1 cut inside its media data (mdat header rewritten to what remains): the
                        boxes are whole, the sample tables point past the end of the file.
- E6 cut-header.mp4     E1's first 600 bytes: no complete movie box, so it is not read as video.
- long.mp4 (--long)     480 s: the 100 seed frames repeated 48 times at 10 fps, ~18 MB.
"""

from __future__ import annotations

import argparse
import json
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures" / "synthetic_only" / "playback"
SEED = OUT / "seed"
MOVIE_TIMESCALE = 1000
VFR_DURATIONS = [9000, 9000, 4500, 4500, 13500, 9000, 6000, 6000, 6000, 9000] * 3
"""E2's per-frame durations at 1/90000 (30 frames): 229500 units = 2.55 s, four rates."""
LONG_REPEATS = 48


def box(typ: bytes, *parts: bytes) -> bytes:
    body = b"".join(parts)
    return struct.pack(">I4s", 8 + len(body), typ) + body


def full(typ: bytes, version: int, flags: int, *parts: bytes) -> bytes:
    return box(typ, struct.pack(">I", (version << 24) | flags), *parts)


MATRIX = struct.pack(">9I", 0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)


@dataclass
class Track:
    handler: bytes  # b"vide" | b"soun"
    codec: bytes  # sample entry four-character code
    timescale: int
    samples: list[bytes]
    durations: list[int]
    keys: list[bool] | None = None
    config: bytes = b""  # avcC body, or the AAC AudioSpecificConfig
    width: int = 320
    height: int = 180
    rate: int = 48000

    @property
    def duration(self) -> int:
        return sum(self.durations)


def _esds(asc: bytes) -> bytes:
    dsi = bytes([0x05, len(asc)]) + asc
    dcd_body = bytes([0x40, 0x15]) + bytes(3) + struct.pack(">II", 128000, 64000) + dsi
    dcd = bytes([0x04, len(dcd_body)]) + dcd_body
    sl = bytes([0x06, 0x01, 0x02])
    es_body = struct.pack(">HB", 1, 0) + dcd + sl
    return full(b"esds", 0, 0, bytes([0x03, len(es_body)]) + es_body)


def _sample_entry(t: Track) -> bytes:
    head = bytes(6) + struct.pack(">H", 1)
    if t.handler == b"vide":
        body = (
            head
            + bytes(16)
            + struct.pack(">HHIIIH", t.width, t.height, 0x00480000, 0x00480000, 0, 1)
            + bytes(32)
            + struct.pack(">Hh", 0x18, -1)
        )
        if t.codec == b"avc1":
            body += box(b"avcC", t.config)
        return box(t.codec, body)
    body = head + bytes(8) + struct.pack(">HHHHI", 1, 16, 0, 0, t.rate << 16) + _esds(t.config)
    return box(t.codec, body)


def _stts(durations: list[int]) -> bytes:
    runs: list[list[int]] = []
    for d in durations:
        if runs and runs[-1][1] == d:
            runs[-1][0] += 1
        else:
            runs.append([1, d])
    return full(
        b"stts", 0, 0, struct.pack(">I", len(runs)), *(struct.pack(">II", *r) for r in runs)
    )


def _trak(t: Track, track_id: int, offset: int) -> bytes:
    n = len(t.samples)
    movie_dur = t.duration * MOVIE_TIMESCALE // t.timescale
    stbl = [
        full(b"stsd", 0, 0, struct.pack(">I", 1), _sample_entry(t)),
        _stts(t.durations),
    ]
    if t.keys is not None and not all(t.keys):
        ks = [i + 1 for i, k in enumerate(t.keys) if k]
        stbl.append(
            full(b"stss", 0, 0, struct.pack(">I", len(ks)), *(struct.pack(">I", k) for k in ks))
        )
    stbl += [
        full(
            b"stsz", 0, 0, struct.pack(">II", 0, n), *(struct.pack(">I", len(s)) for s in t.samples)
        ),
        full(b"stsc", 0, 0, struct.pack(">IIII", 1, 1, n, 1)),
        full(b"stco", 0, 0, struct.pack(">II", 1, offset)),
    ]
    video = t.handler == b"vide"
    media_header = full(b"vmhd", 0, 1, bytes(8)) if video else full(b"smhd", 0, 0, bytes(4))
    dinf = box(b"dinf", full(b"dref", 0, 0, struct.pack(">I", 1), full(b"url ", 0, 1)))
    tkhd = full(
        b"tkhd",
        0,
        3,
        struct.pack(">IIII", 0, 0, track_id, 0),
        struct.pack(">I", movie_dur),
        bytes(8),
        struct.pack(">hhhH", 0, 0, 0 if video else 0x0100, 0),
        MATRIX,
        struct.pack(">II", (t.width << 16) if video else 0, (t.height << 16) if video else 0),
    )
    mdhd = full(b"mdhd", 0, 0, struct.pack(">IIIIHH", 0, 0, t.timescale, t.duration, 0x55C4, 0))
    hdlr = full(b"hdlr", 0, 0, bytes(4), t.handler, bytes(12), b"\0")
    minf = box(b"minf", media_header, dinf, box(b"stbl", *stbl))
    return box(b"trak", tkhd, box(b"mdia", mdhd, hdlr, minf))


def mp4(tracks: list[Track]) -> bytes:
    ftyp = box(b"ftyp", b"isom", struct.pack(">I", 512), b"isomiso2avc1mp41")
    dur = max(t.duration * MOVIE_TIMESCALE // t.timescale for t in tracks)

    def moov(offsets: list[int]) -> bytes:
        mvhd = full(
            b"mvhd",
            0,
            0,
            struct.pack(">IIII", 0, 0, MOVIE_TIMESCALE, dur),
            struct.pack(">IH", 0x10000, 0x0100),
            bytes(10),
            MATRIX,
            bytes(24),
            struct.pack(">I", len(tracks) + 1),
        )
        return box(
            b"moov",
            mvhd,
            *(_trak(t, i + 1, o) for i, (t, o) in enumerate(zip(tracks, offsets, strict=True))),
        )

    size = len(moov([0] * len(tracks)))
    pos = len(ftyp) + size + 8
    offsets = []
    for t in tracks:
        offsets.append(pos)
        pos += sum(len(s) for s in t.samples)
    mdat = box(b"mdat", *(s for t in tracks for s in t.samples))
    return ftyp + moov(offsets) + mdat


# -- seed -------------------------------------------------------------------------------------


def seed() -> dict[str, Any]:
    meta: dict[str, Any] = json.loads((SEED / "seed.json").read_text())
    vbytes = (SEED / "video.avc").read_bytes()
    abytes = (SEED / "audio.aac").read_bytes()

    def split(data: bytes, sizes: list[int]) -> list[bytes]:
        out, pos = [], 0
        for n in sizes:
            out.append(data[pos : pos + n])
            pos += n
        assert pos == len(data)
        return out

    meta["video"] = split(vbytes, meta["video_sizes"])
    meta["audio"] = split(abytes, meta["audio_sizes"])
    return meta


def _video(
    s: dict[str, Any], frames: range, timescale: int, durations: list[int], codec: bytes = b"avc1"
) -> Track:
    samples = [s["video"][i % 100] for i in frames]
    if codec != b"avc1":
        samples = [f"HEVC placeholder {i:04d}".encode() for i in frames]
    return Track(
        b"vide",
        codec,
        timescale,
        samples,
        durations,
        keys=[s["video_keys"][i % 100] for i in frames],
        config=bytes.fromhex(s["avcC"]),
        width=s["width"],
        height=s["height"],
    )


def _audio(s: dict[str, Any]) -> Track:
    return Track(
        b"soun",
        b"mp4a",
        s["audio_rate"],
        s["audio"],
        [s["audio_frame_samples"]] * len(s["audio"]),
        config=bytes.fromhex(s["aac_asc"]),
    )


def _truncated(data: bytes) -> bytes:
    """Cut inside the media data, with the mdat header rewritten to the bytes that remain: the
    boxes are whole, but the sample tables point past the end of the file."""
    cut = data[: len(data) // 2]
    at = cut.rindex(b"mdat") - 4
    return cut[:at] + struct.pack(">I", len(cut) - at) + cut[at + 4 :]


def build() -> dict[str, bytes]:
    s = seed()
    short = mp4([_video(s, range(30), 90000, [9000] * 30), _audio(s)])
    return {
        "short-av.mp4": short,
        "vfr.mp4": mp4([_video(s, range(30), 90000, VFR_DURATIONS)]),
        "hevc-original.mp4": mp4([_video(s, range(30), 90000, [9000] * 30, codec=b"hvc1")]),
        "proxy-h264.mp4": mp4([_video(s, range(30), 1000, [100] * 30)]),
        "truncated.mp4": _truncated(short),
        "cut-header.mp4": short[:600],
    }


def build_long() -> bytes:
    s = seed()
    n = 100 * LONG_REPEATS
    return mp4([_video(s, range(n), 90000, [9000] * n)])


def expected() -> dict[str, Any]:
    return {
        "note": "Hand-written from the construction; never computed by the reader.",
        "exhibits": [
            {"file_id": "E1", "filename": "short-av.mp4", "declaration": None},
            {"file_id": "E2", "filename": "vfr.mp4", "declaration": None},
            {"file_id": "E3", "filename": "hevc-original.mp4", "declaration": None},
            {"file_id": "E4", "filename": "proxy-h264.mp4", "declaration": {"transcode_of": "E3"}},
            {"file_id": "E5", "filename": "truncated.mp4", "declaration": None},
            {"file_id": "E6", "filename": "cut-header.mp4", "declaration": None},
        ],
        "short": {
            "file_id": "E1",
            "video_stream": 0,
            "audio_stream": 1,
            "time_base_den": 90000,
            "cited_pts": 153000,
            "cited_seconds": "17/10",
            "audio_codec": "mp4a",
            "playable": True,
        },
        "vfr": {
            "file_id": "E2",
            "cited_display_index": 17,
            "cited_pts": 132000,  # 76500 for frames 0-9, then 9000+9000+4500+4500+13500+9000+6000
            "cited_seconds": "22/15",
            "time_base_den": 90000,
        },
        "unsupported_codec": {
            "file_id": "E3",
            "codec": "hvc1",
            "reason": "codec_not_in_playback_set",
        },
        "proxy": {
            "file_id": "E4",
            "original_file_id": "E3",
            "original_pts": 153000,
            "proxy_pts": 1700,
            "proxy_time_base_den": 1000,
            "seconds": "17/10",
            "match": "exact",
        },
        "truncated": {"file_id": "E5", "reason": "sample_data_outside_file"},
        "cut_header": {"file_id": "E6", "kind": "unsupported"},
        "long": {
            "frames": 100 * LONG_REPEATS,
            "time_base_den": 90000,
            "seconds": 480,
            "cited_pts": 9000 * 4321,
            "cited_seconds": "4321/10",
        },
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--long", type=Path, help="write the long clip here instead")
    args = ap.parse_args()
    if args.long:
        args.long.write_bytes(build_long())
        return
    OUT.mkdir(parents=True, exist_ok=True)
    for name, data in build().items():
        (OUT / name).write_bytes(data)
    (OUT / "expected.json").write_text(json.dumps(expected(), indent=1) + "\n")


if __name__ == "__main__":
    main()
