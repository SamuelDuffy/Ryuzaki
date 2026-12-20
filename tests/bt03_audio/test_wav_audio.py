"""BT03 WAV reader and waveform overview against the hand-written oracle.

Fixture: tests/fixtures/synthetic_only/audio_review (scripts/make_audio_fixtures.py; generated
tone and silence only).
"""

from __future__ import annotations

import itertools
import json
import struct
from pathlib import Path
from typing import Any

import pytest
from ryuzaki_core.ingest import artifact_readers
from ryuzaki_core.ingest.wav_audio import edges, is_wav, overview, read_wav
from ryuzaki_core.schemas.artifacts import ArtifactRef, AudioRangeLocator
from ryuzaki_core.schemas.audio_review import BUCKETS_MAX, DiscontinuityMark

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "audio_review"
EXP: dict[str, Any] = json.loads((FIX / "expected.json").read_text(encoding="utf-8"))
NAMES = {x["file_id"]: x["filename"] for x in EXP["exhibits"]}


def _bytes(file_id: str) -> bytes:
    return (FIX / NAMES[file_id]).read_bytes()


@pytest.mark.parametrize("file_id", sorted(EXP["formats"]))
def test_format_facts_match_the_oracle(file_id: str) -> None:
    want = EXP["formats"][file_id]
    got = read_wav(_bytes(file_id)).format.model_dump(mode="json")
    for k, v in want.items():
        if k == "chunks":
            assert [c["chunk_id"] for c in got["chunks"]] == v
        else:
            assert got[k] == v, (file_id, k)


def test_chunk_content_is_never_read_out() -> None:
    dumped = json.dumps(read_wav(_bytes("E6")).format.model_dump(mode="json"))
    assert "synthetic" not in dumped and "ISFT" not in dumped


@pytest.mark.parametrize(
    "case", EXP["overviews"], ids=lambda c: f"{c['file_id']}-{c['sample_start']}"
)
def test_overview_matches_the_oracle(case: dict[str, Any]) -> None:
    data = _bytes(case["file_id"])
    r = read_wav(data)
    ov = overview(r, data, case["sample_start"], case["sample_end"], case["buckets"])
    step = case["edges_step"]
    assert list(ov.edges) == list(range(case["sample_start"], case["sample_end"] + 1, step))
    assert [list(c) for c in ov.min] == case["min"]
    assert [list(c) for c in ov.max] == case["max"]
    assert [list(c) for c in ov.rms] == case["rms"]


def test_overview_is_deterministic_and_sample_accurate() -> None:
    data = _bytes("E1")
    r = read_wav(data)
    a = overview(r, data, 0, 8000, 777).model_dump_json()
    b = overview(r, data, 0, 8000, 777).model_dump_json()
    assert a == b
    # One frame per bucket: the gap starts exactly at frame 4000.
    ov = overview(r, data, 3999, 4001, 2)
    assert ov.edges == (3999, 4000, 4001)
    assert (ov.min[0][0], ov.min[0][1]) == (-10000, 0)


def test_edges_are_integer_and_never_empty() -> None:
    assert edges(10, 13, 10) == (10, 11, 12, 13)
    e = edges(0, 8000, 3)
    assert e == (0, 2666, 5333, 8000)
    assert all(b > a for a, b in itertools.pairwise(e))


def test_overview_refuses_ranges_outside_the_recording() -> None:
    data = _bytes("E1")
    r = read_wav(data)
    for start, end, n in ((0, 8001, 10), (5, 5, 1), (0, 10, 0), (0, 10, BUCKETS_MAX + 1)):
        with pytest.raises(ValueError):
            overview(r, data, start, end, n)


def test_undecoded_codec_has_no_overview() -> None:
    data = _bytes("E5")
    r = read_wav(data)
    assert r.format.waveform == "unavailable"
    with pytest.raises(ValueError):
        overview(r, data, 0, 1, 1)


def test_non_finite_float_samples_are_withheld() -> None:
    data = bytearray(_bytes("E3"))
    off = read_wav(bytes(data)).format.data_offset
    data[off : off + 4] = struct.pack("<f", float("nan"))
    r = read_wav(bytes(data))
    with pytest.raises(ValueError) as e:
        overview(r, bytes(data), 0, 10, 2)
    assert getattr(e.value, "code", "") == "non_finite_samples"


@pytest.mark.parametrize(
    ("mutate", "readable"),
    [
        (lambda d: b"RIFX" + d[4:], False),
        (lambda d: d[:12] + b"junk" + struct.pack("<I", 4000) + d[20:], False),
        (lambda d: d[:36], False),
        (lambda d: d, True),
    ],
)
def test_broken_files_are_not_read(mutate: Any, readable: bool) -> None:
    assert is_wav(mutate(_bytes("E1"))) is readable


def test_reader_detection_and_range_bounds() -> None:
    r = artifact_readers.detect_reader(_bytes("E1"))
    assert (r.name, r.artifact_kind) == ("audio_wav", "audio")
    assert r.locator_kinds == ("whole", "audio_range")
    assert artifact_readers.read(r, _bytes("E1"), None).audio == (0, 8000, 8000)
    assert artifact_readers.read(r, _bytes("E5"), None).audio is None
    assert artifact_readers.detect_reader(b"RIFF\x00\x00\x00\x00WAVE").name == "unsupported"


def test_a_mark_names_an_audio_range_only() -> None:
    base = {
        "case_id": "0" * 32,
        "file_id": "E1",
        "file_sha256": "0" * 64,
        "parse_revision": "0" * 32,
    }
    ref = ArtifactRef(
        **base,
        locator=AudioRangeLocator(
            stream_index=0, sample_start=4000, sample_end=4400, sample_rate=8000
        ),
    )
    m = DiscontinuityMark(mark_id="1" * 32, ref=ref, reason="pause", created_at="x")
    assert m.observation_class == "examiner_assertion"
    with pytest.raises(ValueError):
        DiscontinuityMark(
            mark_id="1" * 32,
            ref=ArtifactRef(**base, locator={"kind": "whole"}),
            reason="pause",
            created_at="x",
        )
    with pytest.raises(ValueError):
        DiscontinuityMark(mark_id="1" * 32, ref=ref, reason="tampering", created_at="x")  # type: ignore[arg-type]
