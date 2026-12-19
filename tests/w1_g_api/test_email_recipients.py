"""Explicit email recipients (Phase 05): the importer records To, Cc and Bcc as parse metadata,
the recipient edge type reads them, and nothing else changes. Synthetic fixtures only
(tests/fixtures/synthetic_only/email_recipients and harbour_demo)."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.evidence_events import conversation_kinds, message_recipients
from textstyle_api.settings import Settings
from textstyle_core.ingest import PARSER_VERSION, ParseResult
from textstyle_core.ingest.importers import import_email_bytes
from textstyle_core.ingest.projection import PROJECTION_REVISION, parse_revision, project_events
from textstyle_core.relationships import EgoView, SourceEvents, ego_view, source_capability
from textstyle_core.schemas import EvidenceEvent, EvidenceScope
from textstyle_core.schemas.relationships import EDGE_TYPES, CommunicationsResult, EdgeType

from .conftest import FakeClock

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only"
RECIPIENTS = FIX / "email_recipients" / "E1-recipients.mbox"
DEMO_MAIL = FIX / "harbour_demo" / "E3-ops-mail.mbox"
CASE = "c" * 32
SHA = "a" * 64
HEADER = re.compile(rb"^(To|Cc|Bcc):.*\n(?:[ \t].*\n)*", re.MULTILINE)
SCOPE = EvidenceScope(case_id=CASE, snapshot_id="d" * 32, undated="include")


def _parse(data: bytes) -> ParseResult:
    return import_email_bytes(data, is_mbox=True, source_id="s")


def _events(parsed: ParseResult, file_id: str = "E1") -> tuple[EvidenceEvent, ...]:
    return project_events(
        parsed,
        case_id=CASE,
        file_id=file_id,
        file_sha256=SHA,
        importer="email",
        revision=parse_revision("email", None),
    )


def _source(parsed: ParseResult, file_id: str = "E1") -> SourceEvents:
    return SourceEvents(
        file_id,
        "email",
        _events(parsed, file_id),
        dict(conversation_kinds(parsed)),
        dict(message_recipients(parsed)),
    )


def _focus(src: SourceEvents, label: str) -> str:
    return next(e.account.account_ref for e in src.events if e.account_label == label)


def _view(
    parsed: ParseResult, label: str, types: Sequence[EdgeType] = EDGE_TYPES
) -> tuple[EgoView, SourceEvents]:
    src = _source(parsed)
    view = ego_view([src], [], _focus(src, label), SCOPE, types)
    assert view is not None
    return view, src


def test_recipients_are_recorded_normalised_and_unreadable_ones_counted() -> None:
    got = [m.recipients for m in _parse(RECIPIENTS.read_bytes()).messages]
    assert got[5] is None  # no recipient header at all
    r0, r1, r2, r3, r4, _, r6 = got
    assert r0 is not None
    # Local part as written, domain case-folded, display name kept apart.
    assert [x.address for x in r0.recipients] == [
        "Ops@harbour-demo.example",
        "pilots@harbour-demo.example",
        "tides@harbour-demo.example",
    ]
    assert [x.display_name for x in r0.recipients] == ["Ops Room", "Pilot Line", None]
    assert [x.fields for x in r0.recipients] == [("To",), ("To",), ("Cc",)]
    assert r1 is not None and r1.recipients[0].fields == ("To", "Cc") and r1.n_duplicates == 1
    assert r2 is not None and r2.n_unreadable == 1  # the named group is never expanded
    assert [x.address for x in r2.recipients] == ["ops@harbour-demo.example"]
    assert r3 is not None and r3.n_unreadable == 1  # the malformed To header
    assert [x.address for x in r3.recipients] == ["pilots@harbour-demo.example"]
    assert r4 is not None and len(r4.recipients) == 2 and r4.n_duplicates == 1
    assert r6 is not None and r6.n_unreadable == 1  # undisclosed-recipients group
    assert [(x.address, x.fields) for x in r6.recipients] == [
        ("audit@harbour-demo.example", ("Bcc",))
    ]


@pytest.mark.parametrize("path", [RECIPIENTS, DEMO_MAIL])
def test_recipients_change_no_parsed_value_ref_or_text(path: Path) -> None:
    """Recipients are metadata outside equality: the same mail with every To/Cc/Bcc header
    removed parses to identical messages (text, speaker, time, ids) and identical events and
    refs, so no PARSER_VERSION, parse revision or scoring-corpus change is needed."""
    raw = path.read_bytes()
    with_headers = _parse(raw)
    stripped = _parse(HEADER.sub(b"", raw))
    assert any(m.recipients for m in with_headers.messages)
    assert not any(m.recipients for m in stripped.messages)
    assert with_headers.messages == stripped.messages  # recipients are compare=False
    assert [(m.speaker, m.text, m.timestamp_utc) for m in with_headers.messages] == [
        (m.speaker, m.text, m.timestamp_utc) for m in stripped.messages
    ]
    assert _events(with_headers) == _events(stripped)
    assert (with_headers.n_unparsed_lines, with_headers.n_bad_timestamps) == (
        stripped.n_unparsed_lines,
        stripped.n_bad_timestamps,
    )


def test_versions_are_unchanged() -> None:
    # Bumped once, deliberately, by native-account-keys (docs/notes/native-account-keys.md).
    assert PARSER_VERSION.startswith("textstyle-core-ingest-2+")
    assert PROJECTION_REVISION == "2"


def test_recipient_edges_provenance_and_counts() -> None:
    parsed = _parse(RECIPIENTS.read_bytes())
    view, src = _view(parsed, "desk@harbour-demo.example")
    edges = {(e.neighbor.label, e.direction): e for e in view.edges if e.edge_type == "recipient"}
    assert {k: (e.count, e.header_fields) for k, e in edges.items()} == {
        ("ops@harbour-demo.example", "outgoing"): (1, ("To",)),
        ("pilots@harbour-demo.example", "outgoing"): (2, ("To", "Cc")),
        ("tides@harbour-demo.example", "outgoing"): (1, ("Cc",)),
        ("audit@harbour-demo.example", "outgoing"): (1, ("Bcc",)),
        # A named group is not expanded, so the group message gives desk no incoming edge.
        ("pilots@harbour-demo.example", "incoming"): (2, ("To", "Cc")),
    }
    # A recipient who also writes here is that sender's account; one who never writes still
    # gets an exhibit-scoped account of its own.
    out = edges[("pilots@harbour-demo.example", "outgoing")]
    assert out.neighbor.account.account_ref == _focus(src, "pilots@harbour-demo.example")
    audit = edges[("audit@harbour-demo.example", "outgoing")]
    assert audit.neighbor.account.namespace == "exhibit:E1"
    rec = view.recipients
    assert rec is not None
    assert (rec.n_focus_messages, rec.n_with_recipients) == (3, 3)
    assert (rec.n_unreadable_entries, rec.n_duplicate_entries, rec.n_self_addressed) == (2, 0, 0)
    records = view.records(out.edge_id)
    assert len(records) == out.n_records == 2
    assert [(r.role, r.header_fields) for r in records] == [("sent", ("To",)), ("sent", ("Cc",))]
    inc = view.records(edges[("pilots@harbour-demo.example", "incoming")].edge_id)
    assert [r.role for r in inc] == ["received", "received"]
    # Not requested: no recipient edges, but the counts and availability remain.
    off, _ = _view(parsed, "desk@harbour-demo.example", ("reply",))
    assert not [e for e in off.edges if e.edge_type == "recipient"]
    assert off.recipients is not None


def test_capability_per_importer_and_unavailable_reasons() -> None:
    src = _source(_parse(RECIPIENTS.read_bytes()))
    cap = source_capability(src)
    assert cap.capability is not None and cap.capability.explicit_recipient
    assert {s.edge_type: s.status for s in cap.support}["recipient"] == "available"
    bare = _parse(HEADER.sub(b"", RECIPIENTS.read_bytes()))
    reasons = {s.edge_type: s.reason for s in source_capability(_source(bare)).support}
    assert reasons["recipient"] == "recipients_not_stated"
    other = SourceEvents("E2", "telegram", src.events)
    reasons = {s.edge_type: s.reason for s in source_capability(other).support}
    assert reasons["recipient"] == "importer_has_no_recipient_field"
    # Another importer keeps reporting it unavailable and gives no counts (null, not zero).
    view = ego_view([other], [], src.events[0].account.account_ref, SCOPE, EDGE_TYPES)
    assert view is not None and view.recipients is None


def test_recipient_identity_is_exhibit_scoped() -> None:
    parsed = _parse(RECIPIENTS.read_bytes())
    e1, e2 = _source(parsed, "E1"), _source(parsed, "E2")
    view = ego_view([e1, e2], [], _focus(e2, "desk@harbour-demo.example"), SCOPE, EDGE_TYPES)
    assert view is not None and view.edges
    refs_e1 = {e.account.account_ref for e in e1.events}
    for e in view.edges:
        assert e.neighbor.file_id == "E2" and e.neighbor.account.account_ref not in refs_e1


# -- API -----------------------------------------------------------------------------------


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=AuditLog(clock))


def test_api_recipient_edges_and_drilldown(cc: TestClient) -> None:
    case_id = cc.post("/v1/cases", json={"name": "Recipients synthetic"}).json()["case_id"]
    r = cc.post(
        f"/v1/cases/{case_id}/files",
        files={"file": ("E1.mbox", RECIPIENTS.read_bytes(), "application/mbox")},
        data={"file_id": "E1"},
    )
    assert r.status_code == 201, r.text
    snap = cc.get(f"/v1/cases/{case_id}/evidence/events", params={"limit": 1}).json()["snapshot"][
        "snapshot_id"
    ]
    accounts = cc.get(
        f"/v1/cases/{case_id}/communications/accounts", params={"snapshot_id": snap}
    ).json()["accounts"]
    focus = next(
        a["account"]["account"]["account_ref"]
        for a in accounts
        if a["account"]["label"] == "desk@harbour-demo.example"
    )
    body = cc.get(
        f"/v1/cases/{case_id}/communications", params={"focus": focus, "edge_type": ["recipient"]}
    ).json()
    CommunicationsResult.model_validate(body["result"])
    p = body["result"]["payload"]
    assert body["result"]["status"] == "ready"
    assert p["sources"][0]["capability"]["recipient_field"] == "To, Cc, Bcc"
    assert p["recipients"]["n_unreadable_entries"] == 2
    assert {s["edge_type"]: s["status"] for s in p["edge_types"]}["recipient"] == "available"
    assert p["n_edges"] == 5
    for g in p["graph"]:
        for e in g["edges"]:
            rp = cc.get(
                f"/v1/cases/{case_id}/communications/edges/{e['edge_id']}/records",
                params={"focus": focus, "snapshot_id": snap},
            ).json()
            assert len(rp["records"]) == e["n_records"] == e["count"]
            assert e["header_fields"]
            for rec in rp["records"]:
                assert rec["header_fields"] and set(rec["header_fields"]) <= {"To", "Cc", "Bcc"}
    # The default request is unchanged: no recipient edges unless asked for.
    default = cc.get(f"/v1/cases/{case_id}/communications", params={"focus": focus}).json()
    assert default["result"]["payload"]["edge_types_requested"] == ["direct", "reply"]
