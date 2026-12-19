"""RP07: media gallery previews (`POST /artifacts/previews`, `POST /artifacts/preview`).

The case is the Harbour Dispatch demo (E1-E6) plus harbour_mixed (E7 PNG, E8 device log, E9
unsupported, E10 chat), seeded through the API by `scripts/seed_demo_case.py --mixed`. Extra
PNGs (a bomb, a corrupt file) are built in memory. Synthetic only.
"""

from __future__ import annotations

import hashlib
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
from textstyle_core.ingest.image_preview import DECODE_MAX_PIXELS, PNG_SIGNATURE

from .conftest import FakeClock

ROOT = Path(__file__).resolve().parents[2]
MIXED = ROOT / "tests" / "fixtures" / "synthetic_only" / "harbour_mixed"
E7: dict[str, Any] = json.loads((MIXED / "expected.json").read_text(encoding="utf-8"))["exhibits"][
    "E7"
]


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SEED = _script("seed_demo_case")


def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def _png(w: int, h: int, raw: bytes | None = None) -> bytes:
    raw = raw if raw is not None else (b"\x00" + bytes(w)) * h
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)
    return (
        PNG_SIGNATURE
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(raw))
        + _chunk(b"IEND", b"")
    )


@pytest.fixture
def store_dir(tmp_path: Path) -> Path:
    return tmp_path / "store"


@pytest.fixture
def audit_path(tmp_path: Path) -> Path:
    return tmp_path / "audit.jsonl"


@pytest.fixture
def app(
    make_client: Callable[..., TestClient], store_dir: Path, audit_path: Path, clock: FakeClock
) -> Callable[[], TestClient]:
    """A fresh app over the same case directory and audit file (a reopen)."""

    def factory() -> TestClient:
        return make_client(
            settings=Settings(cases_dir=store_dir), audit=AuditLog(clock, audit_path)
        )

    return factory


@pytest.fixture
def cc(app: Callable[[], TestClient]) -> TestClient:
    return app()


@pytest.fixture
def case_id(cc: TestClient) -> str:
    cid: str = SEED.seed_case(cc)
    SEED.seed_mixed(cc, cid)
    return cid


def _ref(cc: TestClient, case_id: str, file_id: str) -> dict[str, Any]:
    r = cc.get(f"/v1/cases/{case_id}/artifacts?file_id={file_id}&limit=1")
    assert r.status_code == 200, r.text
    ref: dict[str, Any] = r.json()["rows"][0]["ref"]
    return ref


def _previews(cc: TestClient, case_id: str, refs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    r = cc.post(f"/v1/cases/{case_id}/artifacts/previews", json={"refs": refs})
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    out: list[dict[str, Any]] = r.json()["previews"]
    return out


def _events(cc: TestClient, case_id: str, name: str) -> list[dict[str, Any]]:
    events = cc.get(f"/v1/cases/{case_id}/history").json()["events"]
    return [e for e in events if e["event"] == name]


def _add_png(cc: TestClient, case_id: str, file_id: str, data: bytes) -> dict[str, Any]:
    r = cc.post(
        f"/v1/cases/{case_id}/exhibits",
        files={"file": (f"{file_id}.png", data, "image/png")},
        data={"file_id": file_id},
    )
    assert r.status_code in (200, 201), r.text
    return _ref(cc, case_id, file_id)


def _preview_dir(store_dir: Path, case_id: str, file_id: str) -> Path:
    return store_dir / case_id / "derivatives" / "preview" / file_id


# -- status and determinism -------------------------------------------------------------------


def test_preview_is_made_locally_and_deterministic(
    app: Callable[[], TestClient], cc: TestClient, case_id: str, store_dir: Path
) -> None:
    ref = _ref(cc, case_id, "E7")
    (p,) = _previews(cc, case_id, [ref])
    assert p["status"] == "ready" and p["reason"] is None
    assert p["ref"] == ref and p["media_type"] == "image/png"
    assert (p["source_width"], p["source_height"]) == (E7["image"]["width"], E7["image"]["height"])
    assert max(p["width"], p["height"]) == 256
    d = p["derivative"]
    assert d["kind"] == "preview"
    # Kept inside the case's own storage, with the hash it is listed under.
    kept = _preview_dir(store_dir, case_id, "E7") / f"{d['derivative_id']}.png"
    assert hashlib.sha256(kept.read_bytes()).hexdigest() == d["derivative_sha256"]
    # A reopened app gives the same derivative; the original is unchanged.
    (again,) = _previews(app(), case_id, [ref])
    assert again["derivative"] == d
    original = store_dir / case_id / "files" / "E7.bin"
    assert hashlib.sha256(original.read_bytes()).hexdigest() == E7["sha256"]
    # Made again from scratch (the kept copy removed): the same bytes and hash.
    for f in _preview_dir(store_dir, case_id, "E7").iterdir():
        f.unlink()
    (fresh,) = _previews(app(), case_id, [ref])
    assert fresh["derivative"] == d


def test_derivative_is_recorded_once(cc: TestClient, case_id: str) -> None:
    ref = _ref(cc, case_id, "E7")
    _previews(cc, case_id, [ref])
    _previews(cc, case_id, [ref])
    added = _events(cc, case_id, "derivative_added")
    assert len(added) == 1
    assert added[0]["derivative_kind"] == "preview" and added[0]["file_id"] == "E7"
    # A status read shows no content, so it is not a viewing.
    assert not [
        e for e in _events(cc, case_id, "content_viewed") if e.get("kind") == "artifact_image"
    ]


def test_exif_capture_time_is_metadata_with_its_offset(cc: TestClient, case_id: str) -> None:
    (p,) = _previews(cc, case_id, [_ref(cc, case_id, "E7")])
    t = p["capture_time"]
    want = E7["timestamps"][0]
    assert t["tag"] == "DateTimeOriginal" and t["basis"] == "exif_device_clock"
    assert t["offset_status"] == "recorded" and t["offset"] == want["raw"].split(" ")[-1]
    assert t["utc"].replace("Z", "+00:00") == want["utc"]
    # The table row is placed from the same reading (RP11, one image-metadata reader): explicit,
    # because the offset is written, at the same UTC instant.
    row = cc.get(f"/v1/cases/{case_id}/artifacts?file_id=E7").json()["rows"][0]
    assert row["time_status"] == "explicit" and row["timestamp"]["utc"] == t["utc"]
    assert row["native_time"] == want["raw"]


def test_one_bad_item_never_hides_the_others(cc: TestClient, case_id: str) -> None:
    side = int(DECODE_MAX_PIXELS**0.5) + 1
    bomb = _add_png(cc, case_id, "E11", _png(side, side))
    corrupt = _add_png(cc, case_id, "E12", _png(4, 4, raw=b"\x00" * 3))
    e7 = _ref(cc, case_id, "E7")
    refs = [
        bomb,
        _ref(cc, case_id, "E8"),
        e7,
        corrupt,
        _ref(cc, case_id, "E9"),
        {**e7, "case_id": "0" * 32},
        {**e7, "parse_revision": "0" * 32},
    ]
    out = _previews(cc, case_id, refs)
    assert [(p["status"], p["reason"]) for p in out] == [
        ("unavailable", "pixels_exceeded"),
        ("unavailable", "not_an_image"),
        ("ready", None),
        ("unavailable", "corrupt"),
        ("unavailable", "not_an_image"),
        ("unavailable", "ref_other_case"),
        ("unavailable", "revision_incompatible"),
    ]
    assert out[0]["source_width"] == side and out[0]["derivative"] is None
    # The rest of the evidence is untouched: the table still lists every exhibit.
    files = {r["file_id"] for r in cc.get(f"/v1/cases/{case_id}/artifacts").json()["sources"]}
    assert {"E7", "E8", "E9", "E11", "E12"} <= files


def test_oversized_lists_are_refused(cc: TestClient, case_id: str) -> None:
    ref = _ref(cc, case_id, "E7")
    r = cc.post(f"/v1/cases/{case_id}/artifacts/previews", json={"refs": [ref] * 101})
    assert r.status_code == 400 and r.json()["code"] == "malformed_request"
    r = cc.post(f"/v1/cases/{case_id}/artifacts/previews", json={"refs": []})
    assert r.status_code == 400


# -- the audited content route ----------------------------------------------------------------


def test_preview_bytes_are_audited_and_sandboxed(
    cc: TestClient, case_id: str, store_dir: Path
) -> None:
    (p,) = _previews(cc, case_id, [_ref(cc, case_id, "E7")])
    body = {"ref": {**p["ref"], "derivative": p["derivative"]}}
    r = cc.post(f"/v1/cases/{case_id}/artifacts/preview", json=body)
    assert r.status_code == 200
    assert r.content.startswith(PNG_SIGNATURE)
    assert hashlib.sha256(r.content).hexdigest() == p["derivative"]["derivative_sha256"]
    assert r.headers["content-type"] == "image/png"
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-security-policy"] == "sandbox"
    views = [e for e in _events(cc, case_id, "content_viewed") if e.get("kind") == "artifact_image"]
    assert len(views) == 1
    v = views[0]
    assert v["file_id"] == "E7" and v["file_sha256"] == E7["sha256"]
    assert v["derivative_id"] == p["derivative"]["derivative_id"]
    assert v["derivative_kind"] == "preview" and v["artifact_id"] == p["artifact_id"]


def test_preview_route_checks_the_derivative(cc: TestClient, case_id: str) -> None:
    (p,) = _previews(cc, case_id, [_ref(cc, case_id, "E7")])
    url = f"/v1/cases/{case_id}/artifacts/preview"
    d = p["derivative"]
    assert cc.post(url, json={"ref": p["ref"]}).json()["code"] == "content_unsupported"
    ocr = {**d, "kind": "text_ocr"}
    assert cc.post(url, json={"ref": {**p["ref"], "derivative": ocr}}).status_code == 422
    other = {**d, "derivative_id": "0" * 32}
    r = cc.post(url, json={"ref": {**p["ref"], "derivative": other}})
    assert r.status_code == 404 and r.json()["code"] == "ref_not_found"
    changed = {**d, "derivative_sha256": "0" * 64}
    r = cc.post(url, json={"ref": {**p["ref"], "derivative": changed}})
    assert r.status_code == 409 and r.json()["code"] == "derivative_changed"
    e8 = _ref(cc, case_id, "E8")
    r = cc.post(url, json={"ref": {**e8, "derivative": d}})
    assert r.status_code == 422
    assert not [
        e for e in _events(cc, case_id, "content_viewed") if e.get("kind") == "artifact_image"
    ]


def test_unavailable_preview_has_no_bytes(cc: TestClient, case_id: str) -> None:
    bomb = _add_png(cc, case_id, "E11", _png(9000, 1))
    (p,) = _previews(cc, case_id, [bomb])
    assert p["reason"] == "dimensions_exceeded"
    fake = {"derivative_id": "0" * 32, "kind": "preview", "derivative_sha256": "0" * 64}
    r = cc.post(
        f"/v1/cases/{case_id}/artifacts/preview", json={"ref": {**bomb, "derivative": fake}}
    )
    assert r.status_code == 422 and r.json()["code"] == "preview_unavailable"


def test_no_bytes_when_the_audit_fails(
    cc: TestClient, case_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    (p,) = _previews(cc, case_id, [_ref(cc, case_id, "E7")])
    from textstyle_api.cases import CaseStore

    def fail(*_a: Any, **_k: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(CaseStore, "record", fail)
    r = cc.post(
        f"/v1/cases/{case_id}/artifacts/preview",
        json={"ref": {**p["ref"], "derivative": p["derivative"]}},
    )
    assert r.status_code == 500 and PNG_SIGNATURE not in r.content


# -- deletion ---------------------------------------------------------------------------------


def test_previews_go_with_the_exhibit_and_the_case(
    cc: TestClient, case_id: str, store_dir: Path
) -> None:
    ref = _ref(cc, case_id, "E7")
    _previews(cc, case_id, [ref])
    folder = _preview_dir(store_dir, case_id, "E7")
    assert any(folder.iterdir())
    assert cc.delete(f"/v1/cases/{case_id}/files/E7").status_code == 204
    assert not folder.exists()
    (gone,) = _previews(cc, case_id, [ref])
    assert gone["status"] == "unavailable" and gone["reason"] == "source_deleted"
    # Re-added under a new label, previewed again, then the whole case is deleted.
    again = _add_png(cc, case_id, "E11", (MIXED / E7["filename"]).read_bytes())
    _previews(cc, case_id, [again])
    assert any(_preview_dir(store_dir, case_id, "E11").iterdir())
    assert cc.delete(f"/v1/cases/{case_id}").status_code == 204
    assert not (store_dir / case_id).exists()


def test_nothing_identifying_reaches_logs_or_the_trail(
    cc: TestClient, case_id: str, caplog: pytest.LogCaptureFixture, audit_path: Path
) -> None:
    caplog.set_level(logging.DEBUG)
    (p,) = _previews(cc, case_id, [_ref(cc, case_id, "E7")])
    cc.post(
        f"/v1/cases/{case_id}/artifacts/preview",
        json={"ref": {**p["ref"], "derivative": p["derivative"]}},
    )
    trail = audit_path.read_text(encoding="utf-8")
    for secret in (E7["filename"], "2026:03:12 21:40:12"):
        assert secret not in trail and secret not in caplog.text
