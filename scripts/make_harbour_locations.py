"""Harbour Dispatch LOCATION fixture (SYNTHETIC ONLY: every id, coordinate and image is
invented). Deterministic: no clock, no network, no third-party libraries.

    uv run python scripts/make_harbour_locations.py
    # -> tests/fixtures/synthetic_only/harbour_locations/

Location points for the review-platform map view (RP08). Labels continue after harbour_mixed's
E7-E10:

- E11 `E11-handset-locations.csv`  a location-point CSV (`location_csv` reader): mixed precision
                                   (5 m to 1200 m), accuracy not stated and unreadable, datum
                                   stated and not, times with an offset, without one, missing
                                   and unreadable, a missing latitude, an out-of-range latitude,
                                   and one point id written twice with other coordinates.
- E12 `E12-dock-photo.png`         a 64x48 PNG with an `eXIf` GPS IFD: latitude and longitude in
                                   degrees/minutes/seconds, map datum, horizontal positioning
                                   error and GPS date and time (UTC by the EXIF standard).

`expected.json` is written by hand below (`POINTS`, `PHOTO`), not computed by the reader, so
tests check the reader against an independent statement of what each point says.
"""

from __future__ import annotations

import hashlib
import json
import struct
import zlib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures" / "synthetic_only" / "harbour_locations"
E11 = "E11-handset-locations.csv"
E12 = "E12-dock-photo.png"
HEADER = ["point_id", "time", "lat", "lon", "accuracy_m", "source", "datum"]

# (cells as written, expected reading). Statuses are what the reader must report.
POINTS: list[tuple[list[str], dict[str, Any]]] = [
    (
        ["LP-01", "2026-03-12T21:36:05-04:00", "41.512300", "-71.098700", "5", "gps", "WGS84"],
        {
            "coordinate": "read",
            "accuracy": "stated",
            "accuracy_m": 5.0,
            "time": "explicit_offset",
            "utc": "2026-03-13T01:36:05+00:00",
            "datum": "WGS84",
            "source": "gps",
        },
    ),
    (
        ["LP-02", "2026-03-12T21:41:30-04:00", "41.512610", "-71.098150", "35", "wifi", "WGS84"],
        {
            "coordinate": "read",
            "accuracy": "stated",
            "accuracy_m": 35.0,
            "time": "explicit_offset",
            "utc": "2026-03-13T01:41:30+00:00",
            "datum": "WGS84",
            "source": "wifi",
        },
    ),
    (
        ["LP-03", "2026-03-12T21:44:00-04:00", "41.515000", "-71.093000", "1200", "cell", ""],
        {
            "coordinate": "read",
            "accuracy": "stated",
            "accuracy_m": 1200.0,
            "time": "explicit_offset",
            "utc": "2026-03-13T01:44:00+00:00",
            "datum": None,
            "source": "cell",
        },
    ),
    (
        ["LP-04", "2026-03-12 21:47:10", "41.512450", "-71.098400", "", "gps", "WGS84"],
        {
            "coordinate": "read",
            "accuracy": "not_stated",
            "accuracy_m": None,
            "time": "no_offset",
            "utc": None,
            "datum": "WGS84",
            "source": "gps",
        },
    ),
    (
        ["LP-05", "2026-03-12T21:50:00-04:00", "", "-71.098100", "10", "gps", "WGS84"],
        {
            "coordinate": "incomplete",
            "accuracy": "stated",
            "accuracy_m": 10.0,
            "time": "explicit_offset",
            "utc": "2026-03-13T01:50:00+00:00",
            "datum": "WGS84",
            "source": "gps",
        },
    ),
    (
        ["LP-06", "2026-03-12T21:52:00-04:00", "95.000000", "-71.098000", "10", "gps", "WGS84"],
        {
            "coordinate": "out_of_range",
            "accuracy": "stated",
            "accuracy_m": 10.0,
            "time": "explicit_offset",
            "utc": "2026-03-13T01:52:00+00:00",
            "datum": "WGS84",
            "source": "gps",
        },
    ),
    (
        ["LP-07", "", "41.512900", "-71.097900", "n/a", "", ""],
        {
            "coordinate": "read",
            "accuracy": "unreadable",
            "accuracy_m": None,
            "time": "absent",
            "utc": None,
            "datum": None,
            "source": None,
        },
    ),
    (
        ["LP-08", "2026-03-12T21:55:00-04:00", "41.512200", "-71.098900", "8", "gps", "WGS84"],
        {
            "coordinate": "read",
            "accuracy": "stated",
            "accuracy_m": 8.0,
            "time": "explicit_offset",
            "utc": "2026-03-13T01:55:00+00:00",
            "datum": "WGS84",
            "source": "gps",
            "conflict": True,
        },
    ),
    (
        ["LP-08", "2026-03-12T21:55:00-04:00", "41.513900", "-71.096100", "8", "gps", "WGS84"],
        {
            "coordinate": "read",
            "accuracy": "stated",
            "accuracy_m": 8.0,
            "time": "explicit_offset",
            "utc": "2026-03-13T01:55:00+00:00",
            "datum": "WGS84",
            "source": "gps",
            "conflict": True,
        },
    ),
    (
        ["LP-09", "2026-03-13T08:15:00-04:00", "41.512500", "-71.098700", "15", "gps", "WGS84"],
        {
            "coordinate": "read",
            "accuracy": "stated",
            "accuracy_m": 15.0,
            "time": "explicit_offset",
            "utc": "2026-03-13T12:15:00+00:00",
            "datum": "WGS84",
            "source": "gps",
        },
    ),
    (
        ["LP-10", "evening shift", "41.512400", "-71.098600", "20", "gps", "WGS84"],
        {
            "coordinate": "read",
            "accuracy": "stated",
            "accuracy_m": 20.0,
            "time": "unreadable",
            "utc": None,
            "datum": "WGS84",
            "source": "gps",
        },
    ),
]

# E12: N 41 30 44.40, W 71 05 55.32 = 41.5123333..., -71.0987 (exact decimal of the rationals).
PHOTO = {
    "lat_dms": ((41, 1), (30, 1), (4440, 100)),
    "lon_dms": ((71, 1), (5, 1), (5532, 100)),
    "lat_ref": "N",
    "lon_ref": "W",
    "datum": "WGS-84",
    "h_error": (12, 1),
    "date": "2026:03:13",
    "time": ((1, 1), (42, 1), (5, 1)),
}
PHOTO_EXPECTED = {
    "coordinate": "read",
    "lat": 41 + 30 / 60 + 44.40 / 3600,
    "lon": -(71 + 5 / 60 + 55.32 / 3600),
    "lat_written": "N 41/1 30/1 4440/100",
    "lon_written": "W 71/1 5/1 5532/100",
    "accuracy": "stated",
    "accuracy_m": 12.0,
    "datum": "WGS-84",
    "source": "exif_gps",
    "time": "utc_by_format",
    "utc": "2026-03-13T01:42:05+00:00",
    "conversions": ["decimal_from_dms", "utc_from_gps_stamp"],
}


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _csv() -> bytes:
    lines = [",".join(HEADER)] + [",".join(cells) for cells, _ in POINTS]
    return ("\n".join(lines) + "\n").encode()


def _chunk(kind: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(kind + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)


def _gps_exif() -> bytes:
    """Little-endian TIFF: IFD0 with one GPS IFD pointer; the GPS IFD with refs, DMS
    rationals, map datum, date stamp, time stamp and horizontal positioning error."""
    p: dict[str, Any] = PHOTO
    gps_at = 8 + 2 + 12 + 4
    tags: list[tuple[int, int, int, bytes]] = [  # tag, type, count, value bytes
        (1, 2, 2, p["lat_ref"].encode() + b"\x00"),
        (2, 5, 3, b"".join(struct.pack("<II", a, b) for a, b in p["lat_dms"])),
        (3, 2, 2, p["lon_ref"].encode() + b"\x00"),
        (4, 5, 3, b"".join(struct.pack("<II", a, b) for a, b in p["lon_dms"])),
        (7, 5, 3, b"".join(struct.pack("<II", a, b) for a, b in p["time"])),
        (0x12, 2, len(p["datum"]) + 1, p["datum"].encode() + b"\x00"),
        (0x1D, 2, len(p["date"]) + 1, p["date"].encode() + b"\x00"),
        (0x1F, 5, 1, struct.pack("<II", *p["h_error"])),
    ]
    data_at = gps_at + 2 + 12 * len(tags) + 4
    entries = b""
    blob = b""
    for tag, typ, count, val in tags:
        if len(val) <= 4:
            entries += struct.pack("<HHI", tag, typ, count) + val.ljust(4, b"\x00")
        else:
            entries += struct.pack("<HHII", tag, typ, count, data_at + len(blob))
            blob += val
    ifd0 = struct.pack("<H", 1) + struct.pack("<HHII", 0x8825, 4, 1, gps_at) + b"\x00" * 4
    gps = struct.pack("<H", len(tags)) + entries + b"\x00" * 4
    return b"II*\x00" + struct.pack("<I", 8) + ifd0 + gps + blob


def _png() -> bytes:
    w, h = 64, 48
    raw = b"".join(b"\x00" + bytes((60 + x + y) % 256 for x in range(w)) for y in range(h))
    return b"".join(
        [
            b"\x89PNG\r\n\x1a\n",
            _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)),
            _chunk(b"eXIf", _gps_exif()),
            _chunk(b"IDAT", zlib.compress(raw, 0)),
            _chunk(b"IEND", b""),
        ]
    )


def build() -> dict[str, bytes]:
    csv_bytes, png = _csv(), _png()
    expected = {
        "synthetic_only": True,
        "generator": "scripts/make_harbour_locations.py",
        "story": "Harbour Dispatch, evening of 2026-03-12 (America/New_York, EDT = -04:00)",
        "labels_follow": "harbour_mixed E7-E10",
        "exhibits": {
            "E11": {
                "filename": E11,
                "sha256": _sha(csv_bytes),
                "size": len(csv_bytes),
                "intended_type": "record",
                "reader": "location_csv",
                "media_type": "text/csv",
                "n_records": len(POINTS),
                "points": [
                    {"record_index": i, "source_line": i + 2, "point_id": cells[0], **want}
                    for i, (cells, want) in enumerate(POINTS)
                ],
            },
            "E12": {
                "filename": E12,
                "sha256": _sha(png),
                "size": len(png),
                "intended_type": "image",
                "reader": "image_png",
                "media_type": "image/png",
                "image": {"width": 64, "height": 48},
                "point": PHOTO_EXPECTED,
            },
        },
    }
    return {
        E11: csv_bytes,
        E12: png,
        "expected.json": (json.dumps(expected, indent=1) + "\n").encode(),
    }


def main() -> None:
    for rel, data in build().items():
        p = OUT / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        print(f"{rel}  {len(data)} bytes")


if __name__ == "__main__":
    main()
