"""Gap 6 exported-artifact routes: read-only, snapshot-bound, text withheld from the listing;
the byte view is audited before bytes are returned and the exhibit is never changed.
Fixture: tests/fixtures/synthetic_only/exported_artifacts."""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.settings import Settings

from .conftest import FakeClock

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "exported_artifacts"
EXP: dict[str, Any] = json.loads((FIX / "expected.json").read_text(encoding="utf-8"))["files"]
FILES = [
    ("E1", "harbour-prefs.plist"),
    ("E2", "NTUSER-synthetic.DAT"),
    ("E3", "MFT-synthetic.bin"),
    ("E4", "bad-fixup-MFT.bin"),
    ("E5", "harbour-prefs-xml.plist"),
]


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock) -> TestClient:
    return make_client(
        settings=Settings(cases_dir=tmp_path / "store"),
        audit=AuditLog(clock, tmp_path / "audit.jsonl"),
    )


def _seed(c: TestClient, extra: list[tuple[str, str, bytes]] | None = None) -> str:
    r = c.post("/v1/cases", json={"name": "Exported artifacts (synthetic)"})
    assert r.status_code == 201
    cid: str = r.json()["case_id"]
    items = [(f, n, (FIX / n).read_bytes()) for f, n in FILES] + (extra or [])
    for fid, name, data in items:
        r = c.post(
            f"/v1/cases/{cid}/exhibits",
            files={"file": (name, data, "application/octet-stream")},
            data={"file_id": fid},
        )
        assert r.status_code == 201, r.text
    return cid


def _parse(c: TestClient, cid: str, fid: str, body: dict[str, Any] | None = None) -> Any:
    return c.post(f"/v1/cases/{cid}/exhibits/{fid}/artifact-parse", json=body or {})


def _bytes(c: TestClient, cid: str, fid: str, body: dict[str, Any]) -> Any:
    return c.post(f"/v1/cases/{cid}/exhibits/{fid}/artifact-bytes", json=body)


def test_parse_each_format(cc: TestClient) -> None:
    cid = _seed(cc)
    for fid, name in FILES:
        r = _parse(cc, cid, fid)
        assert r.status_code == 200, r.text
        assert r.headers["cache-control"] == "no-store"
        res = r.json()["result"]
        assert res["feature"] == "exported_artifact_parse"
        assert res["observation_class"] == "observed_fact"
        p = res["payload"]
        assert p["status"] == "experimental" and p["source_written"] is False
        assert p["format"] == EXP[name]["format"]
        assert p["file_sha256"] == EXP[name]["sha256"]
        by = {e["path"]: e for e in p["entries"]}
        for path, want in EXP[name].get("entries", {}).items():
            assert by[path]["offset"] == want["offset"], (name, path)
        # Text values are withheld from the listing.
        assert "Synthetic" not in r.text and "Examiner" not in r.text
        if name.startswith("bad-"):
            assert res["status"] == "partial" and "parse_errors" in res["reasons"]
            assert p["errors"][0]["code"] == "fixup_mismatch"
        else:
            assert res["status"] == "ready"


def test_times_keep_basis(cc: TestClient) -> None:
    cid = _seed(cc)
    p = _parse(cc, cid, "E1").json()["result"]["payload"]
    created = next(e for e in p["entries"] if e["path"] == "/created")
    want = EXP["harbour-prefs.plist"]["entries"]["/created"]["time"]
    assert created["times"][0] == {
        "name": "date",
        "raw": want["raw"],
        "basis": "apple_absolute_2001_utc",
        "utc": want["utc"],
        "offset": want["offset"],
        "length": 8,
    }
    p = _parse(cc, cid, "E2").json()["result"]["payload"]
    assert p["header_times"][0]["basis"] == "windows_filetime_utc"


def test_byte_view_audited_and_decoded(
    cc: TestClient, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    cid = _seed(cc)
    p = _parse(cc, cid, "E2").json()["result"]["payload"]
    e = next(x for x in p["entries"] if x["path"] == "ROOT\\Software\\Harbour:LastUser")
    r = _bytes(cc, cid, "E2", {"entry": e["index"]})
    assert r.status_code == 200, r.text
    v = r.json()
    data = (FIX / "NTUSER-synthetic.DAT").read_bytes()
    assert (
        bytes.fromhex(v["bytes_hex"])
        == data[v["window_offset"] : v["window_offset"] + len(v["bytes_hex"]) // 2]
    )
    assert v["highlight_offset"] == e["offset"] and v["decoded"] == "Synthetic Examiner"
    assert v["decoded_kind"] == "text"
    audit = (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    viewed = [json.loads(line) for line in audit.splitlines() if "exported_artifact_bytes" in line]
    assert viewed and "Synthetic" not in audit
    assert "Synthetic" not in caplog.text
    # A parse error opens at its offset with its entry.
    q = _parse(cc, cid, "E4").json()["result"]["payload"]
    r = _bytes(cc, cid, "E4", {"error": 0})
    assert r.status_code == 200
    assert (
        r.json()["highlight_offset"] == q["errors"][0]["offset"]
        and r.json()["entry"]["path"] == "#2"
    )


def test_source_never_written(cc: TestClient, tmp_path: Path) -> None:
    cid = _seed(cc)
    store = tmp_path / "store"
    before = {
        p: (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
        for p in store.rglob("*")
        if p.is_file() and "audit" not in p.name
    }
    for fid, _ in FILES:
        assert _parse(cc, cid, fid).status_code == 200
        assert _bytes(cc, cid, fid, {"offset": 0}).status_code == 200
    for p, (digest, mtime) in before.items():
        if p.exists() and p.suffix not in (".json", ".jsonl"):
            assert (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns) == (
                digest,
                mtime,
            ), p


def test_errors(cc: TestClient) -> None:
    cid = _seed(cc, [("E9", "notes.bin", b"not an artifact")])
    r = _parse(cc, cid, "E9")
    assert (r.status_code, r.json()["code"]) == (422, "unsupported_format")
    assert _parse(cc, cid, "E1", {"snapshot_id": "0" * 32}).status_code == 409
    assert _parse(cc, cid, "E8").status_code == 404
    assert _bytes(cc, cid, "E1", {}).json()["code"] == "target_required"
    assert _bytes(cc, cid, "E1", {"entry": 0, "offset": 0}).json()["code"] == "target_required"
    assert _bytes(cc, cid, "E1", {"entry": 99999}).json()["code"] == "entry_not_found"
    assert _bytes(cc, cid, "E1", {"error": 0}).json()["code"] == "error_not_found"
    assert _bytes(cc, cid, "E1", {"offset": 10**9}).json()["code"] == "offset_not_found"
