"""Full-site review: "Export selected" exports the ticked rows (a `selection` export item).

The selection is the review toolbar's: listed refs, or a Shift-range resolved on the server in
the pinned snapshot's table order (as RP05 and the exhibit builder resolve it). Each artifact
is metadata only: no message text, no display labels; the export is recorded in the trail.
SYNTHETIC ONLY (harbour_demo + harbour_mixed)."""

from __future__ import annotations

import importlib.util
import json
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings

from .conftest import FakeClock

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests/fixtures/synthetic_only"


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SEED = _script("seed_demo_case")


def _texts() -> list[str]:
    out: list[str] = []
    for d in ("harbour_demo", "harbour_mixed"):
        for p in sorted((FIX / d).glob("E*.json")):
            if p.name == "E7-ocr.json":
                continue
            data = json.loads(p.read_text(encoding="utf-8"))
            for m in data.get("messages", []):
                c = m.get("content") or m.get("text")
                if isinstance(c, str) and len(c) >= 12:
                    out.append(c)
    return out


TEXTS = _texts()


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock) -> TestClient:
    return make_client(
        settings=Settings(cases_dir=tmp_path / "store"),
        audit=AuditLog(clock, tmp_path / "audit.jsonl"),
    )


@pytest.fixture
def case_id(cc: TestClient) -> str:
    cid: str = SEED.seed_case(cc)
    SEED.seed_mixed(cc, cid)
    return cid


def _page(cc: TestClient, case_id: str, query: str = "limit=200") -> dict[str, Any]:
    r = cc.get(f"/v1/cases/{case_id}/artifacts?{query}")
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


def _export(cc: TestClient, case_id: str, item: dict[str, Any]) -> dict[str, Any]:
    r = cc.post(f"/v1/cases/{case_id}/exports", json={"items": [item]})
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


def test_listed_rows_export_as_metadata_only(cc: TestClient, case_id: str) -> None:
    page = _page(cc, case_id)
    snap = page["snapshot"]["snapshot_id"]
    msg = next(r for r in page["rows"] if r["kind"] == "message")
    others = [
        next(r for r in _page(cc, case_id, f"file_id={f}&limit=5")["rows"]) for f in ("E7", "E8")
    ]
    refs = [msg["ref"], *(r["ref"] for r in others), msg["ref"]]  # a repeat is listed once
    out = _export(cc, case_id, {"kind": "selection", "snapshot_id": snap, "items": refs})
    doc = out["document"]
    item = doc["items"][0]
    assert item["kind"] == "selection" and item["status"] == "available"
    arts = item["artifacts"]
    assert [a["artifact_id"] for a in arts] == [
        msg["artifact_id"],
        *(r["artifact_id"] for r in others),
    ]
    assert [a["kind"] for a in arts] == ["message", "image", "record"]
    assert all(a["status"] == "available" for a in arts)
    # The message carries its event metadata without display labels; the others no event.
    assert arts[0]["event"] is not None and "account_label" not in arts[0]["event"]
    assert arts[1]["event"] is None and arts[2]["event"] is None
    assert doc["contains_message_text"] is False
    text = json.dumps(out)
    assert len(TEXTS) > 20
    assert not [t for t in TEXTS if t in text]
    # The exhibits it names are in the provenance list.
    assert {"E7", "E8"} <= {s["file_id"] for s in doc["sources"]}
    # Recorded before the response: the trail has the export with its hash and one item.
    hist = cc.get(f"/v1/cases/{case_id}/history").json()["events"]
    ev = [e for e in hist if e["event"] == "case_exported"][-1]
    assert ev["export_sha256"] == out["document_sha256"] and ev["n_items"] == 1


def test_a_shift_range_resolves_on_the_server(cc: TestClient, case_id: str) -> None:
    page = _page(cc, case_id)
    snap = page["snapshot"]["snapshot_id"]
    rows = page["rows"]
    rng = {
        "anchor_id": rows[9]["artifact_id"],
        "focus_id": rows[2]["artifact_id"],
        "scope": {},
        "snapshot_id": snap,
        "expected_revs": {rows[2]["artifact_id"]: 0},
    }
    out = _export(cc, case_id, {"kind": "selection", "snapshot_id": snap, "range": rng})
    item = out["document"]["items"][0]
    assert [a["artifact_id"] for a in item["artifacts"]] == [r["artifact_id"] for r in rows[2:10]]
    # The selection echoes ids and the table query only, not the revisions seen.
    assert "expected_revs" not in item["selection"]["range"]
    # Same selection, same snapshot: the same document bytes.
    again = _export(cc, case_id, {"kind": "selection", "snapshot_id": snap, "range": rng})
    assert again["document_sha256"] == out["document_sha256"]


def test_stale_ranges_other_cases_and_bad_requests(cc: TestClient, case_id: str) -> None:
    page = _page(cc, case_id)
    rows = page["rows"]
    stale = "0" * 32
    rng = {"anchor_id": rows[0]["artifact_id"], "focus_id": rows[1]["artifact_id"], "scope": {}}
    out = _export(
        cc,
        case_id,
        {"kind": "selection", "snapshot_id": stale, "range": {**rng, "snapshot_id": stale}},
    )
    item = out["document"]["items"][0]
    assert item["status"] == "unavailable" and item["reason"] == "snapshot_changed"
    assert item["artifacts"] is None
    # A ref of another case is an unavailable artifact, never looked up there.
    other = {**rows[0]["ref"], "case_id": "f" * 32}
    snap = page["snapshot"]["snapshot_id"]
    out = _export(cc, case_id, {"kind": "selection", "snapshot_id": snap, "items": [other]})
    art = out["document"]["items"][0]["artifacts"][0]
    assert art["status"] == "unavailable" and art["reason"] == "ref_other_case"
    # Neither or both of items and range: 400; an empty list: 400.
    url = f"/v1/cases/{case_id}/exports"
    for bad in (
        {"kind": "selection", "snapshot_id": snap},
        {"kind": "selection", "snapshot_id": snap, "items": []},
        {
            "kind": "selection",
            "snapshot_id": snap,
            "items": [rows[0]["ref"]],
            "range": {**rng, "snapshot_id": snap},
        },
    ):
        r = cc.post(url, json={"items": [bad]})
        assert r.status_code in (400, 422), r.text
    # A range over more than 200 rows is refused with the export's own bound.
    first = _page(cc, case_id)
    later = _page(cc, case_id, f"limit=200&cursor={first['next_cursor']}")["rows"]
    big = {
        "anchor_id": first["rows"][0]["artifact_id"],
        "focus_id": later[0]["artifact_id"],
        "scope": {},
        "snapshot_id": snap,
    }
    r = cc.post(url, json={"items": [{"kind": "selection", "snapshot_id": snap, "range": big}]})
    assert r.status_code == 422 and r.json()["code"] == "selection_too_large"
    assert "export selection" in r.json()["message"]
