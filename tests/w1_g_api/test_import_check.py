"""M1: representative export import check and the original source jump. Synthetic only.

The fixture is `whatsapp_import` (scripts/make_whatsapp_import.py): a six-week WhatsApp group
export, a voice note with no reader and a second export that is not UTF-8. Every expected count,
line, byte range and digest comes from its expected.json (written by the generator from what it
wrote, not by a parser).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.intake import IntakeRunner
from ryuzaki_api.settings import Settings
from ryuzaki_core.ingest.importers import import_whatsapp
from ryuzaki_core.ingest.parsers import ParseResult, decode_input
from ryuzaki_core.ingest.whatsapp_lines import agrees_with_importer, scan_whatsapp

from .conftest import FakeClock

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "synthetic_only" / "whatsapp_import"
EXP: dict[str, Any] = json.loads((FIX / "expected.json").read_text(encoding="utf-8"))
ORACLE: dict[str, Any] = EXP["chat"]
CHAT, VOICE, LATIN = (
    "WhatsApp Chat with Harbour Night Shift.txt",
    "PTT-20261121-WA0007.opus",
    "WhatsApp Chat with Dock Office.txt",
)
TARGET: dict[str, Any] = ORACLE["jump_target"]


def _bytes(name: str) -> bytes:
    return (FIX / name).read_bytes()


def _parse(data: bytes) -> ParseResult:
    return import_whatsapp(decode_input(data), source_id="E1")


# -- core: the line map -------------------------------------------------------------------------


def test_fixture_bytes_match_their_manifest() -> None:
    for name, f in EXP["files"].items():
        data = _bytes(name)
        assert (hashlib.sha256(data).hexdigest(), len(data)) == (f["sha256"], f["size"])


def test_every_line_is_classified_as_the_oracle_wrote_it() -> None:
    data = _bytes(CHAT)
    m = scan_whatsapp(data)
    kinds = [x.kind for x in m.lines]
    assert len(m.lines) == ORACLE["n_source_lines"]
    assert kinds.count("message_start") == ORACLE["n_message_lines"] == ORACLE["n_messages"]
    assert kinds.count("continuation") == ORACLE["n_continuation_lines"]
    assert kinds.count("blank") == ORACLE["n_blank_lines"]
    assert [x.number for x in m.lines if x.kind == "system_notice"] == ORACLE["system_notice_lines"]
    assert [x.number for x in m.lines if x.kind == "unrecognised"] == ORACLE["unrecognised_lines"]
    obs = {(o.kind, o.line, o.row_index) for o in m.observations}
    assert obs == {
        *(
            ("unreadable_timestamp", u["line"], u["row_index"])
            for u in ORACLE["unreadable_timestamp"]
        ),
        *(("damaged_header", n, m.lines[n - 1].row_index) for n in ORACLE["damaged_header_lines"]),
    }
    assert m.day_first and m.byte_offsets
    lines = m.message_lines(TARGET["row_index"])
    assert (lines[0].number, lines[-1].number) == (TARGET["line_start"], TARGET["line_end"])
    b0, b1 = lines[0].byte_start, lines[-1].byte_end
    assert (b0, b1) == (TARGET["byte_start"], TARGET["byte_end"])
    assert b0 is not None and b1 is not None
    assert hashlib.sha256(data[b0:b1]).hexdigest() == TARGET["sha256"]


def test_rebuilt_messages_equal_the_importer() -> None:
    data = _bytes(CHAT)
    m = scan_whatsapp(data)
    parsed = _parse(data)
    assert agrees_with_importer(data, m, parsed)
    # A dropped or changed message is a disagreement, never silently accepted.
    fewer = ParseResult(
        parsed.source_id, parsed.format, parsed.messages[:-1], parsed.n_unparsed_lines
    )
    assert not agrees_with_importer(data, m, fewer)
    msgs = list(parsed.messages)
    msgs[5] = type(msgs[5])(index=5, speaker="Someone Else", text=msgs[5].text)
    assert not agrees_with_importer(data, m, ParseResult("E1", "json_chat", tuple(msgs), 12))


@pytest.mark.parametrize("newline", [b"\r\n", b"\r"])
def test_other_line_breaks_keep_exact_byte_offsets(newline: bytes) -> None:
    data = _bytes(CHAT).replace(b"\n", newline)
    m = scan_whatsapp(data)
    assert agrees_with_importer(data, m, _parse(data))
    lines = m.message_lines(TARGET["row_index"])
    b0, b1 = lines[0].byte_start, lines[-1].byte_end
    assert b0 is not None and b1 is not None
    want = _bytes(CHAT)[TARGET["byte_start"] : TARGET["byte_end"]].replace(b"\n", newline)
    assert data[b0:b1] == want


def test_bom_and_utf16() -> None:
    bom = b"\xef\xbb\xbf" + _bytes(CHAT)
    m = scan_whatsapp(bom)
    assert m.lines[0].byte_start == 3 and agrees_with_importer(bom, m, _parse(bom))
    utf16 = _bytes(CHAT).decode("utf-8").encode("utf-16")
    m16 = scan_whatsapp(utf16)
    assert not m16.byte_offsets and all(x.byte_start is None for x in m16.lines)
    assert len(m16.lines) == ORACLE["n_source_lines"]
    assert agrees_with_importer(utf16, m16, _parse(utf16))


# -- API ------------------------------------------------------------------------------------


@pytest.fixture
def app(
    make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock
) -> Callable[[], TestClient]:
    def factory() -> TestClient:
        s = Settings(cases_dir=tmp_path / "store", intake_worker=False)
        return make_client(settings=s, audit=AuditLog(clock, tmp_path / "audit.jsonl"))

    return factory


def _import(c: TestClient) -> str:
    """A new case and one intake batch of the three files, run to the end."""
    case_id: str = c.post("/v1/cases", json={"name": "Night shift (synthetic)"}).json()["case_id"]
    names = [CHAT, VOICE, LATIN]
    items = [
        {"client_name": n, "size": len(_bytes(n)), "sha256": EXP["files"][n]["sha256"]}
        for n in names
    ]
    batch = c.post(f"/v1/cases/{case_id}/intake/batches", json={"items": items}).json()
    for it, n in zip(batch["items"], names, strict=True):
        url = (
            f"/v1/cases/{case_id}/intake/batches/{batch['batch_id']}/items/{it['item_id']}/content"
        )
        assert c.put(url, content=_bytes(n)).status_code == 200
    runner: IntakeRunner = c.app.state.intake  # type: ignore[attr-defined]
    runner.run_until_idle()
    return case_id


def _check(c: TestClient, case_id: str) -> dict[str, Any]:
    r = c.get(f"/v1/cases/{case_id}/import-check")
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body: dict[str, Any] = r.json()
    return body


def _ref(check: dict[str, Any], case_id: str, row: int) -> dict[str, Any]:
    x = check["exhibits"][0]
    return {
        "case_id": case_id,
        "file_id": x["file_id"],
        "file_sha256": x["file_sha256"],
        "parse_revision": x["parse_revision"],
        "locator": {"kind": "message", "row_index": row},
    }


def test_import_check_reconciles_and_keeps_what_was_not_read(
    app: Callable[[], TestClient], tmp_path: Path
) -> None:
    c = app()
    case_id = _import(c)
    body = _check(c, case_id)
    assert body["formats_covered"] == ["whatsapp_txt"]
    chat, voice = body["exhibits"]
    assert (chat["file_id"], chat["status"], chat["format"]) == ("E1", "reconciled", "whatsapp_txt")
    assert chat["file_sha256"] == EXP["files"][CHAT]["sha256"]
    assert chat["checks"] == {
        "units_balance": True,
        "importer_agrees": True,
        "manifest_agrees": True,
    }
    n = chat["counts"]
    assert n["unit"] == "line" and n["n_source_units"] == ORACLE["n_source_lines"]
    assert n["n_parsed"] == ORACLE["n_messages"] == chat["manifest_n_artifacts"]
    assert n["n_skipped"] == len(ORACLE["system_notice_lines"])
    assert n["unknown_reasons"] == {"before_first_header": len(ORACLE["unrecognised_lines"])}
    assert n["malformed_reasons"] == {"damaged_header": 1, "unreadable_timestamp": 1}
    assert n["excluded"] == ORACLE["excluded"]
    assert n["n_eligible"] == ORACLE["n_messages"] - sum(ORACLE["excluded"].values())
    assert chat["time_basis"] == "zoneless" and chat["notes"] == ["day_first"]
    listed = {(i["category"], i["reason"], i["span"]["start"]) for i in chat["issues"]}
    assert ("unknown", "before_first_header", 1) in listed
    assert (
        "malformed",
        "unreadable_timestamp",
        ORACLE["unreadable_timestamp"][0]["line"],
    ) in listed
    assert ("malformed", "damaged_header", ORACLE["damaged_header_lines"][0]) in listed
    assert chat["n_issues"] == len(chat["issues"]) == 14
    # The voice note stays an exhibit with its reason; the non-UTF-8 export stays in intake.
    assert (voice["file_id"], voice["status"], voice["reason"]) == (
        "E2",
        "unsupported",
        "no_reader_for_type",
    )
    assert voice["file_sha256"] == EXP["files"][VOICE]["sha256"]
    [bad] = body["intake"]
    assert (bad["state"], bad["failure_code"], bad["client_name"]) == ("failed", "not_utf8", LATIN)
    assert bad["sha256"] == EXP["files"][LATIN]["sha256"]
    # Metadata only: no name or text in the response, nothing recorded as viewed.
    text = json.dumps(body)
    assert "Harbour" not in text and "Mia" not in text and "café" not in text
    audit = (tmp_path / "audit.jsonl").read_text()
    assert "content_viewed" not in audit


def test_source_jump_is_exact_audited_and_stable_across_reopen(
    app: Callable[[], TestClient], tmp_path: Path
) -> None:
    c = app()
    case_id = _import(c)
    check = _check(c, case_id)
    url = f"/v1/cases/{case_id}/import-check/source"
    r = c.post(url, json={"ref": _ref(check, case_id, TARGET["row_index"])})
    assert r.status_code == 200, r.text
    first = r.json()
    span = first["span"]
    assert (span["start"], span["end"]) == (TARGET["line_start"], TARGET["line_end"])
    assert (span["byte_start"], span["byte_end"]) == (TARGET["byte_start"], TARGET["byte_end"])
    assert first["span_sha256"] == TARGET["sha256"] and first["row_index"] == TARGET["row_index"]
    cited = [u for u in first["units"] if u["in_span"]]
    stored = _bytes(CHAT)[TARGET["byte_start"] : TARGET["byte_end"]].decode("utf-8")
    assert "\n".join(u["text"] for u in cited) == stored
    assert len(first["units"]) == first["n_units_in_span"] + 4  # two context lines each side
    audit = [json.loads(x) for x in (tmp_path / "audit.jsonl").read_text().splitlines()]
    [viewed] = [e for e in audit if e["event"] == "content_viewed"]
    assert viewed["kind"] == "import_source" and viewed["row_index"] == TARGET["row_index"]
    assert (viewed["unit_start"], viewed["unit_end"]) == (span["start"], span["end"])
    assert "café" not in json.dumps(audit)
    history = c.get(f"/v1/cases/{case_id}/history")
    assert history.status_code == 200, history.text
    shown = [e for e in history.json()["events"] if e["event"] == "content_viewed"]
    assert [(e["kind"], e["row_index"]) for e in shown] == [("import_source", TARGET["row_index"])]

    # Reopen: a new app over the same cases and trail resolves the same reference identically.
    c2 = app()
    again = c2.post(url, json={"ref": _ref(_check(c2, case_id), case_id, TARGET["row_index"])})
    assert again.status_code == 200 and again.json() == first


def test_listed_unit_jump_and_refusals(app: Callable[[], TestClient]) -> None:
    c = app()
    case_id = _import(c)
    check = _check(c, case_id)
    x = check["exhibits"][0]
    url = f"/v1/cases/{case_id}/import-check/source"
    unit = {k: x[k] for k in ("file_id", "file_sha256", "parse_revision")}
    r = c.post(url, json={"unit": {**unit, "unit": ORACLE["unrecognised_lines"][0]}})
    assert r.status_code == 200, r.text
    v = r.json()
    assert v["row_index"] is None and [u["kind"] for u in v["units"] if u["in_span"]] == [
        "unrecognised"
    ]
    dmg = c.post(url, json={"unit": {**unit, "unit": ORACLE["damaged_header_lines"][0]}}).json()
    assert dmg["units"][2]["kind"] == "continuation" and dmg["row_index"] is not None
    nfd = ORACLE["nfd_rows"][0]
    shown = c.post(url, json={"ref": _ref(check, case_id, nfd)}).json()
    assert shown["view_differs"] is True
    assert "Zoë Hart" in next(u["text"] for u in shown["units"] if u["in_span"])
    # Wrong revision, unknown unit or row, the unsupported exhibit, both or neither given.
    stale = c.post(url, json={"unit": {**unit, "parse_revision": "0" * 32, "unit": 1}})
    assert (stale.status_code, stale.json()["code"]) == (409, "revision_incompatible")
    far = c.post(url, json={"unit": {**unit, "unit": ORACLE["n_source_lines"] + 1}})
    assert (far.status_code, far.json()["code"]) == (404, "ref_not_found")
    gone = c.post(url, json={"ref": _ref(check, case_id, ORACLE["n_messages"])})
    assert gone.status_code == 404
    voice = check["exhibits"][1]
    vref = {**_ref(check, case_id, 0), "file_id": "E2", "file_sha256": voice["file_sha256"]}
    vref["parse_revision"] = voice["parse_revision"]
    assert c.post(url, json={"ref": vref}).status_code == 422
    assert c.post(url, json={}).status_code in (400, 422)


def test_other_formats_are_listed_as_not_covered(app: Callable[[], TestClient]) -> None:
    c = app()
    case_id = _import(c)
    chat = b"[2026-01-01 10:00:00] a: hello there\n[2026-01-01 10:01:00] b: hi\n"
    r = c.post(f"/v1/cases/{case_id}/files", files={"file": ("plain.txt", chat)})
    assert r.status_code == 201, r.text
    rows = {x["file_id"]: x for x in _check(c, case_id)["exhibits"]}
    assert (rows["E3"]["status"], rows["E3"]["reason"]) == ("not_covered", "no_adapter_for_format")
    assert rows["E3"]["counts"] is None
