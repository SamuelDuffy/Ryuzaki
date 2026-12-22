"""Media playback with native seek (FF03): an exhibit's original bytes, read by byte range.

- `GET /v1/cases/{case_id}/exhibits/{file_id}/playback`: the exhibit's playback profile
  (metadata only, nothing recorded): container, streams and codecs, whether it is offered for
  playback and why not (fixed reasons), and its declared proxies (BT02 `transcode_of`).
- `POST /v1/cases/{case_id}/artifacts/playback`: open a playback stream for a ref (the whole
  exhibit, a video frame or an audio range). The ref is resolved (`resolve_ref`), the played
  file's bytes are checked against their hash, and `content_viewed` (kind `artifact_video` /
  `artifact_audio`, with the source role) is recorded before the stream exists. The answer
  names the cited instant exactly on the played file's own timeline. When the original is not
  offered and the examiner asks for its declared proxy (`proxy: true`), the proxy plays, and the
  cited frame's mapping to the proxy frame shown at the same instant is returned beside it.
- `GET /v1/cases/{case_id}/playback/{stream_id}`: the stream's bytes, by HTTP range only (one
  range per response, at most `PLAYBACK_RANGE_MAX` bytes; a request with no range gets the
  first range). The kept file is opened, sought and read for the requested span only, after a
  cheap check that the case still holds the same exhibit revision and the file is unchanged
  (size, inode, modification time). Never the whole file of a long recording at once.
- `GET .../playback/{stream_id}/reads`: what the stream has read so far (counts only).
- `DELETE .../playback/{stream_id}`: close it.

Streams live in this process's memory only (bounded, oldest closed first, expire after
`PLAYBACK_STREAM_TTL_SECONDS`); the id is an unguessable token bound to one case and exhibit.
Nothing here decodes, re-encodes or logs content; errors carry fixed codes only.
"""

from __future__ import annotations

import re
import secrets
import threading
import time
import weakref
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Annotated, Any

from fastapi import Header, Response
from fastapi import Path as PathParam
from ryuzaki_core.ingest.mp4_timing import Mp4Error, TimingRead, read_timing, seconds_exact
from ryuzaki_core.ingest.playback_profile import (
    ProfileFacts,
    frame_at,
    mp4_profile,
    seek_text,
    wav_profile,
)
from ryuzaki_core.ingest.video_correspondence import correspond
from ryuzaki_core.ingest.wav_audio import WavError, read_wav
from ryuzaki_core.schemas.artifacts import (
    ArtifactRef,
    AudioRangeLocator,
    VideoFrameLocator,
    WholeLocator,
)
from ryuzaki_core.schemas.playback import (
    PLAYBACK_RANGE_MAX,
    PLAYBACK_STREAM_TTL_SECONDS,
    PLAYBACK_STREAMS_MAX,
    CitedInstant,
    PlaybackOpenRequest,
    PlaybackProfile,
    PlaybackProxy,
    PlaybackReads,
    PlaybackStreamOut,
    ProxyMapping,
    ProxyReason,
)

from .audit import sha256_hex
from .case_manifest import resolve_ref
from .cases import (
    CaseIdPath,
    CaseStore,
    FileIdPath,
    Store,
    _audit_failed,
    _get,
    artifact_entries,
    cases_router,
)
from .errors import ApiError, error_responses
from .evidence_events import artifact_source
from .routes import Svc

_NO_STORE = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "sandbox",
}
StreamIdPath = Annotated[str, PathParam(pattern=r"^[A-Za-z0-9_-]{20,64}$")]
_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")


# -- the profile ------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Read:
    entry: dict[str, Any]
    data: bytes
    facts: ProfileFacts | None
    timing: TimingRead | None


def _entry(case: dict[str, Any], file_id: str) -> dict[str, Any]:
    entry = next((e for e in artifact_entries(case) if e["file_id"] == file_id), None)
    if entry is None:
        raise ApiError(404, "exhibit_not_found", "This case has no such non-message exhibit.")
    return entry


def _kept(store: CaseStore, case_id: str, entry: dict[str, Any]) -> bytes:
    try:
        data = store.file_bytes(case_id, entry["file_id"])
    except OSError:
        data = None
    if data is None or sha256_hex(data) != entry["sha256"]:
        raise ApiError(409, "source_unavailable", "The exhibit can't be read as it was added.")
    return data


def _read(store: CaseStore, case_id: str, entry: dict[str, Any]) -> _Read:
    data = _kept(store, case_id, entry)
    reader = entry.get("reader")
    try:
        if reader == "mp4_timing":
            timing = read_timing(data)
            return _Read(entry, data, mp4_profile(timing, len(data)), timing)
        if reader == "audio_wav":
            return _Read(entry, data, wav_profile(read_wav(data)), None)
    except (Mp4Error, WavError):
        pass
    return _Read(entry, data, None, None)


def _proxies(store: CaseStore, case: dict[str, Any], file_id: str) -> list[_Read]:
    out = []
    for e in artifact_entries(case):
        if (e.get("declaration") or {}).get("transcode_of") == file_id and e["file_id"] != file_id:
            try:
                out.append(_read(store, case["case_id"], e))
            except ApiError:
                continue
    return sorted(out, key=lambda r: int(r.entry["file_id"][1:]))


def _profile(r: _Read, proxies: list[_Read] | None) -> PlaybackProfile:
    f = r.facts
    kind = {"mp4_timing": "video", "audio_wav": "audio"}.get(r.entry.get("reader", ""), "other")
    return PlaybackProfile(
        file_id=r.entry["file_id"],
        file_sha256=r.entry["sha256"],
        kind=kind,
        container=f.container if f else None,
        media_type=f.media_type if f else None,
        n_bytes=len(r.data),
        playable=bool(f and f.playable),
        reasons=f.reasons if f else ("not_read_as_media",),
        streams=f.streams if f else (),
        duration_seconds=f.duration_seconds if f else None,
        transcode_of=(r.entry.get("declaration") or {}).get("transcode_of"),
        proxies=tuple(
            PlaybackProxy(
                file_id=p.entry["file_id"],
                playable=bool(p.facts and p.facts.playable),
                reasons=p.facts.reasons if p.facts else ("not_read_as_media",),
            )
            for p in proxies or []
        ),
    )


@cases_router.get(
    "/{case_id}/exhibits/{file_id}/playback",
    response_model=PlaybackProfile,
    responses=error_responses(400, 404, 409),
    summary="Whether an exhibit is offered for playback, its streams and its declared proxies "
    "(metadata only)",
)
def playback_profile(
    case_id: CaseIdPath, file_id: FileIdPath, response: Response, store: Store
) -> PlaybackProfile:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    r = _read(store, case_id, _entry(case, file_id))
    return _profile(r, _proxies(store, case, file_id) if r.timing is not None else [])


# -- the cited instant ------------------------------------------------------------------------


def _cited(r: _Read, ref: ArtifactRef) -> tuple[CitedInstant, Fraction, Fraction | None]:
    loc = ref.locator
    if isinstance(loc, VideoFrameLocator) and r.timing is not None:
        st = next(s for s in r.timing.streams if s.stream.stream_index == loc.stream_index)
        f = next(x for x in st.presented if x.pts == loc.pts)
        return (
            CitedInstant(
                locator_kind="video_frame",
                stream_index=loc.stream_index,
                pts=loc.pts,
                time_base=f"{loc.time_base_num}/{loc.time_base_den}",
                seconds=seconds_exact(f.start),
                end_seconds=seconds_exact(f.end),
            ),
            f.start,
            f.end,
        )
    if isinstance(loc, AudioRangeLocator):
        start = Fraction(loc.sample_start, loc.sample_rate)
        end = Fraction(loc.sample_end, loc.sample_rate)
        return (
            CitedInstant(
                locator_kind="audio_range",
                stream_index=loc.stream_index,
                sample_start=loc.sample_start,
                sample_end=loc.sample_end,
                seconds=seconds_exact(start),
                end_seconds=seconds_exact(end),
            ),
            start,
            None,
        )
    return CitedInstant(locator_kind="whole", seconds="0"), Fraction(0), None


def _mapping(
    original: _Read, proxy: _Read, ref: ArtifactRef
) -> tuple[ProxyMapping | None, tuple[ProxyReason, ...]]:
    loc = ref.locator
    if not isinstance(loc, VideoFrameLocator):
        return None, ()
    if original.timing is None or proxy.timing is None:
        return None, ("original_timing_not_available",)
    pv = [s for s in proxy.timing.video() if s.stream.status == "available"]
    if not pv:
        return None, ("proxy_timing_not_available",)
    o_stream = next(s for s in original.timing.streams if s.stream.stream_index == loc.stream_index)
    o_frame = next(f for f in o_stream.presented if f.pts == loc.pts)
    p = pv[0]
    shown = frame_at(p.presented, o_frame.start)
    if shown is None or shown.pts is None or not p.stream.timescale:
        return None, ("instant_outside_proxy",)
    src = artifact_source(original.entry)
    corr = correspond(
        original.timing,
        proxy.timing,
        original_file_id=original.entry["file_id"],
        original_file_sha256=src.file_sha256,
        original_parse_revision=src.parse_revision,
    )
    return (
        ProxyMapping(
            original_file_id=original.entry["file_id"],
            original_stream_index=loc.stream_index,
            original_pts=loc.pts,
            original_time_base=f"{loc.time_base_num}/{loc.time_base_den}",
            original_seconds=seconds_exact(o_frame.start),
            proxy_file_id=proxy.entry["file_id"],
            proxy_stream_index=p.stream.stream_index,
            proxy_pts=shown.pts,
            proxy_time_base=f"1/{p.stream.timescale}",
            proxy_seconds=seconds_exact(shown.start),
            match="exact" if shown.start == o_frame.start else "within_frame",
            offset_seconds=seconds_exact(o_frame.start - shown.start),
            disagreements=tuple(d.kind for d in corr.disagreements),
        ),
        (),
    )


# -- streams ----------------------------------------------------------------------------------


@dataclass
class _Stream:
    stream_id: str
    case_id: str
    file_id: str
    sha256: str
    path: Path
    n_bytes: int
    ino: int
    mtime_ns: int
    media_type: str
    opened: float
    n_requests: int = 0
    bytes_read: int = 0
    largest_read: int = 0
    whole_file_reads: int = 0
    spans: list[tuple[int, int]] = field(default_factory=list)

    def add_span(self, a: int, b: int) -> None:
        merged: list[tuple[int, int]] = []
        for s, e in sorted([*self.spans, (a, b)]):
            if merged and s <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], e))
            else:
                merged.append((s, e))
        self.spans = merged


class _Streams:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.items: dict[str, _Stream] = {}

    def add(self, s: _Stream) -> None:
        with self.lock:
            self._expire()
            while len(self.items) >= PLAYBACK_STREAMS_MAX:
                oldest = min(self.items.values(), key=lambda x: x.opened)
                del self.items[oldest.stream_id]
            self.items[s.stream_id] = s

    def get(self, case_id: str, stream_id: str) -> _Stream:
        with self.lock:
            self._expire()
            s = self.items.get(stream_id)
        if s is None or not secrets.compare_digest(s.case_id, case_id):
            raise ApiError(404, "stream_not_found", "No open playback stream has that id.")
        return s

    def drop(self, stream_id: str) -> None:
        with self.lock:
            self.items.pop(stream_id, None)

    def _expire(self) -> None:
        now = time.monotonic()
        for k in [k for k, v in self.items.items() if now - v.opened > PLAYBACK_STREAM_TTL_SECONDS]:
            del self.items[k]


_REGISTRY: weakref.WeakKeyDictionary[CaseStore, _Streams] = weakref.WeakKeyDictionary()
_REGISTRY_LOCK = threading.Lock()


def _streams(store: CaseStore) -> _Streams:
    with _REGISTRY_LOCK:
        s = _REGISTRY.get(store)
        if s is None:
            s = _REGISTRY[store] = _Streams()
        return s


def _not_playable(reasons: tuple[str, ...]) -> ApiError:
    return ApiError(
        422,
        "not_playable",
        "This exhibit is not offered for playback: " + ", ".join(reasons) + ".",
    )


@cases_router.post(
    "/{case_id}/artifacts/playback",
    response_model=PlaybackStreamOut,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Open a playback stream of an exhibit's original bytes (or its declared proxy) at a "
    "cited instant (recorded as viewed first)",
)
def open_playback(
    case_id: CaseIdPath, body: PlaybackOpenRequest, response: Response, svc: Svc, store: Store
) -> PlaybackStreamOut:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    ref = body.ref
    resolve_ref(svc, store, case, ref)
    if ref.derivative is not None or not isinstance(
        ref.locator, (WholeLocator, VideoFrameLocator, AudioRangeLocator)
    ):
        raise ApiError(422, "content_unsupported", "This artifact has no playable content here.")
    original = _read(store, case_id, _entry(case, ref.file_id))
    profile = _profile(original, [])
    if profile.kind == "other":
        raise _not_playable(profile.reasons)
    cited, start, end = _cited(original, ref)
    mapping: ProxyMapping | None = None
    proxy_reasons: tuple[ProxyReason, ...] = ()
    played = original
    if body.proxy:
        if profile.kind != "video":
            raise ApiError(422, "no_playable_proxy", "Only a video exhibit has declared proxies.")
        proxy = next(
            (p for p in _proxies(store, case, ref.file_id) if p.facts and p.facts.playable), None
        )
        if proxy is None:
            raise ApiError(422, "no_playable_proxy", "No playable proxy is declared for it.")
        mapping, proxy_reasons = _mapping(original, proxy, ref)
        if isinstance(ref.locator, VideoFrameLocator) and mapping is None:
            raise ApiError(
                422,
                "proxy_instant_unavailable",
                "The cited frame has no proxy instant: " + ", ".join(proxy_reasons) + ".",
            )
        played = proxy
        if mapping is not None and proxy.timing is not None:
            pstart = Fraction(mapping.proxy_seconds)
            pframe = frame_at(
                next(
                    s
                    for s in proxy.timing.video()
                    if s.stream.stream_index == mapping.proxy_stream_index
                ).presented,
                pstart,
            )
            pend = pframe.end if pframe else None
            cited = CitedInstant(
                locator_kind="video_frame",
                stream_index=mapping.proxy_stream_index,
                pts=mapping.proxy_pts,
                time_base=mapping.proxy_time_base,
                seconds=mapping.proxy_seconds,
                end_seconds=seconds_exact(pend) if pend is not None else None,
            )
            start, end = pstart, pend
        else:
            cited, start, end = CitedInstant(locator_kind="whole", seconds="0"), Fraction(0), None
        profile = _profile(proxy, [])
    elif not profile.playable:
        raise _not_playable(profile.reasons)

    entry = played.entry
    path = store._file_path(case_id, entry["file_id"])  # the kept original, opened per range
    try:
        st = path.stat()
    except OSError:
        raise ApiError(409, "source_unavailable", "The exhibit can't be read now.") from None
    kind = "artifact_audio" if profile.kind == "audio" else "artifact_video"
    src = artifact_source(entry)
    try:  # recorded before the stream exists: no unrecorded viewing
        store.record(
            case_id,
            "content_viewed",
            kind=kind,
            file_id=entry["file_id"],
            file_sha256=entry["sha256"],
            parse_revision=src.parse_revision,
            artifact_id=ref.artifact_id(),
            cited_file_id=ref.file_id,
            source_role="proxy" if played is not original else "original",
            n_shown=1,
        )
    except OSError:
        raise _audit_failed() from None
    stream_id = secrets.token_urlsafe(24)
    media_type = profile.media_type or "application/octet-stream"
    _streams(store).add(
        _Stream(
            stream_id=stream_id,
            case_id=case_id,
            file_id=entry["file_id"],
            sha256=entry["sha256"],
            path=path,
            n_bytes=st.st_size,
            ino=st.st_ino,
            mtime_ns=st.st_mtime_ns,
            media_type=media_type,
            opened=time.monotonic(),
        )
    )
    return PlaybackStreamOut(
        stream_id=stream_id,
        stream_path=f"/v1/cases/{case_id}/playback/{stream_id}",
        expires_in_seconds=PLAYBACK_STREAM_TTL_SECONDS,
        source_file_id=entry["file_id"],
        source_role="proxy" if played is not original else "original",
        source_sha256=entry["sha256"],
        media_type=media_type,
        n_bytes=st.st_size,
        range_max=PLAYBACK_RANGE_MAX,
        profile=profile,
        cited=cited,
        seek_seconds=seek_text(start, end if cited.locator_kind == "video_frame" else None),
        mapping=mapping,
        proxy_reasons=proxy_reasons,
    )


def _span(header: str | None, size: int) -> tuple[int, int]:
    """The first requested range as [start, end) clamped to PLAYBACK_RANGE_MAX, or 416."""
    if size == 0:
        raise ApiError(416, "range_not_satisfiable", "The requested range is not in the file.")
    first = (header or "bytes=0-").split(",")[0].strip()
    m = _RANGE.match(first)
    if m is None or (m.group(1) == "" and m.group(2) == ""):
        raise ApiError(416, "range_not_satisfiable", "The requested range is not in the file.")
    a, b = m.group(1), m.group(2)
    if a == "":
        start, stop = max(0, size - int(b)), size
    else:
        start = int(a)
        stop = size if b == "" else min(size, int(b) + 1)
    if start >= size or stop <= start:
        raise ApiError(416, "range_not_satisfiable", "The requested range is not in the file.")
    return start, min(stop, start + PLAYBACK_RANGE_MAX)


@cases_router.get(
    "/{case_id}/playback/{stream_id}",
    response_class=Response,
    status_code=206,
    responses={
        206: {
            "content": {"video/mp4": {}, "audio/wav": {}},
            "description": "One byte range of the played file (at most range_max bytes)",
        },
        **error_responses(400, 404, 409, 416),
    },
    summary="One byte range of an open playback stream (bounded; the file is read for that "
    "range only)",
)
def playback_bytes(
    case_id: CaseIdPath,
    stream_id: StreamIdPath,
    store: Store,
    range_header: Annotated[str | None, Header(alias="range")] = None,
) -> Response:
    streams = _streams(store)
    s = streams.get(case_id, stream_id)
    case = _get(store, case_id)
    entry = next((e for e in artifact_entries(case) if e["file_id"] == s.file_id), None)
    try:
        st = s.path.stat()
    except OSError:
        st = None
    if (
        entry is None
        or entry["sha256"] != s.sha256
        or st is None
        or (st.st_size, st.st_ino, st.st_mtime_ns) != (s.n_bytes, s.ino, s.mtime_ns)
    ):
        streams.drop(stream_id)
        raise ApiError(409, "source_changed", "The exhibit changed; open playback again.")
    start, stop = _span(range_header, s.n_bytes)
    try:
        with s.path.open("rb") as f:
            f.seek(start)
            data = f.read(stop - start)
    except OSError:
        raise ApiError(409, "source_unavailable", "The exhibit can't be read now.") from None
    if len(data) != stop - start:
        streams.drop(stream_id)
        raise ApiError(409, "source_changed", "The exhibit changed; open playback again.")
    with streams.lock:
        s.n_requests += 1
        s.bytes_read += len(data)
        s.largest_read = max(s.largest_read, len(data))
        s.whole_file_reads += int(start == 0 and stop == s.n_bytes)
        s.add_span(start, stop)
    return Response(
        content=data,
        status_code=206,
        media_type=s.media_type,
        headers={
            **_NO_STORE,
            "Accept-Ranges": "bytes",
            "Content-Range": f"bytes {start}-{stop - 1}/{s.n_bytes}",
        },
    )


@cases_router.get(
    "/{case_id}/playback/{stream_id}/reads",
    response_model=PlaybackReads,
    responses=error_responses(400, 404),
    summary="What an open playback stream has read from the exhibit so far (counts only)",
)
def playback_reads(
    case_id: CaseIdPath, stream_id: StreamIdPath, response: Response, store: Store
) -> PlaybackReads:
    response.headers["Cache-Control"] = "no-store"
    streams = _streams(store)
    s = streams.get(case_id, stream_id)
    with streams.lock:
        return PlaybackReads(
            stream_id=s.stream_id,
            n_bytes=s.n_bytes,
            n_requests=s.n_requests,
            bytes_read=s.bytes_read,
            largest_read=s.largest_read,
            distinct_bytes=sum(b - a for a, b in s.spans),
            whole_file_reads=s.whole_file_reads,
            range_max=PLAYBACK_RANGE_MAX,
        )


@cases_router.delete(
    "/{case_id}/playback/{stream_id}",
    status_code=204,
    response_class=Response,
    responses=error_responses(400, 404),
    summary="Close an open playback stream",
)
def close_playback(case_id: CaseIdPath, stream_id: StreamIdPath, store: Store) -> Response:
    streams = _streams(store)
    streams.get(case_id, stream_id)
    streams.drop(stream_id)
    return Response(status_code=204)
