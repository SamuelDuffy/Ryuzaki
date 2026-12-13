"""F6b: pooling examiner-linked accounts into one side of a comparison. Opt-in, one side only,
gates on the pooled sample, recorded as hashes and basis codes. All text is synthetic."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog, sha256_hex
from textstyle_api.scoring import MockScorer, ModelProfile
from textstyle_api.scoring_wiring import LuarPipeline
from textstyle_api.settings import Settings
from textstyle_core.decision import DecisionPolicy

from .conftest import FakeClock, make_chat
from .test_scoring_wiring import _bundle, _Fitted, _forum, _StubScorer

MARKER = f"zqxpool{uuid.uuid4().hex}"
# Known account in file A, its linked alias in file C; questioned account in file B. File C also
# holds an unrelated speaker with the same name as the questioned account (never pooled).
FILE_A = make_chat({"Ana Synth": 30, "Bo Synth": 30}, words=f"known line {MARKER}")
FILE_B = make_chat({"Cy Synth": 30, "Di Synth": 30}, words=f"questioned line {MARKER}")
FILE_C = make_chat({"ana.synth": 20, "Cy Synth": 25}, words=f"alias line {MARKER}")


def _files(*pool: str) -> list[tuple[str, tuple[str, bytes, str]]]:
    out = [
        ("file_a", ("a.txt", FILE_A.encode(), "text/plain")),
        ("file_b", ("b.txt", FILE_B.encode(), "text/plain")),
    ]
    out += [("pool_files", (f"p{i}.txt", p.encode(), "text/plain")) for i, p in enumerate(pool)]
    return out


def _post(c: TestClient, pool: tuple[str, ...] = (), **data: Any) -> Any:
    form = {"speaker_a": "Ana Synth", "speaker_b": "Cy Synth"}
    form.update({k: v if isinstance(v, str) else json.dumps(v) for k, v in data.items()})
    return c.post("/v1/comparisons", files=_files(*pool), data=form)


ALIAS = {"file": 0, "speaker": "ana.synth", "file_id": "E3", "link_basis": "case_documents"}


@pytest.fixture
def audit(clock: FakeClock) -> AuditLog:
    return AuditLog(clock)


@pytest.fixture
def pc(make_client: Callable[..., TestClient], tmp_path: Path, audit: AuditLog) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=audit)


def _report(c: TestClient, r: Any) -> Any:
    assert r.status_code == 201, r.text
    return c.get(f"/v1/comparisons/{r.json()['job_id']}/report").json()


def test_pooling_is_the_union_and_off_by_default(pc: TestClient) -> None:
    alone = _report(pc, _post(pc))
    assert alone["evidence"]["file_a"]["pooled_with"] == []
    assert alone["evidence"]["file_a"]["n_messages_used"] == 30
    assert not any("Pooled" in x for x in alone["report"]["limitations"])

    body = _report(pc, _post(pc, (FILE_C,), pool_a=[ALIAS]))
    ev = body["evidence"]
    # 30 + 20: the alias only, not the other speaker in file C
    assert ev["file_a"]["n_messages_used"] == 50
    assert body["report"]["quality_a"]["eligible_messages"] == 50
    assert ev["file_b"]["n_messages_used"] == 30 and ev["file_b"]["pooled_with"] == []
    [p] = ev["file_a"]["pooled_with"]
    assert p["speaker"] == "ana.synth" and p["file_id"] == "E3"
    assert p["link_basis"] == "case_documents" and p["n_messages_used"] == 20
    assert p["sha256"] == sha256_hex(FILE_C.encode())
    notes = [x for x in body["report"]["limitations"] if x.startswith("Pooled known side")]
    assert len(notes) == 1 and "examiner's assumption" in notes[0]
    assert "not something Ryuzaki established" in notes[0]


def test_pooled_account_may_share_the_questioned_file(pc: TestClient) -> None:
    # Di Synth is in the questioned file but is not the questioned account: allowed.
    item = {"file": 0, "speaker": "Di Synth", "file_id": "E2", "link_basis": "other"}
    body = _report(pc, _post(pc, (FILE_B,), pool_a=[item]))
    assert body["evidence"]["file_a"]["n_messages_used"] == 60


def test_questioned_side_can_be_pooled(pc: TestClient) -> None:
    item = {"file": 0, "speaker": "Di Synth", "file_id": "E2"}
    body = _report(pc, _post(pc, (FILE_B,), pool_b=[item]))
    assert body["evidence"]["file_b"]["n_messages_used"] == 60
    assert body["evidence"]["file_b"]["pooled_with"][0]["link_basis"] is None
    assert any(x.startswith("Pooled questioned side") for x in body["report"]["limitations"])


@pytest.mark.parametrize(
    ("pool", "data", "status", "code"),
    [
        # the linked account IS the questioned account
        ((FILE_B,), {"pool_a": [{"file": 0, "speaker": "Cy Synth"}]}, 422, "pool_overlap"),
        # the questioned side pools the known account
        ((FILE_A,), {"pool_b": [{"file": 0, "speaker": "Ana Synth"}]}, 422, "pool_overlap"),
        # the same account pooled into both sides
        (
            (FILE_C,),
            {"pool_a": [ALIAS], "pool_b": [{"file": 0, "speaker": "ana.synth"}]},
            422,
            "pool_overlap",
        ),
        # pooled twice / the side's own account again
        ((FILE_C,), {"pool_a": [ALIAS, ALIAS]}, 422, "pool_duplicate"),
        ((FILE_A,), {"pool_a": [{"file": 0, "speaker": "Ana Synth"}]}, 422, "pool_duplicate"),
        # not in its file, a file not sent, a file sent but unused, malformed
        ((FILE_C,), {"pool_a": [{"file": 0, "speaker": "Nobody Synth"}]}, 422, "speaker_not_found"),
        ((FILE_C,), {"pool_a": [{"file": 1, "speaker": "ana.synth"}]}, 422, "invalid_pool"),
        ((FILE_C, FILE_C), {"pool_a": [ALIAS]}, 422, "invalid_pool"),
        ((FILE_C,), {}, 422, "invalid_pool"),
        ((FILE_C,), {"pool_a": "not json"}, 400, "malformed_request"),
        ((FILE_C,), {"pool_a": []}, 400, "malformed_request"),
        ((FILE_C,), {"pool_a": [{**ALIAS, "link_basis": "hunch"}]}, 400, "malformed_request"),
    ],
)
def test_refusals_name_no_one(
    pc: TestClient,
    audit: AuditLog,
    pool: tuple[str, ...],
    data: dict[str, Any],
    status: int,
    code: str,
) -> None:
    r = _post(pc, pool, **data)
    assert r.status_code == status, r.text
    assert r.json()["code"] == code
    for name in ("Cy Synth", "Ana Synth", "ana.synth", "Nobody Synth", MARKER):
        assert name not in r.text
    assert not [e for e in audit.entries() if e["event"] == "comparison_created"]


def test_audit_records_hashes_and_basis_codes_only(pc: TestClient, audit: AuditLog) -> None:
    case_id = pc.post("/v1/cases", json={"name": "pooling case"}).json()["case_id"]
    r = _post(pc, (FILE_C,), pool_a=[ALIAS], case_id=case_id)
    assert r.status_code == 201, r.text
    [entry] = [e for e in audit.entries() if e["event"] == "comparison_created"]
    assert entry["pooled_a"] == [
        {
            "file_sha256": sha256_hex(FILE_C.encode()),
            "account_sha256": sha256_hex("ana.synth"),
            "file_id": "E3",
            "link_basis": "case_documents",
            "n_messages": 20,
            "n_duplicates_removed": 0,
        }
    ]
    assert "pooled_b" not in entry
    assert entry["pool_link_source"] == "examiner_assumption"
    assert entry["n_messages_a"] == 50
    trail = json.dumps(audit.entries())
    for secret in ("ana.synth", "Ana Synth", "Cy Synth", MARKER, "alias line"):
        assert secret not in trail
    events = pc.get(f"/v1/cases/{case_id}/history").json()["events"]
    [started] = [e for e in events if e["event"] == "comparison_started"]
    assert started["pooled_known"] == [{"file_id": "E3", "link_basis": "case_documents"}]
    assert started["pooled_questioned"] is None


def test_unpooled_comparison_records_no_pool_fields(pc: TestClient, audit: AuditLog) -> None:
    assert _post(pc).status_code == 201
    [entry] = [e for e in audit.entries() if e["event"] == "comparison_created"]
    assert not {"pooled_a", "pooled_b", "pool_link_source"} & set(entry)


def test_printable_report_lists_the_pooled_accounts(pc: TestClient) -> None:
    job = _post(pc, (FILE_C,), pool_a=[ALIAS]).json()["job_id"]
    html = pc.get(f"/v1/comparisons/{job}/report/document").text
    assert "Linked accounts pooled in" in html
    assert "ana.synth in E3" in html and "link basis: case documents" in html
    assert "not established by Ryuzaki" in html
    assert MARKER not in html


def _chat(lines: dict[str, list[str]]) -> str:
    out, k = [], 0
    for speaker, texts in lines.items():
        for t in texts:
            stamp = f"{10 + k // 3600:02d}:{k // 60 % 60:02d}:{k % 60:02d}"
            out.append(f"[2026-01-01 {stamp}] {speaker}: {t}")
            k += 1
    return "\n".join(out) + "\n"


def test_calibration_band_is_chosen_on_the_pooled_sizes(
    make_client: Callable[..., TestClient],
) -> None:
    """choose_route sees the pooled known size: 60 + 60 known messages reach a band that needs
    100, while 60 alone falls back to the default route."""
    bundle = _bundle()
    band_policy = DecisionPolicy(1.0, -1.0, 5, 1, 0.05, 0.05, "synthetic band population")
    bundle["policies"]["forum"]["bands"] = [  # type: ignore[index]
        {
            "fitted": _Fitted(band_policy),
            "min_known": 100,
            "min_questioned": 10,
            "size_range": {"known": [100, 200], "questioned": [5, 100]},
            "case_validation": [],
        }
    ]
    pipe = LuarPipeline(bundle, _StubScorer(0.9), "test-profile")
    real = ModelProfile("real", "test-profile", False, "synthetic", MockScorer(), pipeline=pipe)
    c = make_client(profiles={"real": real})
    a = _chat({"Ana Synth": [_forum(i) for i in range(60)]})
    alias = _chat({"ana.synth": [_forum(i + 200) for i in range(60)]})
    b = _chat({"Cy Synth": [_forum(i + 500) for i in range(20)]})

    def run(pool: bool, alias: str = alias) -> Any:
        files = [
            ("file_a", ("a.txt", a.encode(), "text/plain")),
            ("file_b", ("b.txt", b.encode(), "text/plain")),
        ]
        data = {"speaker_a": "Ana Synth", "speaker_b": "Cy Synth", "model_profile": "real"}
        if pool:
            files.append(("pool_files", ("c.txt", alias.encode(), "text/plain")))
            data["pool_a"] = json.dumps([{"file": 0, "speaker": "ana.synth"}])
        r = c.post("/v1/comparisons", files=files, data=data)
        assert r.status_code == 201, r.text
        return c.get(f"/v1/comparisons/{r.json()['job_id']}/report").json()["report"]

    assert run(False)["calibration_population"] == "synthetic forum population"
    pooled = run(True)
    assert pooled["quality_a"]["eligible_messages"] == 120
    assert pooled["calibration_population"] == "synthetic band population"
    [note] = [x for x in pooled["limitations"] if x.startswith("Pooled known side")]
    assert "The calibration (synthetic band population) was fitted on single accounts" in note
    assert note.count(". ") == 2  # three sentences: combined, assumption, calibration
    # A re-export of the same 60 messages adds nothing, so the band is not reached.
    repeat = _chat({"ana.synth": [_forum(i) for i in range(60)]})
    deduped = run(True, repeat)
    assert deduped["quality_a"]["eligible_messages"] == 60
    assert deduped["calibration_population"] == "synthetic forum population"


def _copy_as(chat: str, old: str, new: str, extra_spaces: bool = False) -> str:
    """The same messages (same times, same text) exported again under another account name."""
    out = chat.replace(f"] {old}: ", f"] {new}: ")
    return out.replace(" line ", "   line ") if extra_spaces else out


def test_repeated_messages_across_pooled_files_are_counted_once(
    pc: TestClient, audit: AuditLog
) -> None:
    # An overlapping export: Ana's 30 messages again (whitespace differs) plus 10 new ones.
    known = make_chat({"Ana Synth": 30}, words=f"known line {MARKER}")
    overlap = _copy_as(known, "Ana Synth", "ana.synth", extra_spaces=True)
    new = make_chat({"ana.synth": 40}, words=f"alias line {MARKER}").splitlines()[30:]
    alias = overlap + "\n".join(new) + "\n"
    body = _report(pc, _post(pc, (alias,), pool_a=[ALIAS]))
    [p] = body["evidence"]["file_a"]["pooled_with"]
    assert p["n_messages_used"] == 10 and p["n_duplicates_removed"] == 30
    assert body["evidence"]["file_a"]["n_messages_used"] == 40
    assert body["report"]["quality_a"]["eligible_messages"] == 40
    [entry] = [e for e in audit.entries() if e["event"] == "comparison_created"]
    assert entry["pooled_a"][0]["n_duplicates_removed"] == 30
    assert entry["pooled_a"][0]["n_messages"] == 10
    html = pc.get(f"/v1/comparisons/{body['job_id']}/report/document").text
    assert "30 repeated messages removed" in html


def test_same_text_at_another_time_is_not_a_repeat(pc: TestClient) -> None:
    alias = make_chat({"ana.synth": 30}, words=f"known line {MARKER}").replace(
        "2026-01-01", "2026-02-01"
    )
    body = _report(pc, _post(pc, (alias,), pool_a=[ALIAS]))
    assert body["evidence"]["file_a"]["pooled_with"][0]["n_duplicates_removed"] == 0
    assert body["evidence"]["file_a"]["n_messages_used"] == 60
