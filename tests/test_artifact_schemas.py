"""Contract and reader tests for RP01 artifact refs (synthetic values and fixtures only)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError
from textstyle_core.ingest import artifact_readers as ar
from textstyle_core.schemas import MessageRef, SnapshotSource
from textstyle_core.schemas.artifacts import (
    ArtifactRef,
    AudioRangeLocator,
    CaseManifest,
    ImageLocator,
    ManifestExhibit,
    MessageLocator,
    PageLocator,
    Polygon,
    RecordLocator,
    ReviewAnchor,
    SourceLocator,
    TextSpan,
    VideoFrameLocator,
    WholeLocator,
)
from textstyle_core.schemas.clocks import DeviceLogDeclaration, DeviceRecordRef

MIXED = (
    Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "synthetic_only" / "harbour_mixed"
)
MX: dict[str, Any] = json.loads((MIXED / "expected.json").read_text(encoding="utf-8"))
CASE = "a" * 32
BASE: dict[str, Any] = {
    "case_id": CASE,
    "file_id": "E8",
    "file_sha256": "b" * 64,
    "parse_revision": "c" * 32,
}


def _poly(*pts: tuple[int, int]) -> dict[str, Any]:
    return {"points": [{"x": x, "y": y} for x, y in pts]}


def test_message_ref_round_trips_losslessly() -> None:
    m = MessageRef(**{**BASE, "file_id": "E1"}, row_index=7)
    a = ArtifactRef.from_message_ref(m)
    assert a.locator == MessageLocator(row_index=7) and a.as_message_ref() == m
    assert a.locator_key() == "m7"
    other = a.model_copy(update={"locator": WholeLocator()})
    assert other.as_message_ref() is None


def test_bt01_device_record_ref_round_trips_to_a_record_locator() -> None:
    d = DeviceRecordRef(
        **BASE, record_index=3, source_row=5, native_record_id="DC-0004", native_time=""
    )
    a = ArtifactRef.from_device_record_ref(d)
    assert a.locator == RecordLocator(
        record_index=3, source_line=5, native_record_id="DC-0004", native_time=""
    )
    assert DeviceRecordRef.model_validate(a.device_record_fields()) == d
    assert a.locator_key() == "r3"
    bare = a.model_copy(update={"locator": RecordLocator(record_index=3)})
    assert bare.device_record_fields() is None


def test_locators_parse_by_kind_and_have_url_keys() -> None:
    adapter: TypeAdapter[Any] = TypeAdapter(SourceLocator)
    cases = [
        ({"kind": "whole"}, WholeLocator, "w"),
        ({"kind": "page", "page_index": 3}, PageLocator, "p3"),
        ({"kind": "image", "region": _poly((0, 0), (5, 0), (5, 5))}, ImageLocator, "i"),
        (
            {
                "kind": "video_frame",
                "stream_index": 0,
                "pts": 9000,
                "time_base_num": 1,
                "time_base_den": 90000,
            },
            VideoFrameLocator,
            "v0.9000",
        ),
        (
            {
                "kind": "audio_range",
                "stream_index": 0,
                "sample_start": 0,
                "sample_end": 48000,
                "sample_rate": 48000,
            },
            AudioRangeLocator,
            "a0.0-48000",
        ),
    ]
    for raw, cls, key in cases:
        loc = adapter.validate_python(raw)
        assert isinstance(loc, cls)
        assert ArtifactRef(**BASE, locator=loc).locator_key() == key


@pytest.mark.parametrize(
    "raw",
    [
        {"kind": "image", "region": _poly((0, 0), (1, 1))},
        {"kind": "image", "region": _poly(*[(i, i) for i in range(65)])},
        {"kind": "image", "region": _poly((-1, 0), (1, 1), (2, 2))},
        {
            "kind": "audio_range",
            "stream_index": 0,
            "sample_start": 5,
            "sample_end": 5,
            "sample_rate": 8000,
        },
        {"kind": "record", "record_index": 0, "source_line": 0},
        {"kind": "frame"},
    ],
)
def test_malformed_locators_are_refused(raw: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        TypeAdapter(SourceLocator).validate_python(raw)


def test_polygon_bounds_and_artifact_ids() -> None:
    p = Polygon.model_validate(_poly((0, 0), (320, 0), (320, 240)))
    assert p.within(320, 240) and not p.within(319, 240)
    a = ArtifactRef(**BASE, locator=ImageLocator())
    b = ArtifactRef(**BASE, locator=ImageLocator(region=p))
    assert a.artifact_id() == ArtifactRef.model_validate_json(a.model_dump_json()).artifact_id()
    assert a.artifact_id() != b.artifact_id()


def test_review_anchor_span_only_on_messages() -> None:
    span = TextSpan(view_sha256="d" * 64, start=0, end=4)
    msg = ArtifactRef(**BASE, locator=MessageLocator(row_index=1))
    assert ReviewAnchor(ref=msg, span=span).span == span
    with pytest.raises(ValidationError):
        ReviewAnchor(ref=msg.model_copy(update={"locator": ImageLocator()}), span=span)
    with pytest.raises(ValidationError):
        TextSpan(view_sha256="d" * 64, start=4, end=4)


def test_manifest_requires_counts_only_when_readable_and_sources_in_order() -> None:
    src = SnapshotSource(
        file_id="E9", file_sha256="b" * 64, importer="unsupported", parse_revision="c" * 32
    )
    caps = ar.READERS["unsupported"].capabilities(ar.field_table())
    x = ManifestExhibit(
        source=src,
        artifact_kind="unsupported",
        n_bytes=1,
        state="unsupported",
        capabilities=caps,
        native_namespace="exhibit:E9",
    )
    with pytest.raises(ValidationError):
        ManifestExhibit(**{**x.model_dump(), "n_artifacts": 1})
    from textstyle_core.schemas import CaseSnapshot

    snap = CaseSnapshot.build(CASE, [src])
    assert CaseManifest(case_id=CASE, snapshot=snap, exhibits=(x,)).exhibits == (x,)
    with pytest.raises(ValidationError):
        CaseManifest(case_id=CASE, snapshot=CaseSnapshot.build(CASE, []), exhibits=(x,))


# -- readers ----------------------------------------------------------------------------------


def test_png_reader_reads_the_header_only() -> None:
    raw = (MIXED / MX["exhibits"]["E7"]["filename"]).read_bytes()
    assert ar.detect_reader(raw).name == "image_png"
    dims = ar.png_dimensions(raw)
    assert (dims.width, dims.height) == (320, 240)
    bad_crc = raw[:29] + bytes([raw[29] ^ 1]) + raw[30:]
    for broken in (bad_crc, raw[:20], b"GIF89a" + raw[6:]):
        with pytest.raises(ar.ArtifactReadError):
            ar.png_dimensions(broken)


def test_unknown_bytes_are_unsupported() -> None:
    raw = (MIXED / MX["exhibits"]["E9"]["filename"]).read_bytes()
    assert ar.detect_reader(raw).name == "unsupported"
    got = ar.read(ar.READERS["unsupported"], raw, None)
    assert got.n_artifacts == 1 and got.records == ()


def test_device_log_reader_wraps_bt01_and_keeps_native_values() -> None:
    e8 = MX["exhibits"]["E8"]
    raw = (MIXED / e8["filename"]).read_bytes()
    decl = DeviceLogDeclaration.model_validate(e8["declaration"])
    recs = ar.read_device_records(raw, decl)
    assert len(recs) == e8["n_records"]
    assert [r.native_record_id for r in recs] == e8["native_ids"]
    assert [r.native_time for r in recs] == [t["raw"] or "" for t in e8["timestamps"]]
    status = {"assumed": "read", "unknown": None}
    for r, t in zip(recs, e8["timestamps"], strict=True):
        assert r.time_status == (status[t["status"]] or t["reason"])
    assert ar.duplicate_native_ids(recs) == sum(
        len(d["record_indexes"]) for d in e8["duplicate_native_ids"]
    )
    reader = ar.READERS["device_log_csv"]
    kept = ar.check_declaration(reader, e8["declaration"])
    assert kept == decl.model_dump(mode="json")
    for bad, code in ((None, "declaration_required"), ({"x": 1}, "invalid_declaration")):
        with pytest.raises(ar.ArtifactReadError) as e:
            ar.check_declaration(reader, bad)
        assert e.value.code == code


def test_parse_revision_changes_with_reader_version_and_declaration() -> None:
    png = ar.READERS["image_png"]
    r1 = ar.parse_revision(png, None)
    assert r1 == ar.parse_revision(png, None)
    older = ar.Reader("image_png", "1", "image", ("whole", "image"), False)
    assert png.version != "1" and r1 != ar.parse_revision(older, None)
    log = ar.READERS["device_log_csv"]
    assert ar.parse_revision(log, "1" * 64) != ar.parse_revision(log, "2" * 64)
