"""file-triage: type discrepancies and known-file hash sets, over the synthetic fixture
tests/fixtures/synthetic_only/file_checks (files with wrong extensions, an mbox whose attachments
claim the wrong type, two hash sets), checked against its hand-written expected.json."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.settings import Settings
from ryuzaki_core.file_checks import FILE_TYPE_DETECTOR, FILE_TYPE_DETECTOR_VERSION
from ryuzaki_core.schemas.file_checks import FileChecksResult

from .conftest import FakeClock

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "file_checks"
EXPECTED: dict[str, Any] = json.loads((FIX / "expected.json").read_text())


@pytest.fixture
def audit(clock: FakeClock, tmp_path: Path) -> AuditLog:
    return AuditLog(clock, tmp_path / "audit.jsonl")


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, audit: AuditLog) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=audit)


def _case(cc: TestClient) -> str:
    case_id: str = cc.post("/v1/cases", json={"name": "File triage synthetic"}).json()["case_id"]
    for fid, ex in EXPECTED["exhibits"].items():
        data = (FIX / ex["filename"]).read_bytes()
        if ex["upload"] == "files":
            r = cc.post(
                f"/v1/cases/{case_id}/files",
                files={"file": (ex["filename"], data, ex["mime"])},
                data={"file_id": fid},
            )
        else:
            r = cc.post(
                f"/v1/cases/{case_id}/exhibits",
                files={"file": (ex["filename"], data, "application/octet-stream")},
                data={"file_id": fid},
            )
        assert r.status_code == 201, r.text
    return case_id


def _import(cc: TestClient, case_id: str, name: str) -> Any:
    meta = EXPECTED["hash_sets"][name]
    return cc.post(
        f"/v1/cases/{case_id}/hash-sets",
        files={"file": (name, (FIX / name).read_bytes(), "text/csv")},
        data={"name": meta["name"], "version": meta["version"], "disposition": meta["disposition"]},
    )


@pytest.fixture
def case_id(cc: TestClient) -> str:
    cid = _case(cc)
    for name in EXPECTED["hash_sets"]:
        assert _import(cc, cid, name).status_code == 201
    return cid


def _checks(cc: TestClient, case_id: str, **params: Any) -> dict[str, Any]:
    r = cc.get(f"/v1/cases/{case_id}/file-checks", params=params)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    FileChecksResult.model_validate(r.json()["result"])
    return dict(r.json())


def _key(item: dict[str, Any]) -> tuple[str, str, str | None]:
    return (item["target"], item["file_id"], item["filename"])


def test_every_exhibit_and_attachment_matches_the_hand_written_expectations(
    cc: TestClient, case_id: str
) -> None:
    body = _checks(cc, case_id)
    result = body["result"]
    assert result["feature"] == "file_checks"
    assert result["observation_class"] == "observed_fact"
    assert result["status"] == "ready"
    payload = result["payload"]
    assert payload["detector"] == FILE_TYPE_DETECTOR
    assert payload["detector_version"] == FILE_TYPE_DETECTOR_VERSION
    got = {_key(i): i for i in payload["items"]}
    assert len(got) == len(EXPECTED["items"])
    events = cc.get(f"/v1/cases/{case_id}/evidence/events").json()["events"]
    for exp in EXPECTED["items"]:
        item = got[(exp["target"], exp["file_id"], exp["filename"])]
        ft = item["file_type"]
        assert ft["detected_media_type"] == exp["detected"], exp["filename"]
        assert ft["method"] == exp["method"], exp["filename"]
        assert ft["status"] == exp["status"], exp["filename"]
        assert ft["detector_version"] == FILE_TYPE_DETECTOR_VERSION
        assert [[c["value"], c["consistent"]] for c in ft["claims"]] == exp["claims"]
        flags = [m for m in item["hash_matches"] if m["disposition"] == "flag"]
        known = [m for m in item["hash_matches"] if m["disposition"] == "known_good"]
        if exp["flag"] is None:
            assert not flags
        else:
            assert [(m["name"], m["version"], m["entry_name"] or "") for m in flags] == [
                ("Synthetic watch list", "v3", exp["flag"])
            ]
        if exp["known_good"] is None:
            assert not known
        else:
            assert [m["entry_name"] for m in known] == [exp["known_good"]]
        if exp["target"] == "attachment":
            att = item["attachment"]
            assert att["link"] == "linked"
            parent = next(
                e["ref"]
                for e in events
                if e["ref"]["file_id"] == "E1" and e["ref"]["row_index"] == exp["parent_row"]
            )
            assert att["parent"] == parent
            assert item["sha256"] is not None
    cov = {c["name"]: c["count"] for c in result["coverage"]}
    assert cov == {
        "exhibits": 5,
        "attachments": 3,
        "type_mismatch": 3,
        "type_not_read": 0,
        "hash_flagged": 2,
        "hash_known_good": 1,
    }
    assert [s["n_hashes"] for s in payload["hash_sets"]] == [4, 2]


def test_without_hash_sets_types_are_still_checked_and_nothing_matches(cc: TestClient) -> None:
    cid = _case(cc)
    items = _checks(cc, cid)["result"]["payload"]["items"]
    assert all(not i["hash_matches"] for i in items)
    assert sum(i["file_type"]["status"] == "mismatch" for i in items) == 3


def test_the_snapshot_pin_and_a_missing_source(
    cc: TestClient, case_id: str, tmp_path: Path
) -> None:
    snap = _checks(cc, case_id)["snapshot"]["snapshot_id"]
    assert _checks(cc, case_id, snapshot_id=snap)["snapshot"]["snapshot_id"] == snap
    r = cc.get(f"/v1/cases/{case_id}/file-checks", params={"snapshot_id": "0" * 32})
    assert r.status_code == 409 and r.json()["code"] == "snapshot_changed"
    (tmp_path / "store" / case_id / "files" / "E5.bin").unlink()
    result = _checks(cc, case_id)["result"]
    assert result["status"] == "partial"
    assert result["reasons"] == ["source_unavailable"]
    e5 = next(i for i in result["payload"]["items"] if i["file_id"] == "E5")
    assert e5["file_type"]["status"] == "not_read"
    assert e5["file_type"]["method"] is None


def test_hash_set_import_list_duplicate_and_delete_are_audited_without_names(
    cc: TestClient, case_id: str, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    sets = cc.get(f"/v1/cases/{case_id}/hash-sets").json()["hash_sets"]
    assert [(s["name"], s["disposition"], s["format"]) for s in sets] == [
        ("Synthetic reference set", "known_good", "ryuzaki-hashset-csv-v1"),
        ("Synthetic watch list", "flag", "ryuzaki-hashset-csv-v1"),
    ]
    again = _import(cc, case_id, "flag.csv")
    assert again.status_code == 409 and again.json()["code"] == "hash_set_exists"
    flag_id = sets[1]["set_id"]
    assert cc.delete(f"/v1/cases/{case_id}/hash-sets/{flag_id}").status_code == 204
    assert cc.delete(f"/v1/cases/{case_id}/hash-sets/{flag_id}").status_code == 404
    items = _checks(cc, case_id)["result"]["payload"]["items"]
    assert not any(m["disposition"] == "flag" for i in items for m in i["hash_matches"])

    history = cc.get(f"/v1/cases/{case_id}/history").json()["events"]
    hs = [e for e in history if e["event"].startswith("hash_set_")]
    assert [(e["event"], e["hash_set_disposition"], e["n_hashes"]) for e in hs] == [
        ("hash_set_imported", "known_good", 4),
        ("hash_set_imported", "flag", 2),
        ("hash_set_removed", "flag", 2),
    ]
    assert hs[1]["hash_set_id"] == flag_id
    trail = (tmp_path / "audit.jsonl").read_text()
    logs = caplog.text
    for secret in ("Synthetic watch list", "Synthetic reference set", "berth-map", "readme.txt"):
        assert secret not in trail
        assert secret not in logs


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"sha256,file_name\nnot-a-hash,x\n", "hash_set_invalid"),
        (b"md5,file_name\n" + b"0" * 32 + b",x\n", "hash_set_invalid"),
        (b"\xff\xfe\x00bad", "hash_set_invalid"),
        (b"# only a comment\n", "hash_set_empty"),
        (b"sha256\n", "hash_set_empty"),
    ],
)
def test_a_malformed_hash_set_is_refused_whole(cc: TestClient, data: bytes, code: str) -> None:
    cid = _case(cc)
    r = cc.post(
        f"/v1/cases/{cid}/hash-sets",
        files={"file": ("bad.csv", data, "text/csv")},
        data={"name": "Bad", "version": "1", "disposition": "flag"},
    )
    assert r.status_code == 422 and r.json()["code"] == code
    assert "not-a-hash" not in r.text
    assert cc.get(f"/v1/cases/{cid}/hash-sets").json()["hash_sets"] == []


def test_the_hash_set_route_refuses_an_unknown_disposition(cc: TestClient) -> None:
    cid = _case(cc)
    r = cc.post(
        f"/v1/cases/{cid}/hash-sets",
        files={"file": ("flag.csv", (FIX / "flag.csv").read_bytes(), "text/csv")},
        data={"name": "x", "version": "1", "disposition": "maybe"},
    )
    assert r.status_code == 400


def _row_key(row: dict[str, Any]) -> str:
    loc = row["ref"]["locator"]
    part = {"message": f"m{loc.get('row_index')}", "image": "i", "whole": "w"}[loc["kind"]]
    return f"{row['ref']['file_id']}:{part}"


def _rows(cc: TestClient, case_id: str, filters: list[str], **extra: Any) -> dict[str, Any]:
    r = cc.get(
        f"/v1/cases/{case_id}/artifacts", params={"file_check": filters, "limit": 200, **extra}
    )
    assert r.status_code == 200, r.text
    return dict(r.json())


@pytest.mark.parametrize("combo", list(EXPECTED["filters"]))
def test_the_artifact_table_filter(cc: TestClient, case_id: str, combo: str) -> None:
    page = _rows(cc, case_id, combo.split(","))
    assert sorted(_row_key(r) for r in page["rows"]) == EXPECTED["filters"][combo]
    assert page["n_in_scope"] == len(EXPECTED["filters"][combo])
    assert page["facets"]["n_rows"] == len(EXPECTED["filters"][combo])


def test_the_filter_binds_the_cursor(cc: TestClient, case_id: str) -> None:
    page = _rows(cc, case_id, ["hide_known_good"], limit=1)
    assert page["next_cursor"]
    r = cc.get(
        f"/v1/cases/{case_id}/artifacts",
        params={"limit": 1, "cursor": page["next_cursor"]},
    )
    assert r.status_code == 400 and r.json()["code"] == "cursor_mismatch"
    r = cc.get(
        f"/v1/cases/{case_id}/artifacts",
        params={"file_check": ["hide_known_good"], "limit": 1, "cursor": page["next_cursor"]},
    )
    assert r.status_code == 200


def test_a_review_range_resolves_inside_the_file_check_filter(cc: TestClient, case_id: str) -> None:
    page = _rows(cc, case_id, ["type_mismatch"])
    rows = page["rows"]
    body = {
        "action": "reviewed",
        "range": {
            "anchor_id": rows[0]["artifact_id"],
            "focus_id": rows[-1]["artifact_id"],
            "snapshot_id": page["snapshot"]["snapshot_id"],
            "scope": {"file_checks": ["type_mismatch"]},
        },
    }
    r = cc.post(f"/v1/cases/{case_id}/review/bulk", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["n_requested"] == len(EXPECTED["filters"]["type_mismatch"])
    reviewed = _rows(cc, case_id, [], review_state=["reviewed"])
    assert sorted(_row_key(x) for x in reviewed["rows"]) == EXPECTED["filters"]["type_mismatch"]
