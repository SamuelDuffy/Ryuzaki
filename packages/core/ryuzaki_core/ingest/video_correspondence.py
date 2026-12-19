"""Frame correspondence between an original and a declared transcode (BT02, experimental).

Both timing maps are read as written; nothing is aligned, fitted or shifted. For each presented
transcode frame, the original frame shown at the same presentation time (in seconds, exact) is
the one whose display interval `[start, end)` contains it: `exact` when the two start at the
same instant, `within_frame` otherwise, `unmatched` when no original frame is shown then.
Original frames no transcode frame lands on are dropped; one matched by several transcode
frames is duplicated. Both mappings are kept: each match carries both display indexes and both
PTS in their own time bases.

The correspondence is withheld (never estimated) when either side has no single video stream
or its timing map is not `available`.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import Counter

from ..schemas.video_timing import (
    LIST_MAX,
    MATCHES_MAX,
    Correspondence,
    CorrespondenceReason,
    Disagreement,
    DisagreementKind,
    FrameMatch,
)
from .mp4_timing import PresentedFrame, TimingRead, TrackTiming, seconds_exact


def _one_video(read: TimingRead) -> tuple[TrackTiming | None, CorrespondenceReason | None]:
    video = read.video()
    if not video:
        return None, "no_video_stream"
    if len(video) > 1:
        return None, "multiple_video_streams"
    return video[0], None


def withheld(
    original_file_id: str, *reasons: CorrespondenceReason, **ref: str | None
) -> Correspondence:
    return Correspondence(
        original_file_id=original_file_id,
        original_file_sha256=ref.get("sha256"),
        original_parse_revision=ref.get("parse_revision"),
        status="withheld",
        reasons=tuple(dict.fromkeys(reasons)),
    )


def _status_reasons(o: TrackTiming | None, x: TrackTiming | None) -> list[CorrespondenceReason]:
    out: list[CorrespondenceReason] = []
    if o is not None and o.stream.status != "available":
        out.append(
            "original_timing_unavailable"
            if o.stream.status == "unavailable"
            else "original_timing_ambiguous"
        )
    if x is not None and x.stream.status != "available":
        out.append(
            "transcode_timing_unavailable"
            if x.stream.status == "unavailable"
            else "transcode_timing_ambiguous"
        )
    return out


def _match(o: TrackTiming, x: TrackTiming) -> tuple[list[FrameMatch], Counter[int]]:
    """Each transcode frame and the original frame shown at its time; hits per original."""
    starts = [f.start for f in o.presented]
    found: list[PresentedFrame | None] = []
    for xf in x.presented:
        k = bisect_right(starts, xf.start) - 1
        found.append(o.presented[k] if k >= 0 and xf.start < o.presented[k].end else None)
    hits = Counter(of.display_index for of in found if of is not None)
    matches: list[FrameMatch] = []
    for xf, of in zip(x.presented, found, strict=True):
        assert xf.pts is not None  # an available map has an exact PTS for every frame
        mine = {
            "transcode_display_index": xf.display_index,
            "transcode_pts": xf.pts,
            "transcode_seconds": seconds_exact(xf.start),
        }
        if of is None:
            matches.append(FrameMatch(**mine, kind="unmatched"))
            continue
        same = None if of.digest is None or xf.digest is None else of.digest == xf.digest
        matches.append(
            FrameMatch(
                **mine,
                original_display_index=of.display_index,
                original_pts=of.pts,
                original_seconds=seconds_exact(of.start),
                offset_seconds=seconds_exact(xf.start - of.start),
                kind="exact" if xf.start == of.start else "within_frame",
                shares_original=hits[of.display_index] > 1,
                same_coded_bytes=same,
            )
        )
    return matches, hits


def _timeline_disagreements(
    o: TrackTiming, x: TrackTiming, tb_o: str, tb_x: str
) -> list[Disagreement]:
    out: list[Disagreement] = []
    if tb_o != tb_x:
        out.append(Disagreement(kind="time_base_differs", original=tb_o, transcode=tb_x))
    no, nx = len(o.presented), len(x.presented)
    if no != nx:
        out.append(Disagreement(kind="frame_count_differs", original=str(no), transcode=str(nx)))
    if not (o.presented and x.presented):
        return out
    o0, x0 = o.presented[0].start, x.presented[0].start
    if o0 != x0:
        out.append(
            Disagreement(
                kind="start_differs", original=seconds_exact(o0), transcode=seconds_exact(x0)
            )
        )
    od, xd = o.presented[-1].end - o0, x.presented[-1].end - x0
    if od != xd:
        out.append(
            Disagreement(
                kind="presented_duration_differs",
                original=seconds_exact(od),
                transcode=seconds_exact(xd),
            )
        )
    return out


def correspond(
    original: TimingRead,
    transcode: TimingRead,
    *,
    original_file_id: str,
    original_file_sha256: str,
    original_parse_revision: str,
) -> Correspondence:
    ref = {"sha256": original_file_sha256, "parse_revision": original_parse_revision}
    o, why_o = _one_video(original)
    x, why_x = _one_video(transcode)
    reasons = [r for r in (why_o, why_x) if r is not None] + _status_reasons(o, x)
    if reasons or o is None or x is None:
        return withheld(original_file_id, *reasons, **ref)

    matches, hits = _match(o, x)
    n_within = sum(m.kind == "within_frame" for m in matches)
    n_unmatched = sum(m.kind == "unmatched" for m in matches)
    dropped = [f.display_index for f in o.presented if hits[f.display_index] == 0]
    duplicated = sum(1 for c in hits.values() if c > 1)
    n_differ = sum(m.same_coded_bytes is False for m in matches)
    tb_o = f"{o.stream.time_base_num}/{o.stream.time_base_den}"
    tb_x = f"{x.stream.time_base_num}/{x.stream.time_base_den}"
    counted: tuple[tuple[DisagreementKind, int], ...] = (
        ("time_offset_within_frame", n_within),
        ("duplicated_original", duplicated),
        ("dropped_original", len(dropped)),
        ("unmatched_transcode", n_unmatched),
        ("coded_bytes_differ", n_differ),
    )
    dis = _timeline_disagreements(o, x, tb_o, tb_x) + [
        Disagreement(kind=kind, count=n) for kind, n in counted if n
    ]
    return Correspondence(
        original_file_id=original_file_id,
        original_file_sha256=original_file_sha256,
        original_parse_revision=original_parse_revision,
        status="available",
        original_stream_index=o.stream.stream_index,
        transcode_stream_index=x.stream.stream_index,
        original_time_base=tb_o,
        transcode_time_base=tb_x,
        n_original_frames=len(o.presented),
        n_transcode_frames=len(x.presented),
        n_exact=sum(m.kind == "exact" for m in matches),
        n_within_frame=n_within,
        n_unmatched_transcode=n_unmatched,
        n_dropped_original=len(dropped),
        n_duplicated_original=duplicated,
        n_same_coded_bytes=sum(m.same_coded_bytes is True for m in matches),
        disagreements=tuple(dis),
        matches=tuple(matches[:MATCHES_MAX]),
        matches_truncated=len(matches) > MATCHES_MAX,
        dropped_original_display_indexes=tuple(dropped[:LIST_MAX]),
    )
