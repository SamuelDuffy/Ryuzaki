"""Phase 08 reconstruction routes on Telegram, email and WhatsApp exports.

Each case holds one platform's synthetic fixture (tests/fixtures/synthetic_only/reconstruction/
<platform>/). Expected values come from its expected.json, which the simulator derived from its
truth and the platform's identity rule, never from the API. Synthetic only.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api import dependencies
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.settings import Settings

from .conftest import FakeClock

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "synthetic_only" / "reconstruction"
MIME = {"json": "application/json", "mbox": "application/mbox", "txt": "text/plain"}


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock) -> TestClient:
    return make_client(
        settings=Settings(cases_dir=tmp_path / "store"),
        audit=AuditLog(clock, tmp_path / "audit.jsonl"),
    )


def _expected(platform: str) -> dict[str, Any]:
    out: dict[str, Any] = json.loads((FIX / platform / "expected.json").read_text("utf-8"))
    return out


def _seed(c: TestClient, platform: str, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(dependencies, "stored_derivatives", lambda _s, _c: [])
    cid: str = c.post("/v1/cases", json={"name": f"Reconstruction {platform}"}).json()["case_id"]
    for fid, name in _expected(platform)["files"].items():
        raw = (FIX / platform / name).read_bytes()
        files = {"file": (name, raw, MIME[name.rsplit(".", 1)[1]])}
        r = c.post(f"/v1/cases/{cid}/files", files=files, data={"file_id": fid})
        assert r.status_code == 201, r.text
    return cid


def _get(c: TestClient, case_id: str, **params: Any) -> dict[str, Any]:
    r = c.get(f"/v1/cases/{case_id}/reconstruction", params=params)
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()["result"]
    return out


def _texts_and_names(platform: str) -> list[str]:
    """Every message text and account label of the fixture (to check none is returned)."""
    out: list[str] = []
    for name in _expected(platform)["files"].values():
        raw = (FIX / platform / name).read_text("utf-8")
        if platform == "telegram":
            for m in json.loads(raw)["messages"]:
                out += [m["text"], m["from"]]
        elif platform == "email":
            out += re.findall(r"^\w[^:\n]*\(\d+\.\d+\)$", raw, flags=re.M)
            out += re.findall(r"^From: (\S+)$", raw, flags=re.M)
        else:
            for line in filter(None, raw.splitlines()):
                who, _, text = line.split(" - ", 1)[1].partition(": ")
                out += [who, text]
    assert out
    return out


@pytest.mark.parametrize("platform", ["telegram", "email"])
def test_grounded_platform_is_reconciled(
    cc: TestClient,
    platform: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    exp = _expected(platform)
    case_id = _seed(cc, platform, monkeypatch)
    res = _get(cc, case_id)
    assert (res["status"], res["observation_class"]) == ("ready", "derived_measurement")
    p = res["payload"]
    c = p["counts"]
    assert c["n_observations"] == exp["n_observations"]
    assert c["n_records"] == exp["n_records"]
    assert c["n_combined"] == exp["n_joined"]
    assert c["n_conflict"] == exp["n_conflict_records"]
    assert c["n_replies_missing"] == exp["n_reply_targets_absent"]
    assert c["n_possible_duplicates"] >= 1
    ex = {e["file_id"]: e for e in p["exhibits"]}
    assert {e["importer"] for e in ex.values()} == {platform}
    if platform == "telegram":
        assert ex["E1"]["namespace"] == ex["E2"]["namespace"] != ex["E3"]["namespace"]
        assert ex["E1"]["namespace"].startswith("telegram:chat:")
        # A basic group with the same chat id: ids numbered per account, never joined.
        assert (ex["E4"]["state"], ex["E4"]["namespace"]) == ("no_conversation_id", None)
        assert all(r["exhibits"] == ["E4"] for r in p["records"] if "E4" in r["exhibits"])
    else:
        assert {e["state"] for e in ex.values()} == {"grounded"}
        assert {e["namespace"] for e in ex.values()} == {"email:message-id"}
    assert all(r["exhibits"] == ["E3"] for r in p["records"] if "E3" in r["exhibits"])
    refs = [
        (o["ref"]["file_id"], o["ref"]["row_index"]) for r in p["records"] for o in r["occurrences"]
    ]
    assert len(refs) == len(set(refs)) == c["n_observations"]
    for r in p["records"]:
        if r["kind"] == "combined":
            assert {x["name"]: x["result"] for x in r["checks"]}["native_id"] == "agree"
        if r["kind"] == "conflict":
            assert any(x["result"] == "differ" for x in r["checks"])
    # No text or account label leaves the request.
    out = json.dumps(res)
    trail = (tmp_path / "audit.jsonl").read_text("utf-8")
    for s in _texts_and_names(platform):
        assert s not in out and s not in trail and s not in caplog.text
    # One export alone is inconclusive.
    one = _get(cc, case_id, file_id=["E1"])
    assert (one["status"], one["reasons"]) == ("insufficient", ["no_overlapping_exports"])


def test_email_decision_joins_a_possible_duplicate(
    cc: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    case_id = _seed(cc, "email", monkeypatch)
    dup = next(d for d in _get(cc, case_id)["payload"]["possible_duplicates"])
    url = f"/v1/cases/{case_id}/reconstruction/decisions"
    body = {"kind": "same_record", "refs": dup["refs"], "basis": "case_documents"}
    r = cc.post(url, json=body)
    assert r.status_code == 201, r.text
    joined = [
        x for x in _get(cc, case_id)["payload"]["records"] if x["kind"] == "examiner_combined"
    ]
    assert len(joined) == 1 and joined[0]["decision_ids"] == [r.json()["decision_id"]]


def test_whatsapp_exports_join_nothing(cc: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    exp = _expected("whatsapp")
    case_id = _seed(cc, "whatsapp", monkeypatch)
    res = _get(cc, case_id)
    assert (res["status"], res["reasons"]) == ("insufficient", ["no_overlapping_exports"])
    p = res["payload"]
    assert {(e["importer"], e["state"]) for e in p["exhibits"]} == {
        ("whatsapp", "format_not_supported")
    }
    assert p["counts"]["n_records"] == exp["n_records"] == exp["n_observations"]
    assert p["counts"]["n_combined"] == p["counts"]["n_conflict"] == 0
    assert all(r["kind"] == "single" for r in p["records"])
    assert p["possible_duplicates"]
    out = json.dumps(res)
    for s in _texts_and_names("whatsapp"):
        assert s not in out
