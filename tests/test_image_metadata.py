"""The one image-metadata reader (`ingest.image_metadata`): EXIF capture time and GPS from a PNG
`eXIf` chunk, in both TIFF byte orders, with missing tags and malformed chunks.

Every TIFF here is built in this file from synthetic values; nothing comes from a real camera.
"""

from __future__ import annotations

import struct
import zlib
from datetime import UTC, datetime

import pytest
from textstyle_core.artifact_times import image_time
from textstyle_core.ingest import artifact_readers as ar
from textstyle_core.ingest.image_metadata import (
    EXIF_MAX_BYTES,
    IFD_MAX_ENTRIES,
    IMAGE_METADATA_VERSION,
    PNG_SIGNATURE,
    read_image_metadata,
)

_SIZE = {2: 1, 3: 2, 4: 4, 5: 8}


def asc(text: str) -> tuple[int, bytes]:
    return 2, text.encode() + b"\x00"


def rat(order: str, *parts: tuple[int, int]) -> tuple[int, bytes]:
    return 5, b"".join(struct.pack(order + "II", a, b) for a, b in parts)


def tiff(
    order: str,
    ifd0: dict[int, tuple[int, bytes]],
    exif: dict[int, tuple[int, bytes]] | None = None,
    gps: dict[int, tuple[int, bytes]] | None = None,
) -> bytes:
    """A TIFF block: IFD0, then the Exif and GPS IFDs (pointed to from IFD0), then the values
    that do not fit in an entry."""
    head = (b"II*\x00" if order == "<" else b"MM\x00*") + struct.pack(order + "I", 8)
    ifds = [dict(ifd0)]
    if exif is not None:
        ifds.append(dict(exif))
    if gps is not None:
        ifds.append(dict(gps))
    pointer_tags = [t for t, d in ((0x8769, exif), (0x8825, gps)) if d is not None]
    for tag in pointer_tags:
        ifds[0][tag] = (4, b"")  # filled below
    sizes = [2 + 12 * len(d) + 4 for d in ifds]
    starts = [8 + sum(sizes[:k]) for k in range(len(ifds))]
    data_at = 8 + sum(sizes)
    for k, tag in enumerate(pointer_tags, start=1):
        ifds[0][tag] = (4, struct.pack(order + "I", starts[k]))
    out, blob = b"", b""
    for d in ifds:
        out += struct.pack(order + "H", len(d))
        for tag in sorted(d):
            typ, value = d[tag]
            count = len(value) // _SIZE[typ]
            if len(value) <= 4:
                field = value.ljust(4, b"\x00")
            else:
                field = struct.pack(order + "I", data_at + len(blob))
                blob += value
            out += struct.pack(order + "HHI", tag, typ, count) + field
        out += bytes(4)
    return head + out + blob


def chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def png(exif: bytes | None, *, end: bool = True) -> bytes:
    ihdr = struct.pack(">IIBBBBB", 2, 2, 8, 0, 0, 0, 0)
    parts = [PNG_SIGNATURE, chunk(b"IHDR", ihdr)]
    if exif is not None:
        parts.append(chunk(b"eXIf", exif))
    parts.append(chunk(b"IDAT", zlib.compress(b"\x00\x00\x00" * 2)))
    if end:
        parts.append(chunk(b"IEND", b""))
    return b"".join(parts)


def original(order: str, when: str, offset: str | None) -> bytes:
    exif = {0x9003: asc(when)}
    if offset is not None:
        exif[0x9011] = asc(offset)
    return tiff(order, {}, exif)


ORDERS = pytest.mark.parametrize("order", ["<", ">"], ids=["little_endian", "big_endian"])


# -- capture time -----------------------------------------------------------------------------


@ORDERS
def test_original_time_with_its_offset_is_explicit(order: str) -> None:
    m = read_image_metadata(png(original(order, "2026:03:12 21:40:12", "-04:00")))
    t = m.time.time
    assert m.time.status == "read" and m.time.field == "provided" and t is not None
    assert (t.tag, t.offset, t.written) == (
        "DateTimeOriginal",
        "-04:00",
        "2026:03:12 21:40:12 -04:00",
    )
    assert t.wall == datetime(2026, 3, 12, 21, 40, 12)
    assert t.utc == datetime(2026, 3, 13, 1, 40, 12, tzinfo=UTC)
    placed = image_time(m.time)
    assert placed.timestamp is not None and placed.timestamp.status == "explicit"
    assert placed.timestamp.utc == t.utc and placed.written == t.written
    assert m.gps is None and m.location_field == "absent_in_source"


@ORDERS
def test_time_without_an_offset_has_no_utc_and_is_placed_as_assumed(order: str) -> None:
    m = read_image_metadata(png(original(order, "2026:03:12 21:40:12", None)))
    t = m.time.time
    assert t is not None and t.offset is None and t.utc is None
    placed = image_time(m.time).timestamp
    assert placed is not None and placed.status == "assumed"
    assert placed.reason == "zoneless_read_as_utc"
    assert placed.utc == datetime(2026, 3, 12, 21, 40, 12, tzinfo=UTC)


@ORDERS
def test_datetime_is_read_only_when_there_is_no_original_and_keeps_its_own_offset(
    order: str,
) -> None:
    # DateTime (IFD0) with OffsetTime: labelled DateTime, explicit.
    m = read_image_metadata(
        png(tiff(order, {0x0132: asc("2026:03:12 21:40:12")}, {0x9010: asc("+05:30")}))
    )
    t = m.time.time
    assert t is not None and t.tag == "DateTime" and t.offset == "+05:30"
    assert t.utc == datetime(2026, 3, 12, 16, 10, 12, tzinfo=UTC)
    # OffsetTimeOriginal belongs to DateTimeOriginal: never borrowed by DateTime.
    m = read_image_metadata(
        png(tiff(order, {0x0132: asc("2026:03:12 21:40:12")}, {0x9011: asc("+05:30")}))
    )
    assert m.time.time is not None and m.time.time.offset is None
    # DateTimeOriginal wins when both are written.
    both = tiff(
        order,
        {0x0132: asc("2020:01:01 00:00:00")},
        {0x9003: asc("2026:03:12 21:40:12"), 0x9011: asc("-04:00")},
    )
    t = read_image_metadata(png(both)).time.time
    assert t is not None and t.tag == "DateTimeOriginal" and t.wall.year == 2026


@ORDERS
@pytest.mark.parametrize(
    ("when", "offset"),
    [
        ("2026:02:30 25:00:00", "-04:00"),  # no such date
        ("yesterday", None),
        ("2026:03:12 21:40:12", "-4h"),  # an offset written but not readable
        ("2026:03:12 21:40:12", "+15:00"),  # past the largest zone offset
        ("2026:03:12 21:40:12", "+01:75"),
    ],
)
def test_an_unreadable_time_is_never_replaced_or_guessed(
    order: str, when: str, offset: str | None
) -> None:
    # A DateTime is present too: an unreadable DateTimeOriginal does not fall back to it.
    body = tiff(order, {0x0132: asc("2026:03:12 21:40:12")}, original_tags(when, offset))
    m = read_image_metadata(png(body))
    assert m.time.status == "unreadable" and m.time.time is None and m.time.field == "unknown"
    assert m.time.written == (when if offset is None else f"{when} {offset}")
    placed = image_time(m.time).timestamp
    assert placed is not None and (placed.utc, placed.reason) == (None, "unreadable")


def original_tags(when: str, offset: str | None) -> dict[int, tuple[int, bytes]]:
    tags = {0x9003: asc(when)}
    if offset is not None:
        tags[0x9011] = asc(offset)
    return tags


@ORDERS
def test_missing_tags_are_absent(order: str) -> None:
    for body in (
        tiff(order, {}),  # IFD0 only
        tiff(order, {}, {}),  # an empty Exif IFD
        tiff(order, {}, {0x9011: asc("-04:00")}),  # an offset with no time
        tiff(order, {}, None, {0x12: asc("WGS-84")}),  # GPS IFD without coordinates
    ):
        m = read_image_metadata(png(body))
        assert m.time.status == "absent" and m.time.field == "absent_in_source"
        placed = image_time(m.time).timestamp
        assert placed is not None and placed.reason == "absent"
    no_exif = read_image_metadata(png(None))
    assert no_exif.time.status == "absent" and no_exif.gps is None
    assert no_exif.location_field == "absent_in_source"
    # The GPS time is the GPS fix's time, never taken as the capture time.
    gps_only = tiff(
        order, {}, None, {0x1D: asc("2026:03:13"), 7: rat(order, (1, 1), (40, 1), (12, 1))}
    )
    assert read_image_metadata(png(gps_only)).time.status == "absent"


# -- GPS --------------------------------------------------------------------------------------


def gps_tags(order: str) -> dict[int, tuple[int, bytes]]:
    return {
        1: asc("S"),
        2: rat(order, (33, 1), (52, 1), (1234, 100)),
        3: asc("W"),
        4: rat(order, (70, 1), (30, 1), (0, 1)),
        0x12: asc("WGS-84"),
        0x1F: rat(order, (12, 1)),
        0x1D: asc("2026:03:13"),
        7: rat(order, (1, 1), (40, 1), (5, 1)),
    }


@ORDERS
def test_gps_is_read_as_stated(order: str) -> None:
    m = read_image_metadata(png(tiff(order, {}, None, gps_tags(order))))
    g = m.gps
    assert g is not None and m.location_field == "provided"
    assert g.coordinate_status == "read"
    assert g.lat == pytest.approx(-(33 + 52 / 60 + 12.34 / 3600), abs=1e-12)
    assert g.lon == pytest.approx(-(70 + 30 / 60), abs=1e-12)
    assert (g.lat_written, g.lon_written) == ("S 33/1 52/1 1234/100", "W 70/1 30/1 0/1")
    assert (g.accuracy_status, g.accuracy_m, g.accuracy_written) == ("stated", 12.0, "12/1")
    assert (g.datum, g.source, g.time_status) == ("WGS-84", "exif_gps", "utc_by_format")
    assert g.utc == datetime(2026, 3, 13, 1, 40, 5, tzinfo=UTC)
    assert g.conversions == ("decimal_from_dms", "utc_from_gps_stamp")
    # No time is read from GPS alone.
    assert m.time.status == "absent"


@ORDERS
def test_gps_without_accuracy_or_datum_says_not_stated(order: str) -> None:
    tags = gps_tags(order)
    for k in (0x12, 0x1F, 0x1D, 7):
        del tags[k]
    g = read_image_metadata(png(tiff(order, {}, None, tags))).gps
    assert g is not None and g.coordinate_status == "read"
    assert (g.accuracy_status, g.accuracy_m, g.datum) == ("not_stated", None, None)
    assert (g.time_status, g.utc, g.conversions) == ("absent", None, ("decimal_from_dms",))


@ORDERS
def test_gps_problems_are_named_not_guessed(order: str) -> None:
    def gps(**more: tuple[int, bytes]) -> tuple[str, str]:
        tags = gps_tags(order)
        for k, v in more.items():
            if v == (0, b""):
                del tags[int(k[1:], 16)]
            else:
                tags[int(k[1:], 16)] = v
        m = read_image_metadata(png(tiff(order, {}, None, tags)))
        assert m.gps is not None
        return m.gps.coordinate_status, m.location_field

    assert gps(x4=(0, b"")) == ("incomplete", "unknown")
    assert gps(x2=rat(order, (95, 1), (0, 1), (0, 1))) == ("out_of_range", "unknown")
    assert gps(x2=rat(order, (33, 1), (75, 1), (0, 1))) == ("unreadable", "unknown")
    assert gps(x2=rat(order, (33, 0), (0, 1), (0, 1))) == ("unreadable", "unknown")
    assert gps(x1=asc("Q")) == ("unreadable", "unknown")
    assert gps(x2=asc("33 52 12")) == ("unreadable", "unknown")
    # A zero accuracy is unreadable, never a 0 m circle.
    tags = gps_tags(order)
    tags[0x1F] = rat(order, (0, 1))
    g = read_image_metadata(png(tiff(order, {}, None, tags))).gps
    assert g is not None and (g.accuracy_status, g.accuracy_m) == ("unreadable", None)


@ORDERS
def test_time_and_location_are_read_independently(order: str) -> None:
    body = tiff(
        order, {}, original_tags("2026:03:12 21:40:12", "-04:00"), {1: asc("N"), 2: asc("x")}
    )
    m = read_image_metadata(png(body))
    assert m.time.status == "read" and m.location_field == "unknown"
    body = tiff(order, {}, original_tags("bad", None), gps_tags(order))
    m = read_image_metadata(png(body))
    assert m.time.status == "unreadable" and m.location_field == "provided"


# -- malformed chunks and structures ----------------------------------------------------------


def _both_unreadable(data: bytes) -> None:
    m = read_image_metadata(data)
    assert m.time.status == "unreadable" and m.time.time is None
    assert m.gps is not None and m.gps.coordinate_status == "unreadable" and m.gps.lat is None
    assert (m.time.field, m.location_field) == ("unknown", "unknown")


def test_malformed_chunks_are_unreadable_never_absent() -> None:
    good = png(original("<", "2026:03:12 21:40:12", "-04:00"))
    i = good.index(b"eXIf") + 6
    _both_unreadable(good[:i] + bytes([good[i] ^ 1]) + good[i + 1 :])  # bad CRC
    _both_unreadable(good[: good.index(b"eXIf") + 10])  # truncated inside the chunk
    _both_unreadable(png(None, end=False))  # no IEND: absence can't be established
    _both_unreadable(png(b"\x00" * (EXIF_MAX_BYTES + 1)))  # oversized eXIf
    _both_unreadable(b"GIF89a" + bytes(40))  # not a PNG
    no_exif = png(None)
    j = no_exif.index(b"IDAT") + 5
    _both_unreadable(no_exif[:j] + bytes([no_exif[j] ^ 1]) + no_exif[j + 1 :])


@ORDERS
def test_malformed_tiff_structures_are_unreadable(order: str) -> None:
    u32 = struct.Struct(order + "I").pack
    magic = b"II*\x00" if order == "<" else b"MM\x00*"
    _both_unreadable(png(b""))
    _both_unreadable(png(b"XX*\x00" + bytes(20)))
    _both_unreadable(png(magic + u32(10_000)))  # IFD0 past the end
    _both_unreadable(png(magic + u32(4) + bytes(8)))  # IFD0 inside the header
    many = magic + u32(8) + struct.pack(order + "H", IFD_MAX_ENTRIES + 1) + bytes(12)
    _both_unreadable(png(many))
    # A value pointer past the end: the time is unreadable, GPS absent (no GPS IFD).
    body = bytearray(original(order, "2026:03:12 21:40:12", None))
    entry = 8 + (2 + 12 + 4) + 2  # the first entry of the Exif IFD (DateTimeOriginal)
    body[entry + 8 : entry + 12] = u32(len(body) + 100)
    m = read_image_metadata(png(bytes(body)))
    assert m.time.status == "unreadable" and m.gps is None
    # An Exif pointer of the wrong type.
    bad = tiff(order, {0x8769: (2, b"abcd\x00")})
    assert read_image_metadata(png(bad)).time.status == "unreadable"
    # Non-ASCII bytes in a time value.
    body2 = original(order, "2026:03:12 21:40:12", None).replace(b"2026:03", b"2026\xff03")
    assert read_image_metadata(png(body2)).time.status == "unreadable"


# -- the reader -------------------------------------------------------------------------------


def test_the_image_reader_states_what_it_read() -> None:
    reader = ar.READERS["image_png"]
    assert reader.version == IMAGE_METADATA_VERSION == "2"
    cases = {
        "time and gps": (
            tiff("<", {}, original_tags("2026:03:12 21:40:12", "-04:00"), gps_tags("<")),
            ("provided", "provided"),
        ),
        "none": (None, ("absent_in_source", "absent_in_source")),
        "unreadable time": (
            tiff(">", {}, original_tags("2026:13:40 00:00:00", None)),
            ("unknown", "absent_in_source"),
        ),
    }
    for _name, (body, want) in cases.items():
        got = ar.read(reader, png(body), None)
        fields = {f.name: f.status for f in got.fields}
        assert (fields["time"], fields["location"]) == want
        assert fields["dimensions"] == "provided"
        assert got.image is not None and got.image.time.field == fields["time"]
    # An exhibit that can't be read states time and location as unknown, not unsupported.
    unknown = {f.name: f.status for f in ar.unknown_fields(reader)}
    assert unknown["time"] == unknown["location"] == "unknown"
