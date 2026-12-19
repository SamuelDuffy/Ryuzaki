"""ER02: the virtual opposing expert. Fixed rules over what the case records propose objections,
each grounded in a cited exhibit or a method limitation and paired with a test; the examiner
accepts, edits or dismisses each with a reason.

Fixtures are synthetic: the ER10 simulator (E3 re-exports E1: a shared source), a comparison
with a long time gap (the calibrated stub of the T10 workflow test: the gap condition is outside
the validated scope) against a short one, a style-change history whose message length changes at
the reference end against one whose length does not, and the ER04 two-hypothesis matrix.
"""

from __future__ import annotations

import json
import logging
import random
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings
from textstyle_core.schemas.artifacts import ArtifactRef, WholeLocator
from textstyle_core.schemas.objections import MethodLimitation, Objection, ObjectionBasis
from textstyle_eval.simulator import SimulatorSettings, build_case

from .conftest import FakeClock
from .test_comparison_workflow import KNOWN, T0, _chat, _stub_flow
from .test_hypotheses import FIXTURE, SEED, _create, _matrix_body
from .test_scoring_wiring import _forum

# -- helpers ----------------------------------------------------------------------------------


@pytest.fixture
def app(
    make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock
) -> Callable[[], TestClient]:
    def factory() -> TestClient:
        return make_client(
            settings=Settings(cases_dir=tmp_path / "store"),
            audit=AuditLog(clock, tmp_path / "audit.jsonl"),
        )

    return factory


def _review(c: TestClient, case_id: str, **body: Any) -> dict[str, Any]:
    r = c.post(f"/v1/cases/{case_id}/objections/review", json=body)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    out: dict[str, Any] = r.json()
    return out


def _by_rule(out: dict[str, Any], rule: str) -> list[dict[str, Any]]:
    return [o for o in out["objections"] if o["objection"]["rule"] == rule and o["current"]]


def _er10_case(c: TestClient, skip: tuple[str, ...] = ()) -> str:
    built = build_case(SimulatorSettings(seed=7))
    export = json.loads(built["export"]["examiner_export/case_export.json"])
    case_id: str = c.post("/v1/cases", json={"name": "er10"}).json()["case_id"]
    for e in export["exhibits"]:
        if e["file_id"] in skip:
            continue
        raw = built["export"][f"examiner_export/{e['filename']}"]
        files = {"file": (e["filename"], raw, e["media_type"])}
        data = {"file_id": e["file_id"]}
        if e["intended_type"] == "message":
            r = c.post(f"/v1/cases/{case_id}/files", files=files, data=data)
        else:
            r = c.post(
                f"/v1/cases/{case_id}/exhibits", files=files, data=data | {"reader": e["reader"]}
            )
        assert r.status_code == 201, r.text
    return case_id


_WORDS = [
    "harbour",
    "gate",
    "crane",
    "shift",
    "cargo",
    "berth",
    "pilot",
    "tide",
    "rope",
    "deck",
    "ledger",
    "quay",
    "buoy",
    "dock",
    "manifest",
    "signal",
    "lantern",
    "channel",
    "anchor",
    "hull",
    "stern",
    "bow",
    "mast",
    "keel",
    "winch",
    "hatch",
    "tug",
    "barge",
    "pier",
    "wharf",
]


def _history(long_after: bool) -> bytes:
    """One synthetic account, a message an hour: 200 short messages, then 200 that are short
    again (clean) or about four times longer (a length confound at the reference end)."""
    rng = random.Random(4)
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    lines = []
    for i in range(400):
        n = 24 if long_after and i >= 200 else 6
        words = " ".join(rng.choice(_WORDS) for _ in range(n))
        t = (t0 + timedelta(hours=i)).strftime("%Y-%m-%d %H:%M:%S")
        lines.append(f"[{t}] Dana Synth: {words} {i}")
    return ("\n".join(lines) + "\n").encode()


def _style_case(c: TestClient, long_after: bool) -> tuple[str, dict[str, Any]]:
    case_id: str = c.post("/v1/cases", json={"name": "style"}).json()["case_id"]
    r = c.post(
        f"/v1/cases/{case_id}/files",
        files={"file": ("chat.txt", _history(long_after), "text/plain")},
        data={"file_id": "E1"},
    )
    assert r.status_code == 201, r.text
    ev = c.get(f"/v1/cases/{case_id}/evidence/events", params={"limit": 1}).json()["events"][0]
    target = {
        "account_ref": ev["account"]["account_ref"],
        "start": "2026-01-01T00:00:00+00:00",
        "reference_end": (datetime(2026, 1, 1, tzinfo=UTC) + timedelta(hours=200)).isoformat(),
        "end": "2026-02-01T00:00:00+00:00",
        "include_assumed": True,  # TXT chat times carry no zone
    }
    return case_id, target


# -- acceptance: a confound grounds an objection with a control test ---------------------------


def test_shared_source_in_er10_case_grounds_an_objection(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    c = make_client(settings=Settings(cases_dir=tmp_path / "store"))
    case_id = _er10_case(c)
    out = _review(c, case_id)
    assert out["observation_class"] == "review_prompt"
    [shared] = [
        o for o in _by_rule(out, "shared_source_reuse") if "E3" in o["objection"]["subject"]
    ]
    ob = shared["objection"]
    assert ob["subject"] == ["E1", "E3"]
    assert ob["basis"]["kind"] == "analysis_result" and ob["basis"]["feature"] == "text_reuse"
    assert "with E3 excluded" in ob["proposed_test"]
    assert {r["file_id"] for r in ob["exhibits"]} == {"E1", "E3"}
    assert all(r["locator"]["kind"] == "message" for r in ob["exhibits"])
    assert all(s["status"] == "ok" for s in shared["exhibits"])
    # E2's zoneless times are assumed: grounded in the import coverage, with a zone test.
    [assumed] = [o for o in _by_rule(out, "times_assumed") if o["objection"]["subject"] == ["E2"]]
    assert assumed["objection"]["limitation"]["code"] == "timestamp_assumed"
    assert "time zone of E2" in assumed["objection"]["proposed_test"]


def test_clean_er10_case_gets_no_shared_source_objection(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    c = make_client(settings=Settings(cases_dir=tmp_path / "store"))
    case_id = _er10_case(c, skip=("E3",))
    out = _review(c, case_id)
    assert not any("E3" in o["objection"]["subject"] for o in out["objections"])
    assert not _by_rule(out, "shared_source_reuse")


@pytest.mark.parametrize(("gap_days", "raised"), [(600, True), (3, False)])
def test_comparison_time_gap_confound_and_its_control_test(
    tmp_path: Path, clock: FakeClock, gap_days: int, raised: bool
) -> None:
    flow = _stub_flow(tmp_path, clock, 0.05 if raised else 0.95)
    quest = _chat("Cy Synth", [_forum(i + 100) for i in range(12)], T0 + timedelta(days=gap_days))
    flow.import_files({"E1": ("q.txt", quest), "E2": ("k.txt", KNOWN)})
    pinned = flow.pin(
        {
            "questioned": {"file_id": "E1", "account": "Cy Synth"},
            "known": [{"file_id": "E2", "account": "Ana Synth"}],
            "model_profile": "real",
        }
    )
    job = flow.run(pinned["spec"])
    out = _review(flow.client, flow.case_id)
    gap = [
        o
        for o in _by_rule(out, "comparison_condition_not_validated")
        if o["objection"]["subject"] == [job, "time_gap"]
    ]
    if not raised:
        assert gap == []
        return
    [o] = gap
    ob = o["objection"]
    assert ob["basis"] == {
        "kind": "comparison",
        "feature": "comparison",
        "record_id": job,
        "record_revision": None,
        "entry_id": None,
        "code": "time_gap",
    }
    assert ob["limitation"]["method"] == "comparison"
    assert "time gap" in ob["statement"] and "INCONCLUSIVE" in ob["statement"]
    assert ob["proposed_test"].startswith("Re-run the comparison with known writing from E2")
    assert sorted(r["file_id"] for r in ob["exhibits"]) == ["E1", "E2"]
    assert [s["status"] for s in o["exhibits"]] == ["ok", "ok"]
    # The case's comparison list is unchanged by the kept review facts.
    case = flow.client.get(f"/v1/cases/{flow.case_id}").json()
    assert "review" not in case["comparisons"][0]


@pytest.mark.parametrize("long_after", [True, False])
def test_style_change_length_confound(
    make_client: Callable[..., TestClient], tmp_path: Path, long_after: bool
) -> None:
    c = make_client(settings=Settings(cases_dir=tmp_path / "store"))
    case_id, target = _style_case(c, long_after)
    out = _review(c, case_id, style_change=[target])
    length = [
        o
        for o in _by_rule(out, "style_change_confound")
        if o["objection"]["basis"]["code"] == "length"
    ]
    # The unmeasured confounds are a method limitation either way.
    [unmeasured] = _by_rule(out, "style_change_confounds_not_measured")
    assert unmeasured["objection"]["limitation"]["code"] == "confounds_not_measured"
    assert "topic" in unmeasured["objection"]["statement"]
    if not long_after:
        assert length == []
        return
    [o] = length
    ob = o["objection"]
    assert ob["basis"]["feature"] == "style_change_scan"
    assert "median tokens per message" in ob["statement"]
    assert "length band" in ob["proposed_test"]
    assert len(ob["exhibits"]) == 4 and all(s["status"] == "ok" for s in o["exhibits"])


# -- ER04 matrices ----------------------------------------------------------------------------


def test_matrix_rules(app: Callable[[], TestClient]) -> None:
    c = app()
    case_id: str = SEED.seed_case(c)
    SEED.seed_mixed(c, case_id)
    m = _create(c, case_id, _matrix_body(c, case_id))
    out = _review(c, case_id)
    mid = m["matrix"]["matrix_id"]
    rules = {(o["objection"]["rule"], tuple(o["objection"]["subject"])) for o in out["objections"]}
    assert ("observation_shared_by_all", (mid, "O1")) in rules
    assert ("test_pending", (mid, "T1")) in rules
    assert ("uncertainty_open", (mid, "U1")) in rules
    assert not any(s == (mid, "O2") for _, s in rules)  # discriminating: no objection
    # No examiner text or message text goes into an objection.
    text = json.dumps(out)
    m_fx = FIXTURE["matrix"]
    for s in [m_fx["question"]] + [
        e["statement"] for k in ("observations", "tests") for e in m_fx[k]
    ]:
        assert s not in text


# -- decisions --------------------------------------------------------------------------------


def test_decisions_are_kept_audited_and_survive_a_new_review(
    app: Callable[[], TestClient], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    c = app()
    case_id = _er10_case(c)
    out = _review(c, case_id)
    o = _by_rule(out, "shared_source_reuse")[0]
    oid = o["objection"]["objection_id"]
    url = f"/v1/cases/{case_id}/objections/{oid}"
    reason = "Synthetic reason: E3 is a known re-export."
    r = c.put(url, json={"base_revision": 1, "action": "accept", "reason": reason})
    assert r.status_code == 200, r.text
    assert r.json()["review"]["state"] == "accepted" and r.json()["revision"] == 2
    # A stale revision is refused.
    r = c.put(url, json={"base_revision": 1, "action": "dismiss", "reason": "x"})
    assert r.status_code == 409 and r.json()["code"] == "objections_conflict"
    # An edit of the statement and test.
    r = c.put(
        url,
        json={
            "base_revision": 2,
            "action": "edit",
            "reason": "Narrower test.",
            "proposed_test": "Exclude E3 and re-run the timeline.",
        },
    )
    assert r.status_code == 200 and r.json()["review"]["state"] == "edited"
    # A new review keeps the decision (reopened on a fresh app).
    again = _review(app(), case_id)
    kept = next(x for x in again["objections"] if x["objection"]["objection_id"] == oid)
    assert kept["review"]["proposed_test"] == "Exclude E3 and re-run the timeline."
    assert kept["revision"] == 3 and kept["changed_since_decision"] is False
    # The trail holds ids, codes and a hash, never the reason.
    events = c.get(f"/v1/cases/{case_id}/history").json()["events"]
    decided = [e for e in events if e["event"] == "objection_decided"]
    assert [e["objection_state"] for e in decided] == ["accepted", "edited"]
    assert {e["event"] for e in events} >= {"objections_reviewed"}
    assert reason not in json.dumps(events) and reason not in caplog.text


def test_fabricated_exhibit_fails_validation(app: Callable[[], TestClient]) -> None:
    c = app()
    case_id = _er10_case(c)
    out = _review(c, case_id)
    o = _by_rule(out, "shared_source_reuse")[0]
    real = o["objection"]["exhibits"][0]
    url = f"/v1/cases/{case_id}/objections/{o['objection']['objection_id']}"

    def edit(ref: dict[str, Any]) -> Any:
        return c.put(
            url,
            json={"base_revision": 1, "action": "edit", "reason": "r", "exhibits": [ref]},
        )

    for fake, code in (
        ({**real, "file_id": "E99"}, "source_deleted"),
        ({**real, "file_sha256": "0" * 64}, "revision_incompatible"),
        ({**real, "locator": {"kind": "message", "row_index": 99999}}, "ref_not_found"),
        ({**real, "case_id": "f" * 32}, "invalid_objection"),
    ):
        r = edit(fake)
        assert r.json()["code"] == code, r.text
    assert edit(real).status_code == 200

    # The contract itself refuses an objection with no grounds, a wrong id or another case.
    ref = ArtifactRef(
        case_id=case_id,
        file_id="E1",
        file_sha256="a" * 64,
        parse_revision="b" * 32,
        locator=WholeLocator(),
    )
    basis = ObjectionBasis(
        kind="analysis_result", feature="text_reuse", record_id="c" * 32, code="exact"
    )
    good = {
        "objection_id": Objection.compute_id(case_id, "shared_source_reuse", ("E1", "E3")),
        "case_id": case_id,
        "rule": "shared_source_reuse",
        "rules_revision": "r",
        "subject": ("E1", "E3"),
        "statement": "s",
        "basis": basis,
        "proposed_test": "t",
    }
    Objection(**good, exhibits=(ref,))
    Objection(**good, limitation=MethodLimitation(method="text_reuse", code="x", statement="s"))
    with pytest.raises(ValidationError, match="cites an exhibit"):
        Objection(**good)
    with pytest.raises(ValidationError, match="objection_id"):
        Objection(**{**good, "objection_id": "0" * 32}, exhibits=(ref,))
    with pytest.raises(ValidationError, match="another case"):
        Objection(**good, exhibits=(ref.model_copy(update={"case_id": "f" * 32}),))


def test_unknown_objection_and_deleted_case(app: Callable[[], TestClient]) -> None:
    c = app()
    case_id = _er10_case(c)
    r = c.put(
        f"/v1/cases/{case_id}/objections/{'0' * 32}",
        json={"base_revision": 1, "action": "accept", "reason": "r"},
    )
    assert r.status_code == 404
    assert c.get(f"/v1/cases/{case_id}/objections").json()["objections"] == []
