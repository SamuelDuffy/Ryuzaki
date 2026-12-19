"""Phase 09 writing features at the API level: the saved-case path, scope, drilldown and privacy.

Every file and name here is synthetic (Harbour Dispatch, and small CSV cases built below).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings
from textstyle_core.features.registry import FEATURES
from textstyle_core.schemas.writing_features import WritingFeaturesResult
from textstyle_core.writing_features import ENABLED_NAMES

from .conftest import FakeClock
from .test_evidence_foundation import HARBOUR, TEXTS, _case

MAPPING = {"speaker": "who", "text": "body", "timestamp": "at", "conversation_id": "thread"}
T0 = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)
CANONICAL = [f.name for f in FEATURES if f.name in ENABLED_NAMES]


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=AuditLog(clock))


def _csv_case(c: TestClient, rows: list[tuple[str, str | None, str]]) -> str:
    """One mapped CSV exhibit E1: (account, ISO time or None, text) per row."""
    r = c.post("/v1/cases", json={"name": "Writing features synthetic"})
    assert r.status_code == 201, r.text
    case_id: str = r.json()["case_id"]
    lines = ["who,at,thread,body"] + [f'{w},{at or ""},t1,"{t}"' for w, at, t in rows]
    data = {"file_id": "E1", "mapping": json.dumps(MAPPING), "mapping_source": "examiner"}
    files = {"file": ("log.csv", ("\n".join(lines) + "\n").encode(), "text/csv")}
    r = c.post(f"/v1/cases/{case_id}/files", files=files, data=data)
    assert r.status_code == 201, r.text
    return case_id


def _stamp(i: int) -> str:
    return (T0 + timedelta(minutes=i)).isoformat()


def _profile(c: TestClient, case_id: str, **params: Any) -> dict[str, Any]:
    r = c.get(f"/v1/cases/{case_id}/writing-features", params=params)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body: dict[str, Any] = r.json()
    return body


def _records(c: TestClient, case_id: str, limit: int = 3, **params: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        q = {**params, "limit": limit} | ({"cursor": cursor} if cursor else {})
        r = c.get(f"/v1/cases/{case_id}/writing-features/records", params=q)
        assert r.status_code == 200, r.text
        page = r.json()
        out += page["records"]
        cursor = page["next_cursor"]
        if cursor is None:
            assert page["n_records"] == len(out)
            return out


def _row(body: dict[str, Any], name: str) -> dict[str, Any]:
    return next(r for r in body["result"]["payload"]["features"] if r["name"] == name)


# -- the handoff-1 fixture through the saved-case path ----

QUESTIONS = [
    "Are you coming tonight?",
    "Where did the boat go?",
    "The boat left at noon.",
    "see you there",
    "?!",
]


def _question_case(c: TestClient) -> str:
    return _csv_case(c, [("ann", _stamp(i), t) for i, t in enumerate(QUESTIONS)])


def test_question_rate_two_of_four_with_exact_contributing_refs(cc: TestClient) -> None:
    case_id = _question_case(cc)
    body = _profile(cc, case_id)
    result = WritingFeaturesResult.model_validate(body["result"])
    assert result.observation_class == "derived_measurement"
    assert result.feature == "writing_features"
    assert result.status == "ready"
    row = _row(body, "terminal_question")
    assert (row["numerator"], row["denominator"], row["rate"]) == (2.0, 4.0, 0.5)
    assert (row["n_eligible"], row["n_applicable"], row["n_not_applicable"]) == (5, 4, 1)
    assert body["result"]["snapshot_id"] == body["snapshot"]["snapshot_id"]

    params = {"snapshot_id": body["snapshot"]["snapshot_id"], "feature": "terminal_question"}
    contributing = _records(cc, case_id, **params)
    assert [r["ref"]["row_index"] for r in contributing] == [0, 1, 2, 3]
    assert [r["ref"]["row_index"] for r in contributing if r["numerator"] == 1.0] == [0, 1]
    assert all(r["denominator"] == 1.0 and r["applicable"] for r in contributing)
    missing = _records(cc, case_id, applicability="not_applicable", **params)
    assert [(r["ref"]["row_index"], r["numerator"], r["denominator"]) for r in missing] == [
        (4, 0.0, 0.0)
    ]
    assert len(_records(cc, case_id, applicability="all", **params)) == 5
    # pages are stable and metadata only
    assert _records(cc, case_id, limit=1, **params) == contributing
    assert all(
        set(r) == {"ref", "account_ref", "timestamp", "numerator", "denominator", "applicable"}
        for r in contributing
    )


def test_profile_is_descriptive_only_with_no_reference(cc: TestClient) -> None:
    body = _profile(cc, _question_case(cc))
    p = body["result"]["payload"]
    assert p["reference"] == "no_comparable_reference"
    assert p["scope_of_claim"] == "descriptive_only"
    assert set(p["not_claimed"]) >= {"uniqueness", "identification", "likelihood_ratio"}
    assert [r["name"] for r in p["features"]] == CANONICAL
    assert p["volume"]["n_parsed_in_scope"] == p["volume"]["n_eligible"] == 5


def test_language_gate_and_declared_language(cc: TestClient) -> None:
    case_id = _question_case(cc)
    assert _row(_profile(cc, case_id), "fw_article")["reason"] == "language_not_declared"
    assert _row(_profile(cc, case_id, language="fr"), "fw_article")["reason"] == (
        "language_not_supported"
    )
    en = _profile(cc, case_id, language="en")
    assert _row(en, "fw_article")["status"] == "available"
    r = cc.get(
        f"/v1/cases/{case_id}/writing-features/records",
        params={
            "snapshot_id": en["snapshot"]["snapshot_id"],
            "feature": "fw_article",
            "language": "fr",
        },
    )
    assert r.status_code == 400 and r.json()["code"] == "feature_language_gate"


def test_eligibility_policy_scope_and_unknown_feature(cc: TestClient) -> None:
    rows: list[tuple[str, str | None, str]] = [
        ("ann", _stamp(i), f"msg number {i} ok") for i in range(6)
    ]
    rows += [("ann", _stamp(9), "<media omitted>"), ("bob", _stamp(10), "other writer here")]
    case_id = _csv_case(cc, rows)
    scored = _profile(cc, case_id)["result"]["payload"]["volume"]
    everything = _profile(cc, case_id, eligibility="all_messages")["result"]["payload"]["volume"]
    assert (scored["n_parsed_in_scope"], scored["n_eligible"]) == (8, 7)
    assert scored["exclusions"] == [{"reason": "media", "count": 1}]
    assert (everything["n_eligible"], everything["n_excluded"]) == (8, 0)
    ann = next(
        e["account"]["account_ref"]
        for e in cc.get(f"/v1/cases/{case_id}/evidence/events", params={"limit": 50}).json()[
            "events"
        ]
        if e["account_label"] == "ann"
    )
    one = _profile(cc, case_id, account_ref=ann)["result"]["payload"]["volume"]
    assert (one["n_eligible"], one["n_accounts"], one["n_excluded"]) == (6, 1, 1)
    snap = _profile(cc, case_id)["snapshot"]["snapshot_id"]
    r = cc.get(
        f"/v1/cases/{case_id}/writing-features/records",
        params={"snapshot_id": snap, "feature": "no_such_feature"},
    )
    assert r.status_code == 422 and r.json()["code"] == "unknown_feature"
    stale = cc.get(
        f"/v1/cases/{case_id}/writing-features/records",
        params={"snapshot_id": "0" * 32, "feature": "char_count"},
    )
    assert stale.status_code == 409 and stale.json()["code"] == "snapshot_changed"


def test_no_eligible_messages_is_insufficient_not_a_guess(cc: TestClient) -> None:
    case_id = _csv_case(cc, [("ann", _stamp(0), "<media omitted>")])
    body = _profile(cc, case_id)
    assert body["result"]["status"] == "insufficient"
    assert "no_eligible_messages" in body["result"]["reasons"]
    assert all(r["status"] == "unavailable" for r in body["result"]["payload"]["features"])


def test_stability_halves_with_known_question_rates(cc: TestClient) -> None:
    texts = ["is it ready" + ("?" if i < 2 else ".") for i in range(10)]
    texts += ["is it ready" + ("?" if i < 6 else ".") for i in range(10)]
    case_id = _csv_case(cc, [("ann", _stamp(i), t) for i, t in enumerate(texts)])
    s = _profile(cc, case_id)["result"]["payload"]["stability"]
    assert s["status"] == "available"
    assert (s["first_half"]["n_messages"], s["second_half"]["n_messages"]) == (10, 10)
    row = next(r for r in s["rows"] if r["name"] == "terminal_question")
    assert (row["first"]["rate"], row["second"]["rate"]) == (0.2, 0.6)
    assert (row["first"]["denominator"], row["second"]["denominator"]) == (10.0, 10.0)
    assert row["difference"] == pytest.approx(0.4)
    assert row["uncertainty"] == {
        "state": "cannot_estimate",
        "reason": "too_few_blocks",
        "level": None,
        "lower": None,
        "upper": None,
    }


# -- Harbour Dispatch ----


def test_harbour_dispatch_halves_order_and_no_text_anywhere(
    cc: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        case_id = _case(cc, HARBOUR)
        body = _profile(cc, case_id, language="en")
        snap = body["snapshot"]["snapshot_id"]
        pages = [
            _records(
                cc, case_id, snapshot_id=snap, feature=name, applicability="all", language="en"
            )
            for name in ("char_count", "terminal_question", "fw_total")
        ]
        raw = json.dumps([body, pages])
    p = body["result"]["payload"]
    assert [r["name"] for r in p["features"]] == CANONICAL
    assert p["reference"] == "no_comparable_reference"
    assert p["volume"]["n_eligible"] > 0
    s = p["stability"]
    assert s["first_half"]["n_messages"] == s["second_half"]["n_messages"] > 0
    assert s["first_half"]["end_utc"] <= s["second_half"]["start_utc"]
    if s["rows"]:
        assert [r["name"] for r in s["rows"]] == CANONICAL
    assert all(len(rows) == p["volume"]["n_eligible"] for rows in pages)
    assert not any(t in raw for t in TEXTS)
    assert not any(t in caplog.text for t in TEXTS)
    assert "harbour-desk" not in caplog.text
