"""RP08: location points with their stated precision (`POST /locations`) and the readers.

The case is the Harbour Dispatch demo (E1-E6), harbour_mixed (E7 PNG without GPS, E8 device
log, E9 unsupported, E10 chat) and harbour_locations (E11 location CSV, E12 PNG with an EXIF
GPS IFD). What each point says comes from harbour_locations/expected.json, written by hand in
the generator, never from the reader. Synthetic only.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import struct
import zlib
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings
from textstyle_core.ingest import artifact_readers as ar
from textstyle_core.ingest.image_metadata import read_image_metadata
from textstyle_core.ingest.location_records import LocationReading, read_location_csv

from .conftest import FakeClock

ROOT = Path(__file__).resolve().parents[2]
LOC = ROOT / "tests" / "fixtures" / "synthetic_only" / "harbour_locations"
MIXED = ROOT / "tests" / "fixtures" / "synthetic_only" / "harbour_mixed"
EXP: dict[str, Any] = json.loads((LOC / "expected.json").read_text(encoding="utf-8"))
E11, E12 = EXP["exhibits"]["E11"], EXP["exhibits"]["E12"]
POINTS: list[dict[str, Any]] = E11["points"]
# The evening of 2026-03-12 in EDT (-04:00), as UTC bounds.
EVENING = {"start": "2026-03-12T04:00:00Z", "end": "2026-03-13T04:00:00Z"}


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SEED = _script("seed_demo_case")


@pytest.fixture
def audit_path(tmp_path: Path) -> Path:
    return tmp_path / "audit.jsonl"


@pytest.fixture
def app(
    make_client: Callable[..., TestClient], tmp_path: Path, audit_path: Path, clock: FakeClock
) -> Callable[[], TestClient]:
    def factory() -> TestClient:
        return make_client(
            settings=Settings(cases_dir=tmp_path / "store"), audit=AuditLog(clock, audit_path)
        )

    return factory


@pytest.fixture
def cc(app: Callable[[], TestClient]) -> TestClient:
    return app()


def seed_locations(cc: TestClient, case_id: str) -> None:
    for file_id, ex in EXP["exhibits"].items():
        raw = (LOC / ex["filename"]).read_bytes()
        r = cc.post(
            f"/v1/cases/{case_id}/exhibits",
            files={"file": (ex["filename"], raw, ex["media_type"])},
            data={"file_id": file_id, "reader": ex["reader"]},
        )
        assert r.status_code == 201, r.text


@pytest.fixture
def case_id(cc: TestClient) -> str:
    cid: str = SEED.seed_case(cc)
    SEED.seed_mixed(cc, cid)
    seed_locations(cc, cid)
    return cid


def _locations(cc: TestClient, case_id: str, **body: Any) -> dict[str, Any]:
    r = cc.post(f"/v1/cases/{case_id}/locations", json=body)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    out: dict[str, Any] = r.json()
    return out


def _points(body: dict[str, Any], file_id: str | None = None) -> list[dict[str, Any]]:
    pts: list[dict[str, Any]] = body["result"]["payload"]["points"]
    return [p for p in pts if file_id is None or p["ref"]["file_id"] == file_id]


def _cov(body: dict[str, Any], name: str) -> int:
    return next(int(c["count"]) for c in body["result"]["coverage"] if c["name"] == name)


# -- the fixture and the readers ------------------------------------------------------------


def test_fixture_is_reproducible() -> None:
    built = _script("make_harbour_locations").build()
    for rel, data in built.items():
        assert (LOC / rel).read_bytes() == data, rel


def test_location_csv_reader_matches_the_written_truth() -> None:
    got = read_location_csv((LOC / E11["filename"]).read_bytes())
    assert len(got) == E11["n_records"] == len(POINTS)
    for rec, want in zip(got, POINTS, strict=True):
        r = rec.reading
        assert (rec.record_index, rec.source_line, rec.native_record_id) == (
            want["record_index"],
            want["source_line"],
            want["point_id"],
        )
        assert r.coordinate_status == want["coordinate"]
        assert r.accuracy_status == want["accuracy"] and r.accuracy_m == want["accuracy_m"]
        assert r.time_status == want["time"]
        assert (r.utc.isoformat() if r.utc else None) == want["utc"]
        assert (r.datum, r.source) == (want["datum"], want["source"])
        # Never snapped: a read coordinate is exactly the written decimal.
        if r.coordinate_status == "read":
            assert r.lat == float(r.lat_written or "") and r.lon == float(r.lon_written or "")
        else:
            assert r.lat is None and r.lon is None


def png_exif_gps(data: bytes) -> LocationReading | None:
    """The GPS reading of the one image-metadata reader (`ingest.image_metadata`)."""
    return read_image_metadata(data).gps


def test_exif_gps_reader_matches_the_written_truth() -> None:
    want = E12["point"]
    r = png_exif_gps((LOC / E12["filename"]).read_bytes())
    assert r is not None and r.coordinate_status == want["coordinate"]
    assert r.lat == pytest.approx(want["lat"], abs=1e-12)
    assert r.lon == pytest.approx(want["lon"], abs=1e-12)
    assert (r.lat_written, r.lon_written) == (want["lat_written"], want["lon_written"])
    assert (r.accuracy_status, r.accuracy_m) == (want["accuracy"], want["accuracy_m"])
    assert (r.datum, r.source, r.time_status) == (want["datum"], want["source"], want["time"])
    assert r.utc is not None and r.utc.isoformat() == want["utc"]
    assert list(r.conversions) == want["conversions"]
    # An image without a GPS IFD has no reading (E7 has EXIF time only), and no eXIf at all
    # is the same.
    assert png_exif_gps((MIXED / "E7-gate-camera.png").read_bytes()) is None
    fields = ar.read(ar.READERS["image_png"], (MIXED / "E7-gate-camera.png").read_bytes(), None)
    assert {f.name: f.status for f in fields.fields}["location"] == "absent_in_source"


def test_damaged_gps_ifd_is_unreadable_not_guessed() -> None:
    raw = bytearray((LOC / E12["filename"]).read_bytes())
    i = raw.index(b"eXIf") + 4
    # Point the GPS IFD past the end of the TIFF block, with a valid chunk CRC, so only the GPS
    # IFD is damaged.
    raw[i + 18 : i + 22] = (10_000).to_bytes(4, "little")
    (n,) = struct.unpack(">I", raw[i - 8 : i - 4])
    raw[i + n : i + n + 4] = struct.pack(">I", zlib.crc32(bytes(raw[i - 4 : i + n])))
    meta = read_image_metadata(bytes(raw))
    r = meta.gps
    assert r is not None and r.coordinate_status == "unreadable" and r.lat is None
    assert meta.time.status == "absent" and meta.location_field == "unknown"


def test_location_csv_without_coordinates_is_refused(cc: TestClient) -> None:
    cid = SEED.seed_case(cc)
    r = cc.post(
        f"/v1/cases/{cid}/exhibits",
        files={"file": ("x.csv", b"point_id,time\nA,\n", "text/csv")},
        data={"file_id": "E11", "reader": "location_csv"},
    )
    assert r.status_code == 422 and r.json()["code"] == "unusable_content"
    assert "x.csv" not in r.text


# -- the route ------------------------------------------------------------------------------


def test_every_point_is_listed_with_its_precision(cc: TestClient, case_id: str) -> None:
    body = _locations(cc, case_id)
    res = body["result"]
    assert res["feature"] == "case_locations" and res["observation_class"] == "observed_fact"
    assert res["status"] == "ready" and res["snapshot_id"] == body["snapshot"]["snapshot_id"]
    pts = _points(body, "E11")
    assert len(pts) == len(POINTS)
    for p, want in zip(pts, POINTS, strict=True):
        assert p["kind"] == "record" and p["ref"]["locator"]["record_index"] == want["record_index"]
        assert p["coordinate_status"] == want["coordinate"]
        assert p["accuracy_status"] == want["accuracy"] and p["accuracy_m"] == want["accuracy_m"]
        assert p["time_status"] == want["time"]
        assert p["datum"] == want["datum"] and p["coordinate_source"] == want["source"]
        assert p["source_basis"] == "source_column"
        assert p["conflict"] == bool(want.get("conflict"))
        if p["utc"] is None:
            assert "utc_from_offset" not in p["conversions"]
    (photo,) = _points(body, "E12")
    assert photo["kind"] == "image" and photo["source_basis"] == "exif_gps_ifd"
    assert photo["accuracy_m"] == E12["point"]["accuracy_m"] and photo["datum"] == "WGS-84"
    # No point from an image without GPS, a device log or an unsupported file.
    assert {p["ref"]["file_id"] for p in _points(body)} == {"E11", "E12"}
    exhibits = {x["file_id"]: x for x in res["payload"]["exhibits"]}
    assert exhibits["E7"]["location"] == "absent_in_source" and exhibits["E7"]["n_points"] == 0
    assert "E8" not in exhibits and "E9" not in exhibits
    read = sum(1 for w in POINTS if w["coordinate"] == "read") + 1
    assert _cov(body, "points") == len(POINTS) + 1
    assert _cov(body, "points_plotted") == read
    assert _cov(body, "accuracy_not_stated") == sum(1 for w in POINTS if w["accuracy"] != "stated")


# One rule for every view (full-site review): an offset is explicit, a zoneless ISO time is read
# as UTC and assumed (LP-04, written "2026-03-12 21:47:10"), absent or unreadable is undated.
ASSUMED = {"LP-04": "2026-03-12T21:47:10+00:00"}


def _placed(w: dict[str, Any]) -> str | None:
    utc: str | None = w["utc"]
    return utc if utc is not None else ASSUMED.get(w["point_id"])


def test_dates_and_scope_bound_the_points(cc: TestClient, case_id: str) -> None:
    body = _locations(cc, case_id, **EVENING)
    ids = [p["native_id"] for p in _points(body, "E11")]
    outside = [
        w["point_id"]
        for w in POINTS
        if (t := _placed(w)) is not None and not ("2026-03-12T04:00" <= t[:16] < "2026-03-13T04:00")
    ]
    assert outside == ["LP-09"] and "LP-09" not in ids
    assert body["result"]["payload"]["n_outside_dates"] == 1
    # Points with no placed time follow the undated policy (kept by default, dropped by exclude).
    undated = [w["point_id"] for w in POINTS if _placed(w) is None]
    assert sorted(undated) == ["LP-07", "LP-10"]
    assert all(x in ids for x in undated)
    dated = _locations(cc, case_id, **EVENING, undated="exclude")
    assert not {p["native_id"] for p in _points(dated, "E11")} & set(undated)
    only = _locations(cc, case_id, undated="only")
    assert sorted({p["native_id"] for p in _points(only, "E11")}) == sorted(undated)
    # The photo has no EXIF capture time: undated here as in the artifact table (its GPS stamp
    # places nothing).
    (photo,) = _points(only, "E12")
    assert photo["timestamp"]["status"] == "unknown" and photo["utc"] is None
    assert "utc_from_gps_stamp" not in photo["conversions"]
    # Exhibit, kind and account filters.
    assert {p["ref"]["file_id"] for p in _points(_locations(cc, case_id, file_ids=["E12"]))} == {
        "E12"
    }
    assert {p["kind"] for p in _points(_locations(cc, case_id, kinds=["image"]))} == {"image"}
    accounts = cc.get(f"/v1/cases/{case_id}/evidence/events?limit=1").json()["events"]
    acc = accounts[0]["account"]["account_ref"]
    assert _points(_locations(cc, case_id, account_refs=[acc])) == []


def test_snapshot_and_case_bounds(cc: TestClient, case_id: str) -> None:
    body = _locations(cc, case_id)
    r = cc.post(f"/v1/cases/{case_id}/locations", json={"snapshot_id": "0" * 32})
    assert r.status_code == 409 and r.json()["code"] == "snapshot_changed"
    other = SEED.seed_case(cc)
    assert _points(_locations(cc, other)) == []
    assert cc.post("/v1/cases/" + "f" * 32 + "/locations", json={}).status_code == 404
    pinned = _locations(cc, case_id, snapshot_id=body["snapshot"]["snapshot_id"])
    assert pinned["result"]["result_id"] == body["result"]["result_id"]


def test_every_point_opens_its_source_record(cc: TestClient, case_id: str) -> None:
    body = _locations(cc, case_id)
    rows = {
        r["artifact_id"]: r
        for r in cc.get(f"/v1/cases/{case_id}/artifacts?file_id=E11&file_id=E12&limit=200").json()[
            "rows"
        ]
    }
    for p in _points(body):
        r = cc.post(f"/v1/cases/{case_id}/artifacts/resolve", json={"ref": p["ref"]})
        assert r.status_code == 200 and r.json()["artifact_id"] == p["artifact_id"]
        row = rows[p["artifact_id"]]  # the same artifact the table lists
        has = "location" not in row["missing"] and "location" not in row["unsupported"]
        assert has == (p["coordinate_status"] == "read")
    rec = _points(body, "E11")[0]
    view = cc.post(f"/v1/cases/{case_id}/artifacts/view", json={"ref": rec["ref"]}).json()
    cells = {c["column"]: c["value"] for c in view["record"]["cells"]}
    assert view["record"]["source_line"] == rec["source_line"]
    assert (cells["lat"], cells["lon"]) == (rec["lat_written"], rec["lon_written"])


def test_manifest_states_the_location_field(cc: TestClient, case_id: str) -> None:
    m = cc.get(f"/v1/cases/{case_id}/manifest").json()
    by = {x["source"]["file_id"]: x for x in m["exhibits"]}

    def loc(f: str) -> str:
        return next(
            str(c["status"]) for c in by[f]["capabilities"]["fields"] if c["name"] == "location"
        )

    assert by["E11"]["source"]["importer"] == "location_csv"
    assert by["E11"]["n_artifacts"] == len(POINTS) and by["E11"]["artifact_kind"] == "record"
    assert (loc("E11"), loc("E12"), loc("E7"), loc("E8")) == (
        "provided",
        "provided",
        "absent_in_source",
        "unsupported_by_reader",
    )


def test_viewing_is_recorded_and_no_value_is_logged(
    cc: TestClient, case_id: str, caplog: pytest.LogCaptureFixture, audit_path: Path
) -> None:
    caplog.set_level(logging.DEBUG)
    body = _locations(cc, case_id)
    events = [
        json.loads(x) for x in audit_path.read_text().splitlines() if '"artifact_locations"' in x
    ]
    assert sorted((e["file_id"], e["n_shown"]) for e in events) == [
        ("E11", len(POINTS)),
        ("E12", 1),
    ]
    trail = audit_path.read_text()
    for p in _points(body):
        for v in (p["lat_written"], p["lon_written"], p["accuracy_written"], p["time_written"]):
            # Short numeric cells (an accuracy of "1200") could match hex ids by chance.
            if v and len(v) >= 8:
                assert v not in trail and v not in caplog.text
    assert E11["filename"] not in caplog.text


def test_audit_failure_returns_no_points(
    cc: TestClient, case_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from textstyle_api.cases import CaseStore

    def boom(*a: Any, **k: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(CaseStore, "record", boom)
    r = cc.post(f"/v1/cases/{case_id}/locations", json={})
    assert r.status_code == 500 and "lat" not in r.text


def test_one_time_rule_across_table_map_and_timeline(cc: TestClient, case_id: str) -> None:
    """Every E11/E12 point is placed the same way by the artifact table (Evidence and the detail
    pane read its rows), the Map and the mixed Timeline's records."""
    rows = cc.get(f"/v1/cases/{case_id}/artifacts?file_id=E11&file_id=E12&limit=200").json()
    by_id = {r["artifact_id"]: r for r in rows["rows"]}
    pts = _points(_locations(cc, case_id))
    assert {p["artifact_id"] for p in pts} == set(by_id)
    for p in pts:
        row = by_id[p["artifact_id"]]
        assert p["timestamp"] == row["timestamp"], p["native_id"]
    lp = {p["native_id"]: p for p in _points(_locations(cc, case_id), "E11")}
    assert lp["LP-01"]["timestamp"]["status"] == "explicit"
    assert lp["LP-04"]["timestamp"]["utc"].startswith("2026-03-12T21:47:10")
    assert lp["LP-04"]["timestamp"]["reason"] == "zoneless_read_as_utc"
    assert lp["LP-04"]["timestamp"]["status"] == "assumed"
    assert lp["LP-04"]["utc"] is None  # no explicit instant of its own
    assert lp["LP-07"]["timestamp"]["status"] == "unknown"
    assert lp["LP-10"]["timestamp"]["status"] == "unknown"

    # The Timeline counts an assumed point only under the explicit + assumed policy.
    def counted(include_assumed: bool) -> int:
        q = f"file_id=E11&tz=UTC&granularity=day&include_assumed={str(include_assumed).lower()}"
        r = cc.get(f"/v1/cases/{case_id}/timeline/mixed?{q}")
        assert r.status_code == 200, r.text
        counts = r.json()["result"]["payload"]["status_counts"]
        assert counts["n_native_only"] == 0  # no point is left "native only" any more
        return int(counts["n_counted"])

    e11 = _points(_locations(cc, case_id), "E11")  # LP-08 is two points
    n_explicit = sum(1 for p in e11 if p["timestamp"]["status"] == "explicit")
    n_points = sum(1 for w in POINTS if _placed(w) is not None)
    assert counted(False) == n_explicit
    assert counted(True) == n_points
