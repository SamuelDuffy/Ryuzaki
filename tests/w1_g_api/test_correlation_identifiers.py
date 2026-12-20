"""XCASE-PHONE: phone numbers and device ids as cross-case identifiers. The pool is still the
boundary, every query is audited in both cases, results hold identifiers and refs only, and the
same number under another normalization context is a collision, never a match. Synthetic only
(fictional number ranges, the published example IMEI)."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.settings import Settings

from .conftest import FakeClock

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "xcase_phone"
DEVICE_DECL = {
    "device_kind": "other_device_log",
    "time_column": "time",
    "record_id_column": "id",
    "label_column": "label",
    "time_format": "iso_local",
    "resolution_s": 1,
    "rounding": "floor",
}
COLUMNS = {
    "columns": [
        {"column": "msisdn", "kind": "phone_number"},
        {"column": "imei", "kind": "imei"},
        {"column": "serial", "kind": "serial"},
        {"column": "adid", "kind": "advertising_id"},
    ]
}


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=AuditLog(clock))


def _case(c: TestClient, pool: str | None, sms: str, devices: str | None) -> str:
    r = c.post("/v1/cases", json={"name": "xcase-phone"})
    assert r.status_code == 201, r.text
    cid: str = r.json()["case_id"]
    files = {"file": (sms, (FIX / sms).read_bytes(), "application/xml")}
    r = c.post(f"/v1/cases/{cid}/exhibits", files=files, data={"file_id": "E1"})
    assert r.status_code == 201, r.text
    if devices is not None:
        files = {"file": (devices, (FIX / devices).read_bytes(), "text/csv")}
        data = {"file_id": "E2", "reader": "device_log_csv", "declaration": json.dumps(DEVICE_DECL)}
        r = c.post(f"/v1/cases/{cid}/exhibits", files=files, data=data)
        assert r.status_code == 201, r.text
    if pool is not None:
        assert c.put(f"/v1/cases/{cid}/correlation-pool", json={"pool": pool}).status_code == 200
    return cid


def _ref(c: TestClient, cid: str, fid: str, record: int | None = None) -> dict[str, Any]:
    m = c.get(f"/v1/cases/{cid}/manifest").json()
    src = next(e["source"] for e in m["exhibits"] if e["source"]["file_id"] == fid)
    loc = {"kind": "whole"} if record is None else {"kind": "record", "record_index": record}
    return {
        "case_id": cid,
        "file_id": fid,
        "file_sha256": src["file_sha256"],
        "parse_revision": src["parse_revision"],
        "locator": loc,
    }


def _declare(c: TestClient, cid: str) -> None:
    r = c.put(f"/v1/cases/{cid}/exhibits/E2/identifier-columns", json=COLUMNS)
    assert r.status_code == 200, r.text


def _query(c: TestClient, cid: str, ref: dict[str, Any]) -> dict[str, Any]:
    r = c.post(f"/v1/cases/{cid}/correlations", json={"ref": ref})
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


def _hits(res: dict[str, Any], kind: str) -> dict[tuple[str, str], list[dict[str, Any]]]:
    return {
        (i["identifier"]["namespace"], i["identifier"]["value"]): i["hits"]
        for i in res["identifiers"]
        if i["identifier"]["kind"] == kind
    }


def test_sms_numbers_match_as_e164_and_collide_across_contexts(cc: TestClient) -> None:
    a = _case(cc, "harbour", "sms-a.xml", None)
    b = _case(cc, "harbour", "sms-b.xml", None)
    c = _case(cc, "elsewhere", "sms-b.xml", None)
    res = _query(cc, a, _ref(cc, a, "E1"))
    assert res["schema_version"] == "xcase-v2" and res["identifier_parser"] == "ident-v1"
    phones = _hits(res, "phone_number")
    # Short codes and alphanumeric senders are not identifiers.
    assert set(phones) == {
        ("e164", "+447700900123"),
        ("no_country", "07700900456"),
        ("e164", "+12025550100"),
        ("e164", "+447700900789"),
    }
    (m,) = phones[("e164", "+447700900123")]
    assert (m["case_id"], m["relation"], m["field"], m["n_refs"]) == (b, "match", "sms_address", 1)
    # A number written without a country is never matched: B's E.164 form is a collision.
    (x,) = phones[("no_country", "07700900456")]
    assert x["relation"] == "collision"
    assert x["reason"] == "same_digits_different_normalization"
    assert (x["other_namespace"], x["other_value"]) == ("e164", "+447700900456")
    (y,) = phones[("e164", "+447700900789")]
    assert (y["relation"], y["other_namespace"]) == ("collision", "no_country")
    assert phones[("e164", "+12025550100")] == []
    assert all(h["case_id"] != c for hs in phones.values() for h in hs)
    kinds = {k["kind"]: k["status"] for k in res["kinds"]}
    assert kinds == kinds | {"phone_number": "extracted", "device_id": "not_parsed"}
    # Identifiers and refs only: no message text, no file names.
    blob = json.dumps(res)
    assert "Synthetic row" not in blob and "sms-a.xml" not in blob


def test_record_ids_need_a_declaration_and_then_match_by_type(cc: TestClient) -> None:
    a = _case(cc, "harbour", "sms-a.xml", "devices-a.csv")
    b = _case(cc, "harbour", "sms-b.xml", "devices-b.csv")
    res = _query(cc, a, _ref(cc, a, "E2", 0))
    kinds = {k["kind"]: k["status"] for k in res["kinds"]}
    assert kinds["phone_number"] == kinds["device_id"] == "not_declared"
    _declare(cc, a)
    # B has not declared its columns yet: nothing of B's records is compared.
    res = _query(cc, a, _ref(cc, a, "E2", 0))
    assert all(h["case_id"] != b or h["field"] == "sms_address" for i in res["identifiers"]
               for h in i["hits"])  # fmt: skip
    _declare(cc, b)
    res = _query(cc, a, _ref(cc, a, "E2", 0))
    dev = _hits(res, "device_id")
    (imei,) = dev[("imei", "490154203237518")]
    assert (imei["relation"], imei["field"]) == ("match", "record_column")
    assert imei["refs"][0]["locator"] == {
        "kind": "record",
        "record_index": 0,
        "source_line": None,
        "native_record_id": None,
        "native_time": None,
    }
    (ser,) = dev[("serial", "SN-ab12CD34")]
    assert (ser["relation"], ser["reason"]) == ("collision", "same_serial_different_case")
    (ad,) = dev[("advertising_id", "6f9619ff-8b86-d011-b42d-00cf4fc964ff")]
    assert ad["relation"] == "match"
    phones = _hits(res, "phone_number")
    got = {(h["field"], h["relation"]) for h in phones[("e164", "+447700900123")]}
    assert got == {("sms_address", "match")}
    # Record 1: an IMEI without its check digit; B holds the IMEISV of the same body.
    res1 = _query(cc, a, _ref(cc, a, "E2", 1))
    dev1 = _hits(res1, "device_id")
    (sv,) = dev1[("imei", "35209900176148")]
    assert (sv["relation"], sv["reason"], sv["other_namespace"]) == (
        "collision",
        "same_imei_body_different_form",
        "imeisv",
    )
    # The zeroed advertising id is not an identifier; a 00-prefixed number has no country.
    assert ("advertising_id", "00000000-0000-0000-0000-000000000000") not in dev1
    (amb,) = _hits(res1, "phone_number")[("no_country", "07700900999")]
    assert (amb["relation"], amb["reason"]) == ("collision", "same_digits_no_country")
    # The IMEI that fails its check digit (B record 2) never matches anything.
    assert all(h["refs"][0]["locator"]["record_index"] != 2 for hs in dev.values() for h in hs)


def test_audit_in_both_cases_and_the_pool_boundary(cc: TestClient) -> None:
    a = _case(cc, "harbour", "sms-a.xml", None)
    b = _case(cc, "harbour", "sms-b.xml", None)
    none = _case(cc, None, "sms-b.xml", None)
    r = cc.post(f"/v1/cases/{none}/correlations", json={"ref": _ref(cc, none, "E1")})
    assert r.status_code == 409
    res = _query(cc, a, _ref(cc, a, "E1"))
    ha = [e for e in cc.get(f"/v1/cases/{a}/history").json()["events"]
          if e["event"] == "correlation_queried"]  # fmt: skip
    hb = [e for e in cc.get(f"/v1/cases/{b}/history").json()["events"]
          if e["event"] == "correlation_searched"]  # fmt: skip
    assert len(ha) == len(hb) == 1 and ha[0]["query_id"] == hb[0]["query_id"] == res["query_id"]
    assert (hb[0]["n_matches"], hb[0]["n_collisions"]) == (1, 2)
    assert "7700" not in json.dumps(ha + hb)


def test_parsed_identifiers_of_one_artifact_are_audited(cc: TestClient) -> None:
    a = _case(cc, None, "sms-a.xml", "devices-a.csv")
    r = cc.post(f"/v1/cases/{a}/identifiers", json={"ref": _ref(cc, a, "E2", 0)})
    assert r.status_code == 200 and r.json()["status"] == "not_declared"
    bad = cc.put(
        f"/v1/cases/{a}/exhibits/E2/identifier-columns",
        json={"columns": [{"column": "nope", "kind": "imei"}]},
    )
    assert bad.status_code == 422 and "nope" not in bad.text
    assert cc.put(f"/v1/cases/{a}/exhibits/E1/identifier-columns", json=COLUMNS).status_code == 404
    _declare(cc, a)
    got = cc.get(f"/v1/cases/{a}/exhibits/E2/identifier-columns").json()
    assert got["declaration"] == COLUMNS and got["declaration_sha256"]
    r = cc.post(f"/v1/cases/{a}/identifiers", json={"ref": _ref(cc, a, "E2", 0)})
    body = r.json()
    assert body["status"] == "parsed" and body["n_identifiers"] == 4
    assert {i["column"] for i in body["identifiers"]} == {"msisdn", "imei", "serial", "adid"}
    whole = cc.post(f"/v1/cases/{a}/identifiers", json={"ref": _ref(cc, a, "E1")}).json()
    assert whole["n_identifiers"] == 6
    events = cc.get(f"/v1/cases/{a}/history").json()["events"]
    names = [e["event"] for e in events]
    assert "identifier_columns_declared" in names
    viewed = [e for e in events if e.get("kind") == "artifact_identifiers"]
    assert [v["n_shown"] for v in viewed] == [4, 6]
    assert "msisdn" not in json.dumps(events) and "7700" not in json.dumps(events)
    assert cc.delete(f"/v1/cases/{a}/exhibits/E2/identifier-columns").status_code == 204
    r = cc.post(f"/v1/cases/{a}/identifiers", json={"ref": _ref(cc, a, "E2", 0)})
    assert r.json()["status"] == "not_declared"


def test_telegram_shared_contacts_are_whole_exhibit_identifiers(cc: TestClient) -> None:
    r = cc.post("/v1/cases", json={"name": "tg"})
    a = r.json()["case_id"]
    data = (FIX / "telegram-contacts.json").read_bytes()
    files = {"file": ("chat.json", data, "application/json")}
    r = cc.post(f"/v1/cases/{a}/files", files=files, data={"file_id": "E1"})
    assert r.status_code == 201, r.text
    body = cc.post(f"/v1/cases/{a}/identifiers", json={"ref": _ref(cc, a, "E1")}).json()
    assert [(i["source"], i["phone"]["status"]) for i in body["identifiers"]] == [
        ("telegram_shared_contact", "e164"),
        ("telegram_shared_contact", "ambiguous"),
    ]
