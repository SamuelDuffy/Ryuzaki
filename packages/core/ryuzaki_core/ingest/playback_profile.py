"""The declared playback profile (FF03): which exhibits are offered for native playback.

Decided from facts the readers already read (MP4 boxes, WAV chunks); nothing is decoded. The
profile and its reasons are described in `schemas/playback.py`.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from ..schemas.playback import (
    MP4_AUDIO_CODECS,
    MP4_VIDEO_CODECS,
    WAV_CODECS,
    PlaybackReason,
    PlaybackStreamFacts,
)
from .mp4_timing import PresentedFrame, TimingRead, TrackTables, seconds_exact
from .wav_audio import WavRead


@dataclass(frozen=True)
class ProfileFacts:
    container: str | None
    media_type: str | None
    playable: bool
    reasons: tuple[PlaybackReason, ...]
    streams: tuple[PlaybackStreamFacts, ...]
    duration_seconds: str | None


def samples_inside(t: TrackTables, n_bytes: int) -> bool:
    """True when every sample the tables place (stsc, stco, stsz) ends inside the file."""
    if t.sizes is None or not t.stsc or t.chunk_offsets is None:
        return True  # no placed samples to check (the timing map says why)
    n, k, done = len(t.sizes), 0, 0
    for ci, base in enumerate(t.chunk_offsets, start=1):
        while k + 1 < len(t.stsc) and t.stsc[k + 1][0] <= ci:
            k += 1
        per = t.stsc[k][1] if t.stsc[k][0] <= ci else 0
        pos = base
        for _ in range(min(per, n - done)):
            pos += t.sizes[done]
            done += 1
        if pos > n_bytes:
            return False
        if done >= n:
            break
    return True


def _kind(handler: str) -> str:
    return {"vide": "video", "soun": "audio"}.get(handler, "other")


def mp4_profile(timing: TimingRead, n_bytes: int) -> ProfileFacts:
    reasons: list[PlaybackReason] = []
    streams: list[PlaybackStreamFacts] = []
    for track in timing.container.tracks:
        kind = _kind(track.handler)
        table = MP4_VIDEO_CODECS if kind == "video" else MP4_AUDIO_CODECS
        name = table.get(track.codec or "") if kind != "other" else None
        streams.append(
            PlaybackStreamFacts(
                stream_index=track.stream_index,
                kind=kind,
                codec=track.codec,
                codec_name=name,
                in_playback_set=name is not None,
                time_base=f"1/{track.timescale}" if track.timescale else None,
            )
        )
        if kind != "other" and name is None:
            reasons.append("codec_not_in_playback_set")
        if not samples_inside(track, n_bytes):
            reasons.append("sample_data_outside_file")
    if not any(s.kind == "video" for s in streams):
        reasons.append("no_video_stream")
    if timing.container.fragmented:
        reasons.append("fragmented_not_declared")
    video = timing.video()
    duration = (
        video[0].stream.presented_seconds
        if video and video[0].stream.status == "available"
        else None
    )
    unique = tuple(dict.fromkeys(reasons))
    return ProfileFacts("mp4", "video/mp4", not unique, unique, tuple(streams), duration)


def wav_profile(read: WavRead) -> ProfileFacts:
    fmt = read.format
    name = WAV_CODECS.get(fmt.codec)
    stream = PlaybackStreamFacts(
        stream_index=fmt.stream_index,
        kind="audio",
        codec=fmt.codec,
        codec_name=name,
        in_playback_set=name is not None,
    )
    reasons: tuple[PlaybackReason, ...] = () if name else ("codec_not_in_playback_set",)
    return ProfileFacts("wav", "audio/wav", not reasons, reasons, (stream,), fmt.duration_seconds)


def frame_at(presented: tuple[PresentedFrame, ...], t: Fraction) -> PresentedFrame | None:
    """The presented frame whose display interval [start, end) contains `t`."""
    for f in presented:
        if f.start <= t < f.end:
            return f
    return None


def seek_text(start: Fraction, end: Fraction | None) -> str:
    """The player's seek target for an instant: start plus min(1 ms, half the frame), to 6
    decimals rounded half to even (exact arithmetic)."""
    nudge = Fraction(1, 1000)
    if end is not None and end > start:
        nudge = min(nudge, (end - start) / 2)
    q = round((start + nudge) * 1_000_000)
    return f"{q // 1_000_000}.{q % 1_000_000:06d}"


__all__ = [
    "ProfileFacts",
    "frame_at",
    "mp4_profile",
    "samples_inside",
    "seconds_exact",
    "seek_text",
    "wav_profile",
]
