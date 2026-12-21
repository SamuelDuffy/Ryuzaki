"""Phase 10: cross-platform eligibility (ordered specifications, diagnostics, enrollment).

The case is Harbour Dispatch (E1-E6), seeded through the API. Its exhibits span four platform
formats: E1 and E6 Discord, E2 Telegram, E3 email, E4 WhatsApp. The fixture's `reuse` block
names a passage copied between quay-watch on E1 and E4 (a cross-post, excluded). The clean pair
used for the direction tests is harbour-desk on E1 (Discord) with pilot-line on E2 (Telegram):
no exact or normalized passage is shared between them. Synthetic only.

The production direction table is empty, so every ordered direction is unsupported. Tests that
need a supported direction replace the table with a synthetic one in which discord->telegram
has a calibration and telegram->discord does not.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import logging
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api import cross_platform as api_mod
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.settings import Settings
from ryuzaki_core import cross_platform as core
from ryuzaki_core.schemas.cross_platform import CrossPlatformEligibilityPayload

from .conftest import FakeClock

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "tests" / "fixtures" / "synthetic_only" / "harbour_demo"
HD: dict[str, Any] = json.loads((DEMO / "expected.json").read_text(encoding="utf-8"))


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SEED = _script("seed_demo_case")
SYNTHETIC = {
    ("discord", "telegram"): core.DirectionSupport(
        registers=frozenset({("chat", "chat")}), calibration_id="synthetic-cal-d2t"
    ),
    ("telegram", "discord"): core.DirectionSupport(
        registers=frozenset({("chat", "chat")}), calibration_id=None
    ),
}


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


@pytest.fixture
def case_id(cc: TestClient) -> str:
    cid: str = SEED.seed_case(cc)
    return cid


@pytest.fixture
def synthetic(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api_mod, "DIRECTIONS", SYNTHETIC)


def _ctx(c: TestClient, case_id: str) -> tuple[dict[str, Any], dict[tuple[str, str], str]]:
    """Whole-exhibit refs by file id, and account refs by (file id, label)."""
    events: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        q = {"limit": 200, **({"cursor": cursor} if cursor else {})}
        r = c.get(f"/v1/cases/{case_id}/evidence/events", params=q)
        assert r.status_code == 200, r.text
        page = r.json()
        events += page["events"]
        cursor = page.get("next_cursor")
        if not cursor:
            break
    refs = {
        s["file_id"]: {
            "case_id": case_id,
            "file_id": s["file_id"],
            "file_sha256": s["file_sha256"],
            "parse_revision": s["parse_revision"],
            "locator": {"kind": "whole"},
        }
        for s in page["snapshot"]["sources"]
    }
    accounts = {
        (e["ref"]["file_id"], e["account_label"]): e["account"]["account_ref"] for e in events
    }
    return refs, accounts


def _side(ctx: Any, fid: str, label: str, platform: str, writing_register: str = "chat") -> Any:
    refs, accounts = ctx
    return {
        "exhibit": refs[fid],
        "account_ref": accounts[(fid, label)],
        "platform": platform,
        "writing_register": writing_register,
    }


def _declare(c: TestClient, case_id: str, known: Any, questioned: Any, code: int = 201) -> Any:
    r = c.post(
        f"/v1/cases/{case_id}/cross-platform/specs", json={"known": known, "questioned": questioned}
    )
    assert r.status_code == code, r.text
    return r.json()


def _elig(c: TestClient, case_id: str, spec_id: str) -> dict[str, Any]:
    r = c.get(f"/v1/cases/{case_id}/cross-platform/specs/{spec_id}/eligibility")
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    out: dict[str, Any] = r.json()["result"]
    return out


def _codes(result: dict[str, Any], passed: bool | None = None) -> set[str]:
    return {
        d["code"]
        for d in result["payload"]["diagnostics"]
        if passed is None or d["passed"] is passed
    }


def _desk(c: TestClient, case_id: str) -> tuple[Any, Any]:
    ctx = _ctx(c, case_id)
    return _side(ctx, "E1", "harbour-desk", "discord"), _side(ctx, "E2", "pilot-line", "telegram")


# -- ordered specifications -------------------------------------------------------------------


def test_direction_is_stored_explicitly(cc: TestClient, case_id: str) -> None:
    e1, e2 = _desk(cc, case_id)
    ab = _declare(cc, case_id, e1, e2)
    ba = _declare(cc, case_id, e2, e1)
    assert ab["spec_id"] != ba["spec_id"]
    assert ab["direction"] == {"known_platform": "discord", "questioned_platform": "telegram"}
    assert ba["direction"] == {"known_platform": "telegram", "questioned_platform": "discord"}
    assert ab["known"]["exhibit"]["file_id"] == "E1" and ba["known"]["exhibit"]["file_id"] == "E2"
    _declare(cc, case_id, e1, e2, code=409)  # the same ordered specification again
    over = cc.get(f"/v1/cases/{case_id}/cross-platform").json()
    assert [s["spec_id"] for s in over["specs"]] == [ab["spec_id"], ba["spec_id"]]
    assert over["supported_directions"] == []
    # Withdrawn, then declared again: a new audit position, the same content id.
    assert cc.delete(f"/v1/cases/{case_id}/cross-platform/specs/{ab['spec_id']}").status_code == 204
    again = _declare(cc, case_id, e1, e2)
    assert again["spec_id"] == ab["spec_id"] and again["declared_seq"] > ab["declared_seq"]


def test_production_directions_are_unsupported_with_no_score(cc: TestClient, case_id: str) -> None:
    e1, e2 = _desk(cc, case_id)
    for known, questioned in ((e1, e2), (e2, e1)):
        res = _elig(cc, case_id, _declare(cc, case_id, known, questioned)["spec_id"])
        p = res["payload"]
        assert p["eligibility"] == "unsupported"
        assert p["score_available"] is False
        assert {"direction_unsupported", "register_unsupported", "calibration_missing"} <= _codes(
            res, passed=False
        )
        assert {"platform_matches_format", "material_sufficient", "provenance_clear"} <= _codes(
            res, passed=True
        )
        assert res["observation_class"] == "derived_measurement"


def test_direction_asymmetry(cc: TestClient, case_id: str, synthetic: None) -> None:
    e1, e2 = _desk(cc, case_id)
    fwd = _elig(cc, case_id, _declare(cc, case_id, e1, e2)["spec_id"])
    rev = _elig(cc, case_id, _declare(cc, case_id, e2, e1)["spec_id"])
    assert fwd["payload"]["eligibility"] == "eligible"
    assert _codes(fwd, passed=False) == set()
    assert "calibration_available" in _codes(fwd, passed=True)
    assert rev["payload"]["eligibility"] == "unsupported"
    assert _codes(rev, passed=False) == {"calibration_missing"}
    for res in (fwd, rev):  # eligible or not, no score
        assert res["payload"]["score_available"] is False
    over = cc.get(f"/v1/cases/{case_id}/cross-platform").json()
    assert len(over["supported_directions"]) == 2


# -- each failure reason ----------------------------------------------------------------------


def test_each_failure_reason(cc: TestClient, case_id: str, synthetic: None) -> None:
    ctx = _ctx(cc, case_id)
    _, accounts = ctx

    def fails(known: Any, questioned: Any) -> tuple[str, set[str]]:
        res = _elig(cc, case_id, _declare(cc, case_id, known, questioned)["spec_id"])
        return res["payload"]["eligibility"], _codes(res, passed=False)

    desk1 = _side(ctx, "E1", "harbour-desk", "discord")
    # Unsupported: one platform; a direction with no entry; a register shift; a wrong platform.
    assert fails(desk1, _side(ctx, "E6", "dispatch-lead", "discord")) == (
        "unsupported",
        {"same_platform"},
    )
    e4 = _side(ctx, "E4", "quay-watch", "whatsapp")
    elig, codes = fails(desk1, e4)
    assert elig == "unsupported" and "direction_unsupported" in codes
    elig, codes = fails(
        desk1, _side(ctx, "E2", "harbour-desk", "telegram", writing_register="email")
    )
    assert elig == "unsupported" and "register_shift" in codes
    elig, codes = fails(desk1, _side(ctx, "E2", "harbour-desk", "sms"))
    assert "platform_conflicts_format" in codes
    # Ineligible: the cross-posted passage between quay-watch on E1 and on E4 (fixture P2).
    assert ["E1", "quay-watch", "exact"] in HD["reuse"]["passages"]["P2"]
    elig, codes = fails(_side(ctx, "E1", "quay-watch", "discord"), {**e4, "platform": "telegram"})
    assert "copy_family_overlap" in codes
    # Ineligible: one exhibit or one account on both sides; an account not in the exhibit.
    same = {**desk1, "platform": "telegram"}
    elig, codes = fails(desk1, same)
    assert elig == "ineligible"
    assert {"same_exhibit", "same_account", "platform_conflicts_format"} <= codes
    wrong = {
        **_side(ctx, "E2", "harbour-desk", "telegram"),
        "account_ref": accounts[("E1", "tide-replies")],
    }
    elig, codes = fails(desk1, wrong)
    assert elig == "ineligible" and {"account_not_found", "insufficient_messages"} <= codes
    # Insufficient: the email exhibit has at most five messages per account.
    assert max(HD["d3"]["by_account"].values()) < core.MINIMUM_MESSAGES
    mail = _side(ctx, "E3", "pilots@harbour-demo.example", "email", writing_register="email")
    elig, codes = fails({**desk1, "writing_register": "email"}, mail)
    assert "insufficient_messages" in codes
    # Shared source: an exact copy of E2's bytes added as E11.
    raw = (DEMO / HD["exhibits"]["E2"]["filename"]).read_bytes()
    r = cc.post(
        f"/v1/cases/{case_id}/files",
        files={"file": ("E11.json", raw, "application/json")},
        data={"file_id": "E11"},
    )
    assert r.status_code == 201, r.text
    ctx = _ctx(cc, case_id)
    elig, codes = fails(
        _side(ctx, "E11", "harbour-desk", "discord"),
        _side(ctx, "E2", "harbour-desk", "telegram"),
    )
    assert elig == "ineligible"
    assert {"shared_source", "copy_family_overlap", "platform_conflicts_format"} <= codes


def test_changed_exhibit_is_unavailable(cc: TestClient, case_id: str) -> None:
    e1, e2 = _desk(cc, case_id)
    spec = _declare(cc, case_id, e1, e2)
    assert cc.delete(f"/v1/cases/{case_id}/files/E2").status_code == 204
    res = _elig(cc, case_id, spec["spec_id"])
    assert res["status"] == "unavailable" and res["reasons"] == ["exhibit_missing"]
    assert res["payload"]["eligibility"] == "unsupported"
    assert "exhibit_missing" in _codes(res, passed=False)


def test_spec_input_is_checked(cc: TestClient, case_id: str) -> None:
    e1, e2 = _desk(cc, case_id)
    stale = {**e2, "exhibit": {**e2["exhibit"], "file_sha256": "0" * 64}}
    r = cc.post(
        f"/v1/cases/{case_id}/cross-platform/specs", json={"known": e1, "questioned": stale}
    )
    assert (r.status_code, r.json()["code"]) == (409, "revision_incompatible")
    bad = {**e2, "platform": "myspace"}
    r = cc.post(f"/v1/cases/{case_id}/cross-platform/specs", json={"known": e1, "questioned": bad})
    assert (r.status_code, r.json()["code"]) == (400, "malformed_request")
    r = cc.get(f"/v1/cases/{case_id}/cross-platform/specs/{'a' * 32}/eligibility")
    assert r.status_code == 404


# -- the no-score guarantee -------------------------------------------------------------------

FORBIDDEN = {
    "score",
    "scores",
    "lr",
    "log10_lr",
    "llr",
    "likelihood_ratio",
    "verdict",
    "decision",
    "answer",
    "probability",
    "similarity",
    "category_answer",
    "supports",
    "inconsistent",
}


def _keys(x: Any) -> set[str]:
    if isinstance(x, dict):
        return set(x) | {k for v in x.values() for k in _keys(v)}
    if isinstance(x, list):
        return {k for v in x for k in _keys(v)}
    return set()


def test_no_score_anywhere(cc: TestClient, case_id: str, synthetic: None) -> None:
    e1, e2 = _desk(cc, case_id)
    spec = _declare(cc, case_id, e1, e2)
    bodies = [
        _elig(cc, case_id, spec["spec_id"]),
        cc.get(f"/v1/cases/{case_id}/cross-platform").json(),
    ]
    for body in bodies:
        assert not _keys(body) & FORBIDDEN
        text = json.dumps(body).lower()
        for word in ("log10", "supports", "inconsistent"):
            assert word not in text
    # The contract has no field that could carry a score, and refuses one.
    payload = bodies[0]["payload"]
    with pytest.raises(ValueError):
        CrossPlatformEligibilityPayload.model_validate({**payload, "log10_lr": 0.9})
    with pytest.raises(ValueError):
        CrossPlatformEligibilityPayload.model_validate({**payload, "score_available": True})
    # The OpenAPI schemas of this feature name no score field either.
    schemas = cc.get("/openapi.json").json()["components"]["schemas"]
    for name, schema in schemas.items():
        if (
            "CrossPlatform" in name
            or name.startswith("Enrollment")
            or name == "EligibilityDiagnostic"
        ):
            assert not set(schema.get("properties", {})) & FORBIDDEN, name


def test_production_scoring_is_not_reached() -> None:
    """The feature imports nothing from the scoring, calibration or decision code."""
    for mod in (api_mod, core):
        tree = ast.parse(Path(str(mod.__file__)).read_text(encoding="utf-8"))
        names = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | {
            a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names
        }
        for bad in ("scoring", "calibration", "decision", "fusion", "encoders", "scoring_wiring"):
            assert not any(bad in n.split(".") for n in names), (mod.__name__, bad)
    assert core.DIRECTIONS == {}


# -- enrollment -------------------------------------------------------------------------------


def _specimen(**changes: Any) -> dict[str, Any]:
    row = {
        "author_key": "w1",
        "platform": "discord",
        "writing_register": "chat",
        "date": "2026-01-01",
        "consent_declared": True,
        "linkage_declared": True,
        "previously_scored": False,
        "split": "final",
        "thread_group": "t1",
        "source_family": "s1",
        "copy_family": "c1",
        "n_messages": 12,
    }
    return {**row, **changes}


def test_enrollment_counts_cells(cc: TestClient, case_id: str) -> None:
    base = f"/v1/cases/{case_id}/cross-platform/enrollment"

    def add(**changes: Any) -> str:
        r = cc.post(f"{base}/specimens", json=_specimen(**changes))
        assert r.status_code == 201, r.text
        sid: str = r.json()["specimens"][-1]["specimen_id"]
        return sid

    a = add()
    b = add(platform="telegram", thread_group="t2", source_family="s2", copy_family="c2")
    c = add(
        author_key="w2",
        platform="telegram",
        thread_group="t3",
        source_family="s3",
        copy_family="c3",
    )
    d = add(
        author_key="w3",
        platform="telegram",
        thread_group="t4",
        source_family="s4",
        copy_family="c4",
        consent_declared=False,
    )
    e = add(
        author_key="w4",
        platform="telegram",
        thread_group="t5",
        source_family="s5",
        copy_family="c5",
        linkage_declared=False,
        n_messages=3,
    )

    def unit(k: str, q: str) -> dict[str, Any]:
        r = cc.post(f"{base}/units", json={"known_specimen_id": k, "questioned_specimen_id": q})
        assert r.status_code == 201, r.text
        out: dict[str, Any] = r.json()
        return out

    unit(a, b)  # same writer, discord->telegram
    unit(b, a)  # same writer, telegram->discord: its own cell
    unit(a, c)  # different writer; reuses specimen a, but in another cell
    unit(a, d)  # consent not declared
    rec = unit(c, b)  # telegram->telegram
    probs = {s["specimen_id"]: s["problems"] for s in rec["specimens"]}
    assert probs[a] == [] and probs[d] == ["consent_not_declared"]
    assert probs[e] == ["linkage_not_declared", "insufficient_messages"]
    units = rec["units"]
    assert [u["usable"] for u in units] == [True, True, True, False, False]
    assert units[3]["problems"] == ["specimen_problem"]
    assert units[4]["problems"] == ["same_platform"]
    cells = {
        (x["direction"]["known_platform"], x["direction"]["questioned_platform"], x["truth"]): (
            x["n_usable"],
            x["n_remaining"],
        )
        for x in rec["cells"]
    }
    assert rec["planning_floor"] == 150
    assert cells == {
        ("discord", "telegram", "different_writer"): (1, 149),
        ("discord", "telegram", "same_writer"): (1, 149),
        ("telegram", "discord", "same_writer"): (1, 149),
    }
    # A second unit with the same specimens in one cell is not independent.
    rec = unit(a, b)
    assert rec["units"][-1]["problems"] == ["not_independent"]
    # A group in two splits makes both specimens unusable.
    f = add(
        author_key="w1",
        platform="slack",
        split="dev",
        thread_group="t9",
        source_family="s9",
        copy_family="c9",
    )
    rec = cc.get(f"/v1/cases/{case_id}/cross-platform").json()["enrollment"]
    probs = {s["specimen_id"]: s["problems"] for s in rec["specimens"]}
    assert "group_crosses_splits" in probs[f] and "group_crosses_splits" in probs[a]
    # Withdrawing it restores the counts.
    r = cc.delete(f"{base}/{f}")
    assert r.status_code == 200
    assert {x["n_usable"] for x in r.json()["cells"]} == {1}
    r = cc.post(f"{base}/units", json={"known_specimen_id": f, "questioned_specimen_id": a})
    assert (r.status_code, r.json()["code"]) == (422, "unknown_specimen")
    r = cc.post(f"{base}/specimens", json=_specimen(author_key="Jane Doe"))
    assert r.status_code == 400  # a key, never a name


# -- privacy ----------------------------------------------------------------------------------


def test_no_names_or_text_in_trail_or_logs(
    cc: TestClient, case_id: str, audit_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    e1, e2 = _desk(cc, case_id)
    spec = _declare(cc, case_id, e1, e2)
    res = _elig(cc, case_id, spec["spec_id"])
    cc.post(
        f"/v1/cases/{case_id}/cross-platform/enrollment/specimens",
        json=_specimen(author_key="enrol-key-7"),
    )
    trail = audit_path.read_text(encoding="utf-8")
    events = [json.loads(x)["event"] for x in trail.splitlines()]
    assert "cross_platform_spec_declared" in events
    assert "cross_platform_enrollment_added" in events
    for secret in ("harbour-desk", "enrol-key-7", HD["exhibits"]["E1"]["filename"]):
        assert secret not in trail
        assert secret not in caplog.text
        assert secret not in json.dumps(res)
