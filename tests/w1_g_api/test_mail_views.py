"""FF08 mail and containers: MIME ancestry with byte spans, attachment bytes by pointer, repeated
content, bounded archive listings, PST detection and the safe HTML view. Synthetic fixture
tests/fixtures/synthetic_only/mail_containers, checked against its expected.json (stated from
how make_mail_fixture.py builds the files, not read back through the app)."""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.settings import Settings
from ryuzaki_core.ingest.archive_inspect import Budget, inspect_zip
from ryuzaki_core.ingest.importers import import_email_bytes, split_mbox
from ryuzaki_core.ingest.mail_containers import importer_rows, read_records, record_spans
from ryuzaki_core.ingest.mail_html import sanitize_html
from ryuzaki_core.schemas.mail import MailLimits

from .conftest import FakeClock

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "mail_containers"
EXP = json.loads((FIX / "expected.json").read_text())


@pytest.fixture
def audit_path(tmp_path: Path) -> Path:
    return tmp_path / "audit.jsonl"


@pytest.fixture
def cc(
    make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock, audit_path: Path
) -> TestClient:
    return make_client(
        settings=Settings(cases_dir=tmp_path / "store"), audit=AuditLog(clock, audit_path)
    )


def _case(cc: TestClient) -> str:
    case_id: str = cc.post("/v1/cases", json={"name": "Mail synthetic"}).json()["case_id"]
    for fid, ex in EXP["exhibits"].items():
        data = (FIX / ex["filename"]).read_bytes()
        route = "files" if ex["kind"] == "message" else "exhibits"
        r = cc.post(
            f"/v1/cases/{case_id}/{route}",
            files={"file": (ex["filename"], data, "application/octet-stream")},
            data={"file_id": fid},
        )
        assert r.status_code == 201, r.text
    return case_id


def _exhibit(cc: TestClient, case_id: str, fid: str) -> dict[str, Any]:
    r = cc.get(f"/v1/cases/{case_id}/mail/exhibits/{fid}")
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    out: dict[str, Any] = r.json()
    return out


def _read(cc: TestClient, case_id: str, route: str, ptr: dict[str, Any], sha: str | None = None):  # type: ignore[no-untyped-def]
    fid = ptr["file_id"]
    sha = sha or EXP["sha256"][EXP["exhibits"][fid]["filename"]]
    return cc.post(f"/v1/cases/{case_id}/mail/{route}", json={"pointer": ptr, "file_sha256": sha})


# -- core -------------------------------------------------------------------------------------


def test_records_split_like_the_importer() -> None:
    data = (FIX / "E1-inbox.mbox").read_bytes()
    spans = record_spans(data)
    assert [data[s:e] for s, e in spans] == split_mbox(data)
    parsed = import_email_bytes(data, is_mbox=True, source_id="E1")
    rows = importer_rows([data[s:e] for s, e in spans])
    kept = [i for i, r in enumerate(rows) if isinstance(r, int)]
    assert [rows[i] for i in kept] == list(range(len(parsed.messages)))
    want = [r["row"] for r in EXP["records"]]
    assert [r if isinstance(r, int) else None for r in rows] == want


def test_part_spans_hold_the_encoded_bytes() -> None:
    data = (FIX / "E1-inbox.mbox").read_bytes()
    limits = MailLimits()
    reads, _ = read_records(data, "E1", limits, Budget(limits), imported=True)
    for r in reads:
        assert r.record.spans_resolved
        assert data[r.record.span.start : r.record.span.end].lstrip().startswith(b"From:")
        for p in r.record.parts:
            assert p.entity_span and p.body_span
            entity = data[p.entity_span.start : p.entity_span.end]
            assert entity.lower().startswith(b"content-type:")
            assert p.entity_span.start <= p.body_span.start <= p.body_span.end
    zip_part = next(p for p in reads[0].record.parts if p.filename == "report.zip")
    assert zip_part.body_span is not None
    import base64

    encoded = data[zip_part.body_span.start : zip_part.body_span.end]
    decoded = base64.b64decode(b"".join(encoded.split()))
    assert hashlib.sha256(decoded).hexdigest() == EXP["attachments"]["report.zip"]["sha256"]


def test_archive_limits_are_explicit() -> None:
    tiny = MailLimits(max_members_per_archive=2, max_member_bytes=10)
    data = (FIX / "E2-bundle.zip").read_bytes()
    listing = inspect_zip(data, Budget(tiny))
    assert listing.n_members_declared == 4 and len(listing.members) == 2
    assert listing.n_not_listed == 2
    assert "member_count_limit" in listing.limits_hit
    assert {m.read_state for m in listing.members} == {"over_member_limit"}
    budget = MailLimits(max_read_bytes_total=100)
    listing = inspect_zip(data, Budget(budget))
    assert "over_total_limit" in listing.limits_hit


class _Tags(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: list[str] = []
        self.attrs: list[tuple[str, str | None]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append(tag)
        self.attrs += attrs


@pytest.mark.parametrize(
    "source",
    [
        '<img src="https://x.invalid/a.png">',
        "<scr<script>ipt>alert(1)</script>",
        '<a href="javascript:alert(1)" onclick="x()">t</a>',
        "<svg><script>alert(1)</script></svg><math><mi>x</mi></math>",
        '<div style="background:url(http://x.invalid)">t</div>',
        "<iframe src=//x.invalid></iframe><object data=x></object><embed src=x>",
        '<base href="http://x.invalid/"><link rel=stylesheet href=x><meta http-equiv=refresh>',
        '<img src="data:image/svg+xml;base64,PHN2Zz48L3N2Zz4=">',
        '<p title="a&quot; onmouseover=&quot;x()">t</p>',
        "<!--<script>x</script>--><![CDATA[<script>]]>",
        '<table background="http://x.invalid/t.png"><tr><td>t</td></tr></table>',
    ],
)
def test_sanitizer_never_emits_active_or_remote_content(source: str) -> None:
    doc, _ = sanitize_html(
        source, resolve_cid=lambda _: None, charset=None, max_chars=10_000, max_image=100
    )
    p = _Tags()
    p.feed(doc)
    assert not set(p.tags) & {"script", "iframe", "object", "embed", "svg", "link", "base"}
    assert [t for t in p.tags if t == "meta"] == ["meta", "meta", "meta"]  # our own three
    for k, v in p.attrs:
        assert not k.startswith("on"), (k, v)
        assert k not in ("href", "background", "srcset", "action")
        if k == "src":
            assert (v or "").startswith("data:image/png"), v
    assert "x.invalid" not in doc.split("</style>", 1)[1]


# -- API --------------------------------------------------------------------------------------


def test_containers_by_content_with_support_and_reasons(cc: TestClient) -> None:
    case_id = _case(cc)
    r = cc.get(f"/v1/cases/{case_id}/mail/containers")
    assert r.status_code == 200
    got = {c["file_id"]: c for c in r.json()["containers"]}
    assert {k: v["profile"] for k, v in got.items()} == {
        k: v["profile"] for k, v in EXP["exhibits"].items()
    }
    assert got["E4"]["support"] == "unsupported" and "no PST reader" in got["E4"]["reason"]
    assert got["E4"]["variant"] == EXP["pst"]["variant"]
    assert all(got[k]["support"] == "read" for k in ("E1", "E2", "E3"))
    assert all(got[k]["sha256"] == EXP["sha256"][v["filename"]] for k, v in EXP["exhibits"].items())
    scoped = cc.get(f"/v1/cases/{case_id}/mail/containers?file_id=E2").json()["containers"]
    assert [c["file_id"] for c in scoped] == ["E2"]


def test_parts_ancestry_rows_and_repeats(cc: TestClient) -> None:
    case_id = _case(cc)
    ex = _exhibit(cc, case_id, "E1")
    recs = ex["records"]
    assert len(recs) == len(EXP["records"])
    for got, want in zip(recs, EXP["records"], strict=True):
        assert (got["row"] or {}).get("row_index") == want["row"]
        assert got["not_imported"] == want.get("not_imported")
        if "parts" in want:
            assert [
                [p["path"], p["parent"], p["content_type"], p["role"]] for p in got["parts"]
            ] == want["parts"]
        if want.get("encrypted_body"):
            assert got["encrypted_body"] is True
    notes = EXP["attachments"]["notes.txt"]
    group = next(g for g in ex["repeats"] if g["sha256"] == notes["sha256"])
    assert [
        {"item": o["item"], "part": o["part"], "members": o["members"]}
        for o in group["occurrences"]
    ] == EXP["notes_occurrences_in_E1"]
    # The repeated row resolves to an evidence message in the same exhibit revision.
    ref = recs[0]["row"]
    assert ref["file_id"] == "E1" and ref["file_sha256"] == EXP["sha256"]["E1-inbox.mbox"]


def _members(listing: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {f"{m['name']}#{m['index']}": m for m in listing["members"]} | {
        m["name"]: m for m in listing["members"]
    }


def test_archive_listing_paths_states_and_nesting(cc: TestClient) -> None:
    case_id = _case(cc)
    ex = _exhibit(cc, case_id, "E1")
    report = next(p for p in ex["records"][0]["parts"] if p["filename"] == "report.zip")
    listing = report["archive"]
    by = _members(listing)
    for name, issues in EXP["report_zip"]["issues"].items():
        assert by[name]["issues"] == issues, name
    for name, state in EXP["report_zip"]["read_state"].items():
        assert by[name]["read_state"] == state, name
    assert by["locked.txt"]["encrypted"] is True and by["locked.txt"]["sha256"] is None
    nest = EXP["report_zip"]["nesting"]
    inner = by[nest["opened"]]["archive"]
    assert inner["status"] == "read"
    deep = _members(inner)[nest["depth_limited"]]["archive"]
    assert deep["members"] == [] and "depth" in deep["reason"]
    assert "depth_limit" in inner["limits_hit"]
    assert "over_ratio_limit" in listing["limits_hit"]
    trunc = _exhibit(cc, case_id, "E3")["archive"]
    assert trunc["status"] == "truncated" and trunc["n_members_declared"] is None
    assert [m["name"] for m in trunc["members"]] == EXP["truncated_zip"]["listed"]
    assert _members(trunc)["c.bin"]["read_state"] == EXP["truncated_zip"]["c.bin"]
    pst = _exhibit(cc, case_id, "E4")
    assert pst["records"] == [] and pst["archive"] is None


def test_bytes_by_pointer_are_exact_audited_and_store_nothing(
    cc: TestClient, tmp_path: Path, audit_path: Path
) -> None:
    case_id = _case(cc)
    store = tmp_path / "store"
    before = sorted(p.name for p in store.rglob("*") if p.is_file())
    notes = EXP["attachments"]["notes.txt"]
    for occ in EXP["notes_occurrences_in_E1"]:
        r = _read(cc, case_id, "bytes", {"file_id": "E1", **occ})
        assert r.status_code == 200, r.text
        assert hashlib.sha256(r.content).hexdigest() == notes["sha256"]
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["content-type"] == "application/octet-stream"
    png = _read(cc, case_id, "bytes", {"file_id": "E1", "item": 0, "part": "1.2"})
    assert hashlib.sha256(png.content).hexdigest() == EXP["attachments"]["logo.png"]["sha256"]
    member = _read(cc, case_id, "bytes", {"file_id": "E2", "members": [2]})
    assert hashlib.sha256(member.content).hexdigest() == notes["sha256"]
    after = sorted(p.name for p in store.rglob("*") if p.is_file())
    assert [p for p in after if not p.endswith(".json")] == [
        p for p in before if not p.endswith(".json")
    ]
    events = [json.loads(x) for x in audit_path.read_text().splitlines()]
    viewed = [e for e in events if e["event"] == "content_viewed" and e["kind"] == "mail_bytes"]
    assert len(viewed) == 6
    assert viewed[-1]["pointer"] == {"file_id": "E2", "item": None, "part": None, "members": [2]}
    history = cc.get(f"/v1/cases/{case_id}/history")
    assert history.status_code == 200, history.text
    shown = [e for e in history.json()["events"] if e.get("kind") == "mail_bytes"]
    assert len(shown) == 6 and shown[-1]["file_id"] == "E2"


@pytest.mark.parametrize(
    ("ptr", "status", "code"),
    [
        ({"file_id": "E1", "item": 0, "part": "2", "members": [6]}, 422, "member_encrypted"),
        ({"file_id": "E1", "item": 0, "part": "2", "members": [8]}, 422, "member_over_ratio_limit"),
        ({"file_id": "E1", "item": 1, "part": "3", "members": [2]}, 422, "member_truncated"),
        ({"file_id": "E1", "item": 9, "part": "1"}, 404, "ref_not_found"),
        ({"file_id": "E1", "item": 0, "part": "7"}, 404, "ref_not_found"),
        ({"file_id": "E1", "item": 0}, 422, "pointer_invalid"),
        ({"file_id": "E2"}, 422, "pointer_invalid"),
        ({"file_id": "E4", "members": [0]}, 422, "container_unsupported"),
    ],
)
def test_pointer_refusals(cc: TestClient, ptr: dict[str, Any], status: int, code: str) -> None:
    case_id = _case(cc)
    r = _read(cc, case_id, "bytes", ptr)
    assert (r.status_code, r.json()["code"]) == (status, code), r.text


def test_other_bytes_refused(cc: TestClient) -> None:
    case_id = _case(cc)
    r = _read(cc, case_id, "bytes", {"file_id": "E1", "item": 0, "part": "3"}, sha="0" * 64)
    assert (r.status_code, r.json()["code"]) == (409, "revision_incompatible")


def test_html_view_is_safe_and_audited(
    cc: TestClient, audit_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    case_id = _case(cc)
    r = _read(cc, case_id, "html", {"file_id": "E1", "item": 0})
    assert r.status_code == 200, r.text
    body = r.json()
    want = EXP["records"][0]["html"]
    rep = body["report"]
    assert rep["n_inline_resolved"] == want["inline_resolved"]
    assert rep["n_inline_unresolved"] == want["inline_unresolved"]
    assert rep["n_scripts_removed"] == want["scripts_removed"]
    assert rep["n_links_disabled"] == want["links_disabled"]
    assert rep["n_remote_blocked"] >= 2 and rep["n_event_handlers_removed"] >= 1
    doc = body["html"]
    assert want["remote_host"] not in doc
    assert "<script" not in doc.lower() and "onerror" not in doc and "onload" not in doc
    assert "default-src 'none'" in doc and 'src="data:image/png;base64,' in doc
    events = [json.loads(x) for x in audit_path.read_text().splitlines()]
    assert any(e["event"] == "content_viewed" and e["kind"] == "mail_html" for e in events)
    assert "Crew update" not in audit_path.read_text() and "Crew update" not in caplog.text
    r = _read(cc, case_id, "html", {"file_id": "E1", "item": 1})
    assert (r.status_code, r.json()["code"]) == (422, "no_html_body")
    r = _read(cc, case_id, "html", {"file_id": "E1", "item": 2})
    assert r.status_code == 200  # the HTML-only record the importer skips is still readable


def test_listing_holds_no_body_text_or_subject(cc: TestClient) -> None:
    case_id = _case(cc)
    text = json.dumps(_exhibit(cc, case_id, "E1"))
    for s in ("Crew update", "Follow-up", "Roster again", "HTML only", "Synthetic crew roster"):
        assert s not in text
