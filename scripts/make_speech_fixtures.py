"""LE10 speech fixtures (SYNTHETIC ONLY). Deterministic, standard library only.

    uv run python scripts/make_speech_fixtures.py
    # -> tests/fixtures/synthetic_only/speech/

Every recording is a generated tone, never speech. The "transcript" the deterministic fake
speech CLI (`ryuzaki_api/model_runtime/fake_whisper_cli.py`) returns is scripted inside each
file, in a RIFF chunk `ryfk` (JSON: language and [from_ms, to_ms, text] segments). The text is
invented for the test. `translations.json` is the fake translation runtime's glossary
(transcript segment text -> English), also invented.

- S1 dispatch-es.wav     16 kHz pcm_s16le mono, 3 s. Spanish script, 3 segments; segment 0
                         holds the planted phrase "muelle norte" (samples 0-19200), segment 2
                         ends past the file and is clipped; a 4th starts past the end (dropped).
- S2 harbour-en.wav      16 kHz pcm_s16le mono, 1 s. English script: declared Spanish, it is a
                         wrong-language gap.
- S3 stereo-44k.wav      44.1 kHz pcm_s16le stereo, 0.25 s: rate and channel gaps.
- S4 alaw.wav            8 kHz pcm_alaw mono, 0.5 s: codec gap.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures" / "synthetic_only" / "speech"

S1_SEGMENTS = [
    [0, 1200, "la entrega llega al muelle norte"],
    [1200, 2400, "el barco azul sale mañana temprano"],
    [2400, 3100, "nadie debe saber la clave"],
    [3200, 3500, "fuera del archivo"],
]
S2_SEGMENTS = [[0, 900, "the parcel waits at the north dock"]]
TRANSLATIONS = {
    "la entrega llega al muelle norte": "the delivery arrives at the north pier",
    "el barco azul sale mañana temprano": "the blue boat leaves early tomorrow",
    "nadie debe saber la clave": "nobody must know the code",
}


def chunk(cid: bytes, body: bytes) -> bytes:
    return cid + struct.pack("<I", len(body)) + body + (b"\x00" if len(body) % 2 else b"")


def wav(tag: int, channels: int, rate: int, bits: int, frames: int, script: object) -> bytes:
    align = channels * bits // 8
    fmt = chunk(b"fmt ", struct.pack("<HHIIHH", tag, channels, rate, rate * align, align, bits))
    if bits == 16:
        samples = [(3000 if (i // 20) % 2 else -3000) for i in range(frames * channels)]
        data = struct.pack(f"<{len(samples)}h", *samples)
    else:
        data = bytes((0xD5 if (i // 20) % 2 else 0x55) for i in range(frames * channels))
    extra = chunk(b"ryfk", json.dumps(script, ensure_ascii=False).encode()) if script else b""
    body = b"WAVE" + fmt + extra + chunk(b"data", data)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    files = {
        "dispatch-es.wav": wav(1, 1, 16000, 16, 48000, {"language": "es", "segments": S1_SEGMENTS}),
        "harbour-en.wav": wav(1, 1, 16000, 16, 16000, {"language": "en", "segments": S2_SEGMENTS}),
        "stereo-44k.wav": wav(1, 2, 44100, 16, 11025, None),
        "alaw.wav": wav(6, 1, 8000, 8, 4000, None),
    }
    for name, data in files.items():
        (OUT / name).write_bytes(data)
    (OUT / "translations.json").write_text(
        json.dumps(TRANSLATIONS, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (OUT / "README.md").write_text(
        "Synthetic only: generated tones with an invented scripted transcript for the fake "
        "speech CLI. Made by scripts/make_speech_fixtures.py.\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
