"""Read-only RIFF/WAVE reader and the deterministic waveform overview (BT03).

`read_wav(bytes)` walks the RIFF chunks (no external decoder): the `fmt ` chunk gives the codec
(format tag, or the extensible sub-format), sample rate, channels, bit depth, block alignment
and channel mask; the `data` chunk gives the sample bytes. Chunk ids, offsets and sizes are
listed; no chunk content other than `fmt ` and the samples is read. A chunk that leaves the
file is an error, except a `data` chunk whose declared size runs past the end (a truncated
recording): its whole frames present are read and the format notes `data_truncated`.

`overview(read, data, start, end, buckets)` reduces the half-open frame range `[start, end)`
into `buckets` buckets with integer edges `start + floor(i * n / buckets)` and returns per
channel the minimum and maximum sample (native values) and the RMS level as a full-scale
fraction rounded to 6 places. Integer PCM (8, 16, 24, 32 bit) and IEEE float (32, 64 bit) are
decoded; any other codec is listed with `codec_not_decoded` and gets no overview.

Errors carry fixed codes; nothing read from the file is put in a message.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from fractions import Fraction

import numpy as np

from ..schemas.audio_review import (
    AUDIO_OVERVIEW_VERSION,
    BUCKETS_MAX,
    CHANNELS_MAX,
    CHUNKS_MAX,
    RMS_DECIMALS,
    AudioChunk,
    AudioFormat,
    AudioOverview,
    FormatNote,
    WaveformReason,
)

WAV_READER_VERSION = "1"
WAVE_FORMAT_PCM = 0x0001
WAVE_FORMAT_IEEE_FLOAT = 0x0003
WAVE_FORMAT_EXTENSIBLE = 0xFFFE
_KSDATAFORMAT_TAIL = bytes.fromhex("000000001000800000aa00389b71")
"""The fixed tail of the KSDATAFORMAT_SUBTYPE GUIDs (after the two-byte format code)."""

_CODECS: dict[int, str] = {
    0x0002: "adpcm_ms",
    0x0006: "pcm_alaw",
    0x0007: "pcm_mulaw",
    0x0011: "adpcm_ima_wav",
    0x0031: "gsm_ms",
    0x0050: "mp2",
    0x0055: "mp3",
}


class WavError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class WavRead:
    format: AudioFormat
    sample_kind: str | None
    """`int`, `uint8` or `float` when the samples are decoded here, else None."""
    bytes_per_sample: int


def is_wav(data: bytes) -> bool:
    """A RIFF/WAVE file this reader can read (magic bytes, then a full read)."""
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return False
    try:
        read_wav(data)
    except WavError:
        return False
    return True


def _chunk_id(raw: bytes) -> str:
    return raw.decode("ascii") if all(0x20 <= b < 0x7F for b in raw) else raw.hex()


def _codec(tag: int, bits: int) -> tuple[str, str | None]:
    """(codec name, sample kind decoded here or None)."""
    if tag == WAVE_FORMAT_PCM:
        if bits == 8:
            return "pcm_u8", "uint8"
        if bits in (16, 24, 32):
            return f"pcm_s{bits}le", "int"
        return f"pcm_{bits}bit", None
    if tag == WAVE_FORMAT_IEEE_FLOAT:
        if bits in (32, 64):
            return f"pcm_f{bits}le", "float"
        return f"pcm_f{bits}bit", None
    return _CODECS.get(tag, f"unknown_0x{tag:04x}"), None


def _walk(data: bytes) -> tuple[bytes, tuple[int, int, int], tuple[AudioChunk, ...]]:
    """The `fmt ` body, the data chunk (offset, declared size, size present) and the chunks."""
    pos = 12
    fmt: bytes | None = None
    data_at: tuple[int, int, int] | None = None
    chunks: list[AudioChunk] = []
    while pos + 8 <= len(data):
        cid, size = data[pos : pos + 4], struct.unpack("<I", data[pos + 4 : pos + 8])[0]
        body = pos + 8
        if len(chunks) >= CHUNKS_MAX:
            raise WavError("unusable_content", "The file has too many chunks.")
        chunks.append(AudioChunk(chunk_id=_chunk_id(cid), offset=pos, size=size))
        if cid == b"data":
            if data_at is not None:
                raise WavError("unusable_content", "The file has more than one data chunk.")
            data_at = (body, size, min(size, len(data) - body))
        elif body + size > len(data):
            raise WavError("unusable_content", "A chunk runs past the end of the file.")
        elif cid == b"fmt ":
            if fmt is not None:
                raise WavError("unusable_content", "The file has more than one format chunk.")
            fmt = data[body : body + size]
        pos = body + size + (size & 1)
    if fmt is None or len(fmt) < 16:
        raise WavError("unusable_content", "The format chunk is missing or too short.")
    if data_at is None:
        raise WavError("unusable_content", "The file has no data chunk.")
    return fmt, data_at, tuple(chunks)


@dataclass(frozen=True)
class _Fmt:
    tag: int
    channels: int
    rate: int
    byte_rate: int
    align: int
    bits: int
    sub: int | None = None
    valid: int | None = None
    mask: int | None = None


def _fmt(fmt: bytes) -> _Fmt:
    tag, channels, rate, byte_rate, align, bits = struct.unpack("<HHIIHH", fmt[:16])
    if channels == 0 or rate == 0 or align == 0:
        raise WavError("unusable_content", "The format chunk is not valid.")
    if tag != WAVE_FORMAT_EXTENSIBLE:
        return _Fmt(tag, channels, rate, byte_rate, align, bits)
    if len(fmt) < 40 or fmt[26:40] != _KSDATAFORMAT_TAIL:
        raise WavError("unusable_content", "The extensible format chunk is not valid.")
    valid, mask, sub = struct.unpack("<HIH", fmt[18:26])
    return _Fmt(tag, channels, rate, byte_rate, align, bits, sub, valid, mask)


def read_wav(data: bytes) -> WavRead:
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise WavError("unusable_content", "The file is not a RIFF/WAVE file.")
    raw, (offset, declared, present), chunks = _walk(data)
    f = _fmt(raw)
    codec, kind = _codec(f.sub if f.sub is not None else f.tag, f.bits)
    notes: list[FormatNote] = []
    reasons: list[WaveformReason] = []
    if present < declared:
        notes.append("data_truncated")
    if f.valid is not None and 0 < f.valid < f.bits:
        notes.append("valid_bits_below_container")
    width = f.bits // 8 if f.bits % 8 == 0 else 0
    n_frames: int | None = None
    if kind is None:
        reasons.append("codec_not_decoded")
    elif width == 0 or f.align != f.channels * width:
        reasons.append("block_align_mismatch")
    else:
        n_frames = present // f.align
        if present % f.align:
            notes.append("partial_frame_ignored")
        if f.channels > CHANNELS_MAX:
            reasons.append("too_many_channels")
        if n_frames == 0:
            reasons.append("no_frames")
    duration = Fraction(n_frames, f.rate) if n_frames is not None else None
    return WavRead(
        AudioFormat(
            format_tag=f.tag,
            subformat_tag=f.sub,
            codec=codec,
            sample_rate=f.rate,
            channels=f.channels,
            bits_per_sample=f.bits,
            valid_bits=f.valid,
            block_align=f.align,
            byte_rate=f.byte_rate,
            channel_mask=f.mask,
            data_offset=offset,
            data_bytes=present,
            n_frames=n_frames,
            duration_seconds=f"{duration.numerator}/{duration.denominator}"
            if duration is not None
            else None,
            waveform="unavailable" if reasons else "available",
            reasons=tuple(reasons),
            notes=tuple(notes),
            chunks=chunks,
        ),
        kind if not reasons else None,
        width,
    )


def _samples(r: WavRead, data: bytes, start: int, end: int) -> np.ndarray:
    """Frames `[start, end)` as an array (frames x channels): int64 or float64."""
    f = r.format
    lo = f.data_offset + start * f.block_align
    raw = data[lo : f.data_offset + end * f.block_align]
    w = r.bytes_per_sample
    if r.sample_kind == "uint8":
        x = np.frombuffer(raw, dtype=np.uint8).astype(np.int64) - 128
    elif r.sample_kind == "float":
        x = np.frombuffer(raw, dtype="<f4" if w == 4 else "<f8").astype(np.float64)
    elif w == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int64)
        x = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        x = np.where(x >= 1 << 23, x - (1 << 24), x)
    else:
        x = np.frombuffer(raw, dtype={2: "<i2", 4: "<i4"}[w]).astype(np.int64)
    return x.reshape(-1, f.channels)


def edges(start: int, end: int, buckets: int) -> tuple[int, ...]:
    n = end - start
    b = min(buckets, n)
    return tuple(start + (i * n) // b for i in range(b + 1))


def overview(r: WavRead, data: bytes, start: int, end: int, buckets: int) -> AudioOverview:
    """The overview of frames `[start, end)`; `start < end <= n_frames` is the caller's check."""
    f = r.format
    if r.sample_kind is None or f.n_frames is None:
        raise WavError("waveform_unavailable", "The samples are not decoded by this reader.")
    if not (0 <= start < end <= f.n_frames) or not (1 <= buckets <= BUCKETS_MAX):
        raise WavError("invalid_range", "The range is outside the recording.")
    e = edges(start, end, buckets)
    x = _samples(r, data, start, end)
    idx = np.asarray(e[:-1], dtype=np.int64) - start
    counts = np.diff(np.asarray(e, dtype=np.int64))
    is_float = r.sample_kind == "float"
    if is_float and not bool(np.isfinite(x).all()):
        raise WavError("non_finite_samples", "The range holds samples that are not finite.")
    full = 1.0 if is_float else float(1 << (r.bytes_per_sample * 8 - 1))
    lo = np.minimum.reduceat(x, idx, axis=0)
    hi = np.maximum.reduceat(x, idx, axis=0)
    xf = x.astype(np.float64) / full
    ms = np.add.reduceat(xf * xf, idx, axis=0) / counts[:, None]
    rms = np.round(np.sqrt(ms), RMS_DECIMALS)

    def cols(a: np.ndarray, as_int: bool) -> tuple[tuple[int | float, ...], ...]:
        return tuple(
            tuple(int(v) if as_int else float(v) for v in a[:, c]) for c in range(f.channels)
        )

    return AudioOverview(
        version=AUDIO_OVERVIEW_VERSION,
        sample_start=start,
        sample_end=end,
        edges=e,
        sample_format="float" if is_float else "int",
        full_scale=full,
        min=cols(lo, not is_float),
        max=cols(hi, not is_float),
        rms=cols(rms, False),
    )
