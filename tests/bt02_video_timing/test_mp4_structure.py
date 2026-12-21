"""Wave 7 gap 4: the MP4 structure reading against the hand-derived synthetic oracle.

Fixture: tests/fixtures/synthetic_only/video_structure (built by scripts/make_video_structure.py,
whose writer shares no code with the reader). Statuses, warnings, discontinuities and their
positions come from expected.json, written by hand; sample byte offsets are the writer's own.
"""

from __future__ import annotations

import importlib.util
import json
import struct
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from ryuzaki_core.ingest.mp4_structure import read_structure
from ryuzaki_core.ingest.mp4_timing import read_timing
from ryuzaki_core.schemas.video_structure import EXPLANATIONS, FramePosition

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "synthetic_only" / "video_structure"
ORACLE: dict[str, Any] = json.loads((FIX / "expected.json").read_text(encoding="utf-8"))
EXP: dict[str, Any] = ORACLE["expected"]
NAMES = {x["file_id"]: x["filename"] for x in ORACLE["exhibits"]}


def _generator() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "make_video_structure", ROOT / "scripts" / "make_video_structure.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


GEN = _generator()


def _bytes(label: str) -> bytes:
    return (FIX / str(NAMES[label])).read_bytes()


def _pos(f: FramePosition | None) -> dict[str, Any] | None:
    if f is None:
        return None
    return {"display_index": f.display_index, "decode_index": f.decode_index, "pts": f.pts}


def test_generator_reproduces_committed_bytes() -> None:
    committed = {p.name: p.read_bytes() for p in sorted(FIX.iterdir()) if p.is_file()}
    assert GEN.build() == committed


def test_explanation_lists_match_the_oracle() -> None:
    assert {k: list(v) for k, v in EXPLANATIONS.items()} == ORACLE["explanations"]


@pytest.mark.parametrize("label", sorted(EXP))
def test_tracks_warnings_and_streams(label: str) -> None:
    data = _bytes(label)
    r = read_structure(data)
    want = EXP[label]
    for t, w in zip(r.tracks, want["tracks"], strict=True):
        assert (t.stream_index, t.handler, t.status, list(t.reasons)) == (
            w["stream_index"],
            w["handler"],
            w["status"],
            w["reasons"],
        )
        assert [e.codec for e in t.sample_entries] == w["codecs"]
        if "timing_status" in w:
            assert t.timing_status == w["timing_status"]
        if "profile_level" in w:
            assert [[e.profile, e.level] for e in t.sample_entries] == w["profile_level"]
        if "entry_samples" in w:
            got = [[e.n_samples, e.first_decode_index] for e in t.sample_entries]
            assert got == w["entry_samples"]
            assert [[e.width, e.height] for e in t.sample_entries] == w["entry_sizes"]
        if "language" in w:
            assert t.language == w["language"]
    got_w = [
        {
            "code": x.code,
            "level": x.level,
            "stream_index": x.stream_index,
            "count": x.count,
            "first_decode_index": x.first_decode_index,
        }
        for x in r.warnings
    ]
    assert got_w == want["warnings"]
    assert [[s.stream_index, s.status, s.reason] for s in r.streams] == want["streams"]


@pytest.mark.parametrize("label", sorted(EXP))
def test_candidates_at_exact_positions(label: str) -> None:
    data = _bytes(label)
    r = read_structure(data)
    want = EXP[label]["candidates"]
    assert len(r.candidates) == len(want)
    offsets = ORACLE["sample_offsets"][label]
    for k, (c, w) in enumerate(zip(r.candidates, want, strict=True), start=1):
        assert c.id == f"c{k}"
        assert (c.kind, c.stream_index) == (w["kind"], w["stream_index"])
        assert _pos(c.before) == w["before"] and _pos(c.after) == w["after"]
        assert (c.start_pts, c.end_pts, c.length_seconds) == (
            w["start_pts"],
            w["end_pts"],
            w["length_seconds"],
        )
        assert [c.time_base_num, c.time_base_den] == w["time_base"]
        assert c.detail == w.get("detail")
        assert list(c.explanations) == ORACLE["explanations"][c.kind]
        for f in (c.before, c.after):
            if f is None:
                continue
            # byte offset = where the writer put that sample; the locator names the frame
            assert f.byte_offset == offsets[str(c.stream_index)][f.decode_index]
            assert f.locator_key == f"v{c.stream_index}.{f.pts}"
            locatable = read_timing(data).locatable_frames()
            assert (c.stream_index, f.pts, 1, c.time_base_den) in locatable


@pytest.mark.parametrize("label", ["E1", "E2", "E3", "E5"])
def test_original_remux_and_vfr_frames_resolve_exactly(label: str) -> None:
    """Every presented frame of the original, the remux and the VFR files sits at the expected
    display/decode index and PTS, and a frame locator names exactly that frame."""
    data = _bytes(label)
    timing = read_timing(data)
    locatable = timing.locatable_frames()
    for stream, rows in EXP[label]["frames"].items():
        s = timing.streams[int(stream)].stream
        got = [[f.display_index, f.decode_index, f.pts] for f in s.frames if f.pts is not None]
        assert got == rows
        for _, _, pts in rows:
            assert (int(stream), pts, 1, s.timescale) in locatable
            assert (int(stream), pts + 1, 1, s.timescale) not in locatable


def test_remux_keeps_the_original_coded_samples() -> None:
    a = read_timing(_bytes("E1")).streams[1].stream.frames
    b = read_timing(_bytes("E2")).streams[0].stream.frames
    assert [f.sample_digest for f in a] == [f.sample_digest for f in b]
    s1, s2 = read_structure(_bytes("E1")), read_structure(_bytes("E2"))
    assert s1.container.moov_before_mdat is True and s2.container.moov_before_mdat is False
    assert (s2.container.major_brand, s1.container.major_brand) == ("mp42", "isom")


def test_container_facts_as_written() -> None:
    c = read_structure(_bytes("E1")).container
    want = EXP["E1"]["container"]
    assert c.movie is not None
    assert c.movie.creation_time == want["creation_time"]
    assert c.movie.creation_time_text == want["creation_time_text"]
    assert c.movie.timescale == 600 and c.movie.next_track_id == 3
    assert c.compatible_brands == ("isom", "iso2", "avc1", "mp41")
    assert [b.path for b in c.boxes[:4]] == ["ftyp", "moov", "moov/mvhd", "moov/trak[0]"]
    assert c.boxes[0].offset == 0 and c.boxes[1].offset == c.boxes[0].size
    assert sum(b.size for b in c.boxes if b.depth == 0) == len(_bytes("E1"))


def test_corrupt_track_fails_clearly_and_bt02_withholds_it() -> None:
    data = _bytes("E6")
    r = read_structure(data)
    v = r.tracks[1]
    assert v.status == "failed" and v.reasons == ("sample_outside_file",)
    assert v.sample_bytes_start is None and all(e.n_samples is None for e in v.sample_entries)
    assert r.candidates == ()
    t = read_timing(data).streams[1].stream
    assert (t.status, list(t.reasons)) == ("unavailable", EXP["E6"]["timing_reasons"]["1"])
    assert not read_timing(data).locatable_frames()


def test_chunk_table_short_fails_the_track() -> None:
    t = GEN._video("short", 30000, [1001] * 4, {0}, runs=[(1, 2, 1)], chunks=[4])
    data, _ = GEN.mp4([t])
    r = read_structure(data)
    assert (r.tracks[0].status, r.tracks[0].reasons) == ("failed", ("chunk_table_short",))
    assert r.streams[0].reason == "track_failed"


def test_missing_config_and_overlap_are_warnings() -> None:
    entry = GEN.avc1(64, 48, None)
    t = GEN._video("nocfg", 30000, [1001] * 3, {0}, entries=[entry])
    data, _ = GEN.mp4([t])
    codes = [w.code for w in read_structure(data).warnings]
    assert codes == ["codec_config_missing"]
    # point the second chunk run at the same bytes: two samples overlap
    t2 = GEN._video("lap", 30000, [1001] * 2, {0, 1}, chunks=[1, 1], runs=[(1, 1, 1)])
    data2, offs2 = GEN.mp4([t2])
    a, b = offs2[0]
    data2 = data2.replace(struct.pack(">II", a, b), struct.pack(">II", a, a), 1)
    w = [x for x in read_structure(data2).warnings if x.code == "samples_overlap"]
    assert w and w[0].first_decode_index == 1


def test_reading_never_changes_the_bytes() -> None:
    for label in EXP:
        data = _bytes(label)
        before = bytes(data)
        read_structure(data)
        assert data == before
