"""BT02: the MP4 timing map against the hand-derived synthetic oracle, and its withholding rules.

Fixture: tests/fixtures/synthetic_only/video_timing (built by scripts/make_video_timing.py,
whose box writer shares no code with the reader). Expected values come from expected.json,
written by hand in the generator, never from the reader.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import struct
import sys
from fractions import Fraction
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from textstyle_core.ingest import artifact_readers as ar
from textstyle_core.ingest.artifact_readers import ArtifactReadError
from textstyle_core.ingest.mp4_timing import Mp4Error, read_timing, seconds_text
from textstyle_core.ingest.video_correspondence import correspond

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "synthetic_only" / "video_timing"
EXP: dict[str, Any] = json.loads((FIX / "expected.json").read_text(encoding="utf-8"))
NAMES = {x["file_id"]: x["filename"] for x in EXP["exhibits"]}


def _generator() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "make_video_timing", ROOT / "scripts" / "make_video_timing.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses looks the module up by name
    spec.loader.exec_module(mod)
    return mod


GEN = _generator()


def _bytes(label: str) -> bytes:
    return (FIX / str(NAMES[label])).read_bytes()


def test_generator_reproduces_committed_bytes() -> None:
    committed = {p.name: p.read_bytes() for p in sorted(FIX.iterdir()) if p.is_file()}
    assert GEN.build() == committed


@pytest.mark.parametrize("label", sorted(EXP["streams"]))
def test_timing_map_matches_the_oracle(label: str) -> None:
    got = read_timing(_bytes(label)).streams
    want = EXP["streams"][label]
    assert len(got) == len(want)
    for g, w in zip(got, want, strict=True):
        s = g.stream
        assert (s.stream_index, s.handler, s.status) == (
            w["stream_index"],
            w["handler"],
            w["status"],
        )
        assert list(s.reasons) == w["reasons"]
        if w.get("gaps", "missing") is None:
            assert s.gaps is None  # withheld
        if "pts_in_display_order" not in w:
            continue
        assert [s.time_base_num, s.time_base_den] == w["time_base"]
        shown = [f for f in s.frames if f.display_index is not None]
        assert [f.display_index for f in shown] == list(range(len(shown)))
        assert [f.pts for f in shown] == w["pts_in_display_order"]
        assert [f.decode_index for f in shown] == w["decode_index_in_display_order"]
        assert s.end_pts == w["end_pts"]
        assert s.variable_frame_rate is w["variable_frame_rate"]
        assert s.reordered is w["reordered"]
        if "sync_decode_indexes" in w:
            assert sorted(f.decode_index for f in s.frames if f.sync) == w["sync_decode_indexes"]
        assert s.gaps is not None
        assert [
            {
                "kind": x.kind,
                "after_display_index": x.after_display_index,
                "start_pts": x.start_pts,
                "end_pts": x.end_pts,
            }
            for x in s.gaps
        ] == w["gaps"]
        # exact seconds, no float: n/d equals pts / timescale
        for f in shown:
            assert f.pts is not None and f.seconds is not None
            assert Fraction(f.seconds) == Fraction(f.pts, s.timescale or 1)


@pytest.mark.parametrize("label", sorted(EXP["correspondence"]))
def test_correspondence_matches_the_oracle(label: str) -> None:
    want = EXP["correspondence"][label]
    got = correspond(
        read_timing(_bytes(want["original"])),
        read_timing(_bytes(label)),
        original_file_id=want["original"],
        original_file_sha256="0" * 64,
        original_parse_revision="0" * 32,
    )
    assert got.status == want["status"]
    assert list(got.reasons) == want["reasons"]
    if got.status == "withheld":
        assert got.matches == () and got.n_exact is None and got.disagreements == ()
        return
    assert [
        [m.transcode_display_index, m.original_display_index, m.kind, m.same_coded_bytes]
        for m in got.matches
    ] == want["matches"]
    assert list(got.dropped_original_display_indexes) == want["dropped_original"]
    shared = sorted({m.original_display_index or 0 for m in got.matches if m.shares_original})
    assert shared == want["duplicated_original"]
    assert [d.kind for d in got.disagreements] == want["disagreements"]


def test_drilldown_reaches_the_original_frame() -> None:
    d = EXP["drilldown"]
    got = correspond(
        read_timing(_bytes(d["original"])),
        read_timing(_bytes(d["transcode"])),
        original_file_id=d["original"],
        original_file_sha256="0" * 64,
        original_parse_revision="0" * 32,
    )
    m = next(m for m in got.matches if m.transcode_display_index == d["transcode_display_index"])
    assert m.transcode_pts == d["transcode_pts"]
    assert (got.original_stream_index, m.original_pts) == (d["stream_index"], d["pts"])
    assert got.original_time_base == f"{d['time_base_num']}/{d['time_base_den']}"
    frames = ar.read(ar.READERS["mp4_timing"], _bytes(d["original"]), None).frames
    assert (d["stream_index"], d["pts"], d["time_base_num"], d["time_base_den"]) in frames


@pytest.mark.parametrize("label", ["E4", "E5", "E6", "E7"])
def test_no_locator_resolves_when_the_map_is_not_available(label: str) -> None:
    assert ar.read(ar.READERS["mp4_timing"], _bytes(label), None).frames == frozenset()


def test_reader_detection_and_declaration() -> None:
    assert ar.detect_reader(_bytes("E1")).name == "mp4_timing"
    assert ar.detect_reader(b"\x00\x00\x00\x08free").name == "unsupported"
    r = ar.READERS["mp4_timing"]
    assert ar.check_declaration(r, None) is None
    assert ar.check_declaration(r, {"transcode_of": "E1"}) == {"transcode_of": "E1"}
    with pytest.raises(ArtifactReadError):
        ar.check_declaration(r, {"transcode_of": "E1", "guess": True})
    with pytest.raises(ArtifactReadError):
        ar.check_declaration(r, {"transcode_of": "../x"})


def test_seconds_text_rounds_half_even_without_float() -> None:
    assert seconds_text(Fraction(1, 30)) == "0.033333"
    assert seconds_text(Fraction(1001, 30000)) == "0.033367"
    assert seconds_text(Fraction(5, 10_000_000)) == "0.000000"  # half to even
    assert seconds_text(Fraction(15, 10_000_000)) == "0.000002"


# -- variants built with the oracle's box writer ----------------------------------------------


def _video(timescale: int = 30000, **kw: Any) -> Any:
    return GEN.Track(
        b"vide", timescale, **{"samples": GEN.frames("unit", 4), "stts": [(4, 1000)], **kw}
    )


def _one(data: bytes) -> Any:
    return read_timing(data).streams[0].stream


def test_empty_edit_moves_presentation_and_is_a_gap() -> None:
    # 1 s empty edit at 1/600 then the whole media from 0 (4 frames of 1000 at 1/30000)
    s = _one(GEN.mp4([_video(edits=[(600, -1, 1, 0), (80, 0, 1, 0)])]))
    assert s.status == "available"
    assert [f.pts for f in s.frames] == [30000, 31000, 32000, 33000]
    assert s.gaps is not None
    assert [(g.kind, g.start_pts, g.end_pts, g.after_display_index) for g in s.gaps] == [
        ("empty_edit", 0, 30000, None)
    ]


def test_edit_starting_inside_a_frame_clips_it() -> None:
    # media starts at 500, inside frame 0 [0, 1000): frame 0 shows from the edit start
    s = _one(GEN.mp4([_video(edits=[(60, 500, 1, 0)])]))  # 0.1 s = 3000 units
    shown = [f for f in s.frames if f.display_index is not None]
    assert [(f.pts, f.duration, f.clipped) for f in shown] == [
        (0, 500, True),
        (500, 1000, False),
        (1500, 1000, False),
        (2500, 500, False),
    ]


def test_time_not_exact_in_the_time_base_is_ambiguous() -> None:
    # an empty edit of 1/600 s is 50 units at 1/30000, but 1/600 s at 1/7 is not an integer
    s = _one(GEN.mp4([_video(timescale=7, stts=[(4, 1)], edits=[(1, -1, 1, 0), (2400, 0, 1, 0)])]))
    assert s.status == "ambiguous"
    assert "edit_not_representable" in s.reasons
    assert s.gaps is None


def test_repeated_media_is_ambiguous() -> None:
    s = _one(GEN.mp4([_video(edits=[(80, 0, 1, 0), (80, 0, 1, 0)])]))
    assert (s.status, s.reasons) == ("ambiguous", ("edit_list_repeats_media",))


def test_zero_length_edit_is_ambiguous() -> None:
    s = _one(GEN.mp4([_video(edits=[(0, 0, 1, 0)])]))
    assert (s.status, s.reasons) == ("ambiguous", ("edit_duration_zero",))


def test_ctts_v0_high_bit_is_ambiguous() -> None:
    s = _one(GEN.mp4([_video(ctts=[(1, 2000), (1, 0xFFFFFC18), (2, 0)])]))  # -1000 as unsigned
    assert s.status == "ambiguous"
    assert "ctts_v0_offset_sign" in s.reasons


def test_ctts_v1_negative_offsets_are_read_signed() -> None:
    s = _one(GEN.mp4([_video(ctts=[(1, 0), (1, 1000), (1, -1000), (1, 0)], ctts_version=1)]))
    assert s.status == "available"
    shown = [f for f in s.frames if f.display_index is not None]
    assert [(f.decode_index, f.pts) for f in shown] == [(0, 0), (2, 1000), (1, 2000), (3, 3000)]
    assert s.reordered is True


@pytest.mark.parametrize(
    ("kw", "reason"),
    [
        ({"ctts": [(3, 0)]}, "ctts_count_mismatch"),
        ({"stts": [(3, 1000)]}, "sample_count_mismatch"),
        ({"stts": [(0, 1000)], "samples": []}, "no_samples"),
        ({"edits": [(80, 0, 0, 0)]}, "edit_rate_unsupported"),
    ],
)
def test_unavailable_maps_say_why(kw: dict[str, Any], reason: str) -> None:
    s = _one(GEN.mp4([_video(**kw)]))
    assert s.status == "unavailable"
    assert reason in s.reasons
    assert s.gaps is None
    assert all(f.pts is None for f in s.frames)


def test_unsupported_box_version_is_unavailable() -> None:
    bad = GEN.full(b"stss", 3, 0, struct.pack(">I", 0))
    s = _one(GEN.mp4([_video(extra_stbl=[bad])]))
    assert (s.status, s.reasons) == ("unavailable", ("unsupported_box_version",))


def test_fragmented_file_is_unavailable() -> None:
    data = GEN.mp4([_video()]) + GEN.box(b"moof", GEN.full(b"mfhd", 0, 0, struct.pack(">I", 1)))
    s = _one(data)
    assert (s.status, s.reasons) == ("unavailable", ("fragmented_unsupported",))


def test_broken_container_is_refused_not_guessed() -> None:
    good = GEN.mp4([_video()])
    with pytest.raises(Mp4Error):
        read_timing(good + struct.pack(">I4s", 999_999, b"free"))  # a box overruns the file
    cut = bytearray(good)
    (ftyp_size,) = struct.unpack_from(">I", cut, 0)
    struct.pack_into(">I", cut, ftyp_size, 4)  # moov size smaller than its header
    with pytest.raises(Mp4Error):
        read_timing(bytes(cut))
    with pytest.raises(Mp4Error):
        read_timing(GEN.box(b"ftyp", b"isom", bytes(4)))  # no moov
    with pytest.raises(ArtifactReadError):
        ar.read(ar.READERS["mp4_timing"], GEN.mp4([GEN.AUDIO]), None)  # no video track


def test_sample_digests_follow_chunk_offsets() -> None:
    samples = GEN.frames("digest", 4)
    v = read_timing(GEN.mp4([GEN.AUDIO, _video(samples=samples)])).streams[1].stream
    assert [f.sample_digest for f in v.frames] == [
        hashlib.sha256(x).hexdigest()[:12] for x in samples
    ]
