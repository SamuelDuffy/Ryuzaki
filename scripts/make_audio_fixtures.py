"""BT03 audio review fixtures (SYNTHETIC ONLY). Deterministic, standard library only.

    uv run python scripts/make_audio_fixtures.py
    # -> tests/fixtures/synthetic_only/audio_review/

Every file is generated tone or silence written by a minimal RIFF writer here (no code shared
with the reader, `ryuzaki_core.ingest.wav_audio`). No speech, no recorded sound.

`expected.json` is the oracle, written by hand below from the construction (never computed by
the reader). Square waves are used so every bucket's minimum, maximum and RMS are exact:

- E1 tone-16bit-mono.wav   8000 Hz, pcm_s16le, 1 channel, 8000 frames (1 s). A square wave of
                           +/-10000 (period 80 frames: 40 high, 40 low) except frames
                           [4000, 4400), which are 0 (a planted silent gap the examiner can mark).
                           RMS of a square bucket = 10000/32768; of the gap = 0.
- E2 stereo-24bit.wav      48000 Hz, pcm_s24le, 2 channels, 12000 frames (1/4 s). Left: +/-2^22
                           square (period 100). Right: constant -2^23 (full-scale negative, the
                           24-bit sign extension check).
- E3 float32-ext.wav       16000 Hz, WAVE_FORMAT_EXTENSIBLE with the IEEE float sub-format,
                           32-bit, 1 channel, 1600 frames. +/-0.5 square (period 16).
- E4 u8-mono.wav           11025 Hz, pcm_u8, 1 channel, 1103 frames. Bytes 0xC0/0x40 square
                           (period 10): +/-64 about the 128 centre.
- E5 adpcm.wav             a format chunk declaring IMA ADPCM (0x11): listed, not decoded.
- E6 truncated.wav         8000 Hz pcm_s16le mono whose data chunk declares 2000 bytes but the
                           file holds 1001 (500 whole frames and one stray byte), with a LIST
                           chunk before the data (listed by id only).
"""

from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures" / "synthetic_only" / "audio_review"
FLOAT_GUID_TAIL = bytes.fromhex("000000001000800000aa00389b71")


def chunk(cid: bytes, body: bytes, declared: int | None = None) -> bytes:
    size = len(body) if declared is None else declared
    pad = b"\x00" if len(body) % 2 and declared is None else b""
    return cid + struct.pack("<I", size) + body + pad


def riff(*chunks: bytes) -> bytes:
    body = b"WAVE" + b"".join(chunks)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def fmt_pcm(tag: int, channels: int, rate: int, bits: int) -> bytes:
    align = channels * bits // 8
    return chunk(b"fmt ", struct.pack("<HHIIHH", tag, channels, rate, rate * align, align, bits))


def square(n: int, period: int, hi: int, lo: int) -> list[int]:
    return [hi if (i % period) < period // 2 else lo for i in range(n)]


def e1() -> bytes:
    x = square(8000, 80, 10000, -10000)
    for i in range(4000, 4400):
        x[i] = 0
    return riff(fmt_pcm(1, 1, 8000, 16), chunk(b"data", struct.pack(f"<{len(x)}h", *x)))


def e2() -> bytes:
    left = square(12000, 100, 1 << 22, -(1 << 22))
    out = bytearray()
    for v in left:
        out += (v & 0xFFFFFF).to_bytes(3, "little")
        out += ((-(1 << 23)) & 0xFFFFFF).to_bytes(3, "little")
    return riff(fmt_pcm(1, 2, 48000, 24), chunk(b"data", bytes(out)))


def e3() -> bytes:
    rate, ch, bits = 16000, 1, 32
    align = ch * bits // 8
    fmt = struct.pack("<HHIIHH", 0xFFFE, ch, rate, rate * align, align, bits)
    fmt += struct.pack("<HHIH", 22, bits, 0x4, 0x0003) + FLOAT_GUID_TAIL
    x = [0.5 if (i % 16) < 8 else -0.5 for i in range(1600)]
    return riff(chunk(b"fmt ", fmt), chunk(b"data", struct.pack(f"<{len(x)}f", *x)))


def e4() -> bytes:
    x = bytes(0xC0 if (i % 10) < 5 else 0x40 for i in range(1103))
    return riff(fmt_pcm(1, 1, 11025, 8), chunk(b"data", x))


def e5() -> bytes:
    fmt = struct.pack("<HHIIHHHH", 0x11, 1, 8000, 4055, 256, 4, 2, 505)
    return riff(chunk(b"fmt ", fmt), chunk(b"data", bytes(512)))


def e6() -> bytes:
    info = b"INFOISFT" + struct.pack("<I", 10) + b"synthetic\x00"
    x = square(500, 20, 3000, -3000)
    body = struct.pack(f"<{len(x)}h", *x) + b"\x01"
    head = riff(fmt_pcm(1, 1, 8000, 16), chunk(b"LIST", info))
    data = chunk(b"data", body, declared=2000)
    total = head[8:] + data
    return b"RIFF" + struct.pack("<I", len(total)) + total


FULL16 = 32768
EXPECTED: dict[str, Any] = {
    "exhibits": [
        {"file_id": "E1", "filename": "tone-16bit-mono.wav"},
        {"file_id": "E2", "filename": "stereo-24bit.wav"},
        {"file_id": "E3", "filename": "float32-ext.wav"},
        {"file_id": "E4", "filename": "u8-mono.wav"},
        {"file_id": "E5", "filename": "adpcm.wav"},
        {"file_id": "E6", "filename": "truncated.wav"},
    ],
    "formats": {
        "E1": {
            "codec": "pcm_s16le",
            "format_tag": 1,
            "sample_rate": 8000,
            "channels": 1,
            "bits_per_sample": 16,
            "n_frames": 8000,
            "duration_seconds": "1/1",
            "waveform": "available",
            "reasons": [],
            "notes": [],
            "chunks": ["fmt ", "data"],
        },
        "E2": {
            "codec": "pcm_s24le",
            "format_tag": 1,
            "sample_rate": 48000,
            "channels": 2,
            "bits_per_sample": 24,
            "n_frames": 12000,
            "duration_seconds": "1/4",
            "waveform": "available",
            "reasons": [],
            "notes": [],
            "chunks": ["fmt ", "data"],
        },
        "E3": {
            "codec": "pcm_f32le",
            "format_tag": 65534,
            "subformat_tag": 3,
            "sample_rate": 16000,
            "channels": 1,
            "bits_per_sample": 32,
            "n_frames": 1600,
            "duration_seconds": "1/10",
            "waveform": "available",
            "reasons": [],
            "notes": [],
            "chunks": ["fmt ", "data"],
        },
        "E4": {
            "codec": "pcm_u8",
            "format_tag": 1,
            "sample_rate": 11025,
            "channels": 1,
            "bits_per_sample": 8,
            "n_frames": 1103,
            "duration_seconds": "1103/11025",
            "waveform": "available",
            "reasons": [],
            "notes": [],
            "chunks": ["fmt ", "data"],
        },
        "E5": {
            "codec": "adpcm_ima_wav",
            "format_tag": 17,
            "sample_rate": 8000,
            "channels": 1,
            "bits_per_sample": 4,
            "n_frames": None,
            "duration_seconds": None,
            "waveform": "unavailable",
            "reasons": ["codec_not_decoded"],
            "notes": [],
            "chunks": ["fmt ", "data"],
        },
        "E6": {
            "codec": "pcm_s16le",
            "format_tag": 1,
            "sample_rate": 8000,
            "channels": 1,
            "bits_per_sample": 16,
            "n_frames": 500,
            "duration_seconds": "1/16",
            "waveform": "available",
            "reasons": [],
            "notes": ["data_truncated", "partial_frame_ignored"],
            "chunks": ["fmt ", "LIST", "data"],
        },
    },
    # Overviews: (exhibit, start, end, buckets) -> per channel min, max, rms (rms rounded to 6).
    "overviews": [
        {
            "file_id": "E1",
            "sample_start": 0,
            "sample_end": 8000,
            "buckets": 20,
            "edges_step": 400,
            "min": [[-10000] * 10 + [0] + [-10000] * 9],
            "max": [[10000] * 10 + [0] + [10000] * 9],
            "rms": [[round(10000 / FULL16, 6)] * 10 + [0.0] + [round(10000 / FULL16, 6)] * 9],
        },
        {
            "file_id": "E1",
            "sample_start": 3990,
            "sample_end": 4010,
            "buckets": 20,
            "edges_step": 1,
            "min": [[-10000] * 10 + [0] * 10],
            "max": [[-10000] * 10 + [0] * 10],
            "rms": [[round(10000 / FULL16, 6)] * 10 + [0.0] * 10],
        },
        {
            "file_id": "E2",
            "sample_start": 0,
            "sample_end": 12000,
            "buckets": 4,
            "edges_step": 3000,
            "min": [[-(1 << 22)] * 4, [-(1 << 23)] * 4],
            "max": [[1 << 22] * 4, [-(1 << 23)] * 4],
            "rms": [[0.5] * 4, [1.0] * 4],
        },
        {
            "file_id": "E3",
            "sample_start": 0,
            "sample_end": 1600,
            "buckets": 10,
            "edges_step": 160,
            "min": [[-0.5] * 10],
            "max": [[0.5] * 10],
            "rms": [[0.5] * 10],
        },
        {
            "file_id": "E4",
            "sample_start": 0,
            "sample_end": 1100,
            "buckets": 11,
            "edges_step": 100,
            "min": [[-64] * 11],
            "max": [[64] * 11],
            "rms": [[0.5] * 11],
        },
    ],
    "gap": {"file_id": "E1", "sample_start": 4000, "sample_end": 4400, "sample_rate": 8000},
}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for x, make in zip(EXPECTED["exhibits"], (e1, e2, e3, e4, e5, e6), strict=True):
        (OUT / x["filename"]).write_bytes(make())
    (OUT / "expected.json").write_text(json.dumps(EXPECTED, indent=1) + "\n", encoding="utf-8")
    (OUT / "README.md").write_text(
        "# BT03 audio review fixtures (synthetic only)\n\n"
        "Generated tone and silence; no speech or recorded sound. Regenerate with\n"
        "`uv run python scripts/make_audio_fixtures.py`. `expected.json` is written by hand in\n"
        "the script from the construction, never computed by the reader.\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
