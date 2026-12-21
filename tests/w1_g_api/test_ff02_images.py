"""FF02: JPEG, WebP, TIFF and HEIC exhibits through the API: add, manifest, rows, previews (with
orientation and TIFF pages), the host coverage table, byte-identical originals and the intake
detection. The matrix is tests/fixtures/synthetic_only/ff02_images (ledger.json). Synthetic only.
"""

from __future__ import annotations

import hashlib
import io
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.intake import detect_type
from ryuzaki_api.settings import Settings
from ryuzaki_core.ingest.image_formats import EXIF_DISPLAY

from .conftest import FakeClock

ROOT = Path(__file__).resolve().parents[2]
MATRIX = ROOT / "tests" / "fixtures" / "synthetic_only" / "ff02_images"
LEDGER: list[dict[str, Any]] = json.loads((MATRIX / "ledger.json").read_text())["files"]


@pytest.fixture
def app(
    make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock
) -> Callable[[], TestClient]:
    def factory() -> TestClient:
        return make_client(
            settings=Settings(cases_dir=tmp_path / "store"),
            audit=AuditLog(clock, tmp_path / "audit.jsonl"),
        )

    return factory


@pytest.fixture
def case(app: Callable[[], TestClient]) -> tuple[TestClient, str, dict[str, str]]:
    """A case holding every matrix file that is kept (the failed ones are refused)."""
    c = app()
    cid = c.post("/v1/cases", json={"name": "FF02 matrix"}).json()["case_id"]
    ids: dict[str, str] = {}
    for e in LEDGER:
        r = c.post(
            f"/v1/cases/{cid}/exhibits",
            files={
                "file": (e["file"], (MATRIX / e["file"]).read_bytes(), "application/octet-stream")
            },
        )
        if e.get("intake") == "failed":
            assert r.status_code == 422, (e["file"], r.text)
            continue
        assert r.status_code == 201, (e["file"], r.text)
        body = r.json()
        assert body["capabilities"]["reader"] == e["reader"]
        ids[e["file"]] = body["source"]["file_id"]
    return c, cid, ids


def _rows(c: TestClient, cid: str) -> dict[str, dict[str, Any]]:
    r = c.get(f"/v1/cases/{cid}/artifacts", params={"kind": "image", "limit": 200})
    assert r.status_code == 200, r.text
    return {row["ref"]["file_id"]: row for row in r.json()["rows"]}


def _previews(c: TestClient, cid: str, refs: list[dict[str, Any]], size: str = "thumb") -> Any:
    r = c.post(f"/v1/cases/{cid}/artifacts/previews", json={"refs": refs, "size": size})
    assert r.status_code == 200, r.text
    return r.json()


def _preview_bytes(c: TestClient, cid: str, p: dict[str, Any], size: str = "thumb") -> bytes:
    r = c.post(
        f"/v1/cases/{cid}/artifacts/preview",
        json={"ref": {**p["ref"], "derivative": p["derivative"]}, "size": size},
    )
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "image/png"
    return bytes(r.content)


def test_matrix_rows_previews_and_reasons(case: tuple[TestClient, str, dict[str, str]]) -> None:
    c, cid, ids = case
    rows = _rows(c, cid)
    by_id = {ids[e["file"]]: e for e in LEDGER if e["file"] in ids}
    images = {fid: e for fid, e in by_id.items() if e["reader"] != "unsupported"}
    assert set(rows) == set(images)
    out = _previews(c, cid, [rows[f]["ref"] for f in images])
    support = {s["format"]: s for s in out["support"]}
    assert support["heic"]["preview"] == "unavailable"
    assert support["heic"]["reason"] == "codec_unavailable"
    assert support["jpeg"]["preview"] == "available"
    assert support["jpeg"]["decoder"].startswith("pillow ")
    for p in out["previews"]:
        e = images[p["ref"]["file_id"]]
        row = rows[p["ref"]["file_id"]]
        assert (row["dimensions"]["width"], row["dimensions"]["height"]) == (
            e["width"],
            e["height"],
        )
        assert row["image"]["format"] == e["reader"].removeprefix("image_")
        if "orientation" in e:
            assert row["image"]["orientation"] == e["orientation"]
        if e["preview"] == "ready":
            assert p["status"] == "ready", (e["file"], p)
            assert p["decoder"].startswith("pillow ")
            assert _preview_bytes(c, cid, p).startswith(b"\x89PNG")
        else:
            assert (p["status"], p["reason"]) == ("unavailable", e["reason"]), e["file"]


def _red(png: bytes) -> np.ndarray[Any, Any]:
    a = np.asarray(Image.open(io.BytesIO(png)).convert("RGB")).astype(int)
    h, w = a.shape[:2]
    return np.array(
        [
            [int(a[(2 * i + 1) * h // 4, (2 * j + 1) * w // 4][0] > 150) for j in range(2)]
            for i in range(2)
        ]
    )


def test_orientation_turns_previews_not_originals(
    case: tuple[TestClient, str, dict[str, str]],
) -> None:
    c, cid, ids = case
    rows = _rows(c, cid)
    for o in (3, 6, 8):
        name = f"jpeg-orientation-{o}.jpg"
        row = rows[ids[name]]
        p = _previews(c, cid, [row["ref"]])["previews"][0]
        assert p["orientation_applied"] == o
        assert (
            _red(_preview_bytes(c, cid, p)) == EXIF_DISPLAY[o](np.array([[1, 0], [0, 0]]))
        ).all()
        # The original is returned byte for byte (audited), never turned or re-encoded.
        r = c.post(f"/v1/cases/{cid}/artifacts/content", json={"ref": row["ref"]})
        assert r.status_code == 200
        assert r.content == (MATRIX / name).read_bytes()
        assert r.headers["content-type"] == "image/jpeg"


def test_webp_original_is_served_and_tiff_heic_originals_are_not(
    case: tuple[TestClient, str, dict[str, str]],
) -> None:
    c, cid, ids = case
    rows = _rows(c, cid)
    r = c.post(
        f"/v1/cases/{cid}/artifacts/content", json={"ref": rows[ids["webp-lossy.webp"]]["ref"]}
    )
    assert r.status_code == 200 and r.headers["content-type"] == "image/webp"
    for name in ("tiff-lzw.tif", "heic-rotated.heic"):
        r = c.post(f"/v1/cases/{cid}/artifacts/content", json={"ref": rows[ids[name]]["ref"]})
        assert r.status_code == 422, name


def test_tiff_pages_resolve_and_preview_from_their_page(
    case: tuple[TestClient, str, dict[str, str]],
) -> None:
    c, cid, ids = case
    row = _rows(c, cid)[ids["tiff-three-pages.tif"]]
    assert row["image"]["n_pages"] == 3
    assert [[p["width"], p["height"]] for p in row["image"]["pages"]] == [
        [48, 24],
        [30, 40],
        [64, 16],
    ]
    refs = [{**row["ref"], "locator": {"kind": "page", "page_index": i}} for i in range(3)]
    out = _previews(c, cid, refs, "view")["previews"]
    assert [(p["width"], p["height"], p["page_index"]) for p in out] == [
        (48, 24, 0),
        (30, 40, 1),
        (64, 16, 2),
    ]
    assert len({p["derivative"]["derivative_id"] for p in out}) == 3
    assert _preview_bytes(c, cid, out[1], "view").startswith(b"\x89PNG")
    bad = {**row["ref"], "locator": {"kind": "page", "page_index": 3}}
    assert _previews(c, cid, [bad])["previews"][0]["reason"] == "ref_not_found"
    r = c.post(f"/v1/cases/{cid}/artifacts/resolve", json={"ref": bad})
    assert r.status_code == 404
    region = {"points": [{"x": 0, "y": 0}, {"x": 30, "y": 0}, {"x": 30, "y": 40}]}
    ok = {**row["ref"], "locator": {"kind": "page", "page_index": 1, "region": region}}
    assert c.post(f"/v1/cases/{cid}/artifacts/resolve", json={"ref": ok}).status_code == 200
    jpeg = _rows(c, cid)[ids["jpeg-minimal.jpg"]]["ref"]
    paged = {**jpeg, "locator": {"kind": "page", "page_index": 0}}
    assert c.post(f"/v1/cases/{cid}/artifacts/resolve", json={"ref": paged}).status_code == 422


def test_originals_are_byte_identical_and_previews_reproducible(
    app: Callable[[], TestClient], case: tuple[TestClient, str, dict[str, str]], tmp_path: Path
) -> None:
    c, cid, ids = case
    rows = _rows(c, cid)
    refs = [r["ref"] for r in rows.values()]
    first = _previews(c, cid, refs)["previews"]
    again = _previews(app(), cid, refs)["previews"]  # a reopened app over the same store
    assert [p.get("derivative") for p in first] == [p.get("derivative") for p in again]
    manifest = c.get(f"/v1/cases/{cid}/manifest").json()
    by_file = {x["source"]["file_id"]: x["source"]["file_sha256"] for x in manifest["exhibits"]}
    for e in LEDGER:
        if e["file"] in ids:
            assert by_file[ids[e["file"]]] == e["sha256"]
    kept = list((tmp_path / "store").rglob("*"))
    originals = [p for p in kept if p.is_file() and "derivatives" not in p.parts]
    digests = {hashlib.sha256(p.read_bytes()).hexdigest() for p in originals}
    assert {e["sha256"] for e in LEDGER if e["file"] in ids} <= digests


def test_bigtiff_is_kept_as_unsupported(case: tuple[TestClient, str, dict[str, str]]) -> None:
    c, cid, ids = case
    manifest = c.get(f"/v1/cases/{cid}/manifest").json()
    ex = next(x for x in manifest["exhibits"] if x["source"]["file_id"] == ids["tiff-big.tif"])
    assert (ex["artifact_kind"], ex["state"]) == ("unsupported", "unsupported")


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("jpeg-minimal.jpg", "jpeg"),
        ("webp-lossy.webp", "webp"),
        ("tiff-lzw.tif", "tiff"),
        ("tiff-big.tif", "tiff"),
        ("heic-rotated.heic", "heic"),
    ],
)
def test_intake_detects_image_types(name: str, expected: str) -> None:
    assert detect_type((MATRIX / name).read_bytes()[:8192]) == expected
