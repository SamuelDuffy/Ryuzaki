"""One image-metadata reading everywhere: the manifest's field capabilities, the artifact rows,
the Timeline, the gallery's capture time (RP07) and the location view (RP08) agree, image by
image, on time, location and dimensions.

The case is the Harbour Dispatch demo plus harbour_mixed (E7, EXIF time with its offset), and
PNGs built here (synthetic values only) covering provided, absent and unreadable metadata.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]


def _module(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(name, mod)
    spec.loader.exec_module(mod)
    return mod


SEED = _module("seed_demo_case", ROOT / "scripts" / "seed_demo_case.py")
T = _module("_image_metadata_suite", ROOT / "tests" / "test_image_metadata.py")

FIELDS = ("time", "location", "dimensions")


def _images() -> dict[str, bytes]:
    tiff, png, asc, tags, gps = T.tiff, T.png, T.asc, T.original_tags, T.gps_tags
    good = png(None)
    j = good.index(b"IDAT") + 5
    return {
        "E11": png(tiff("<", {}, tags("2026:03:12 21:40:12", "-04:00"), gps("<"))),
        "E12": png(tiff(">", {}, tags("2026:03:12 21:40:12", None))),  # no offset: assumed
        "E13": png(None),  # no metadata
        "E14": png(tiff(">", {}, tags("2026:02:30 25:00:00", "+01:00"), {1: asc("N")})),
        "E15": good[:j] + bytes([good[j] ^ 1]) + good[j + 1 :],  # a damaged chunk
        "E16": png(tiff("<", {0x0132: asc("2026:03:12 22:00:00")}, {0x9010: asc("+00:00")})),
    }


@pytest.fixture
def case_id(client: TestClient) -> str:
    cid: str = SEED.seed_case(client)
    SEED.seed_mixed(client, cid)
    for file_id, data in _images().items():
        r = client.post(
            f"/v1/cases/{cid}/exhibits",
            files={"file": (f"{file_id}.png", data, "image/png")},
            data={"file_id": file_id},
        )
        assert r.status_code in (200, 201), r.text
    return cid


def _row_time(status: str) -> set[str]:
    return {"provided": {"explicit", "assumed"}, "absent_in_source": {"absent"}}.get(
        status, {"unreadable"}
    )


def test_manifest_rows_previews_and_locations_read_one_metadata(
    client: TestClient, case_id: str
) -> None:
    images = ["E7", *_images()]
    manifest = client.get(f"/v1/cases/{case_id}/manifest").json()
    caps = {
        x["source"]["file_id"]: {c["name"]: c["status"] for c in x["capabilities"]["fields"]}
        for x in manifest["exhibits"]
        if x["source"]["file_id"] in images
    }
    page = client.get(
        f"/v1/cases/{case_id}/artifacts", params={"kind": "image", "limit": 200}
    ).json()
    rows = {r["ref"]["file_id"]: r for r in page["rows"]}
    previews = {
        p["ref"]["file_id"]: p
        for p in client.post(
            f"/v1/cases/{case_id}/artifacts/previews",
            json={"refs": [rows[f]["ref"] for f in images]},
        ).json()["previews"]
    }
    located = client.post(f"/v1/cases/{case_id}/locations", json={"kinds": ["image"]}).json()
    points = {p["ref"]["file_id"]: p for p in located["result"]["payload"]["points"]}

    assert set(caps) == set(rows) == set(previews) == set(images)
    seen = set()
    for f in images:
        c, row, preview = caps[f], rows[f], previews[f]
        for name in FIELDS:
            assert c[name] != "unsupported_by_reader", (f, name)
            provided = name not in row["missing"] and name not in row["unsupported"]
            assert provided == (c[name] == "provided"), (f, name)
            assert (name in row["unsupported"]) == (c[name] == "unsupported_by_reader")
        # Time: the row's status, the Timeline's placement and the gallery's capture time.
        assert row["time_status"] in _row_time(c["time"]), f
        capture = preview["capture_time"]
        assert (capture is not None) == (c["time"] == "provided"), f
        if capture is not None:
            explicit = capture["offset_status"] == "recorded"
            assert row["time_status"] == ("explicit" if explicit else "assumed")
            if explicit:
                assert row["timestamp"]["utc"] == capture["utc"]
        # Location: a point is listed when the image has a GPS IFD; plotted only when provided.
        point = points.get(f)
        assert (point is not None) == (c["location"] != "absent_in_source"), f
        if point is not None:
            assert (point["coordinate_status"] == "read") == (c["location"] == "provided")
        seen.add((c["time"], c["location"]))
    assert {("provided", "provided"), ("absent_in_source", "absent_in_source")} <= seen
    assert {("unknown", "unknown")} <= seen
    # E16 is placed by its DateTime with its own OffsetTime, labelled by its tag.
    assert previews["E16"]["capture_time"]["tag"] == "DateTime"
    assert rows["E16"]["time_status"] == "explicit"


def test_timeline_counts_the_rows_the_table_places(client: TestClient, case_id: str) -> None:
    page = client.get(
        f"/v1/cases/{case_id}/artifacts", params={"kind": "image", "limit": 200}
    ).json()
    rows, snapshot_id = page["rows"], page["snapshot"]["snapshot_id"]
    placed = {r["ref"]["file_id"] for r in rows if r["time_status"] in ("explicit", "assumed")}
    for r in rows:
        at = client.get(
            f"/v1/cases/{case_id}/timeline/mixed/locate",
            params={
                "item": f"{r['ref']['file_id']}.{r['ref']['parse_revision']}.i",
                "snapshot_id": snapshot_id,
                "include_assumed": True,
            },
        )
        assert at.status_code == 200, at.text
        where = at.json()["placement"]
        assert (where == "counted") == (r["ref"]["file_id"] in placed), (r["ref"], where)
