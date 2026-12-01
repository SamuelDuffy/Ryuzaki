"""POST /v1/plan-review (A7): the skeptical reviewer. Warnings only, from structure only; the
stand-in model may only reorder and reword them. All names are synthetic; no real model runs."""

from __future__ import annotations

import importlib.util
import json
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.agent_review import PlanReviewRequest, apply_phrasing, review
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings

from .conftest import FakeClock

ROOT = Path(__file__).resolve().parents[2]
MARKER = f"zqxrev{uuid.uuid4().hex[:12]}"


def side(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "file_id": "E1",
        "file_name": "synthetic-chat.json",
        "account": "alpha_synth",
        "n_messages": 120,
        "first_message_date": "2024-03-01",
        "last_message_date": "2024-06-01",
        "writing_register": "irc",
        "register_checked": True,
        "file_n_messages": 400,
        "file_excluded": {},
        "file_accounts": ["alpha_synth", "beta_synth"],
    }
    return {**base, **over}


def body(known: dict[str, Any], questioned: dict[str, Any], **over: Any) -> dict[str, Any]:
    return {"known": known, "questioned": questioned, "min_known": 10, "min_questioned": 5, **over}


CLEAN = body(
    side(),
    side(file_id="E2", file_name="other-chat.json", account="beta_synth"),
)


def ids(b: dict[str, Any]) -> list[str]:
    return [w.id for w in review(PlanReviewRequest.model_validate(b))]


# --------------------------------------------------------------------- deterministic checks


def test_clean_pair_has_no_warnings() -> None:
    assert ids(CLEAN) == []


def test_same_file_cites_x18_and_never_blocks(client: TestClient) -> None:
    b = body(side(), side(account="beta_synth"))
    r = client.post("/v1/plan-review", json=b)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["blocks_comparison"] is False
    assert out["phrasing"] == "deterministic"
    (w,) = out["warnings"]
    assert w["id"] == "same_file" and w["check"] == "same_source" and w["level"] == "warning"
    assert w["text"].startswith("Both sides come from the same file (E1).") and w["action"]
    # No shared conversation is known, so the wording must not claim one.
    assert "conversation" not in w["text"]
    assert w["evidence"] == ["artifacts/analyses/x18_topic_warning-forum-3c6312c2/report.json"]
    for path in w["evidence"]:
        assert (ROOT / path).is_file()
    # No probability, percentage or verdict in any warning.
    assert "%" not in json.dumps(out) and "likel" not in json.dumps(out).lower()


def test_time_gap_bins_and_evidence() -> None:
    k = side(first_message_date="2020-01-01", last_message_date="2020-03-01")
    q6 = side(
        file_id="E2", account="b", first_message_date="2020-12-01", last_message_date="2021-01-01"
    )
    q18 = side(
        file_id="E2", account="b", first_message_date="2022-06-01", last_message_date="2022-07-01"
    )
    near = side(
        file_id="E2", account="b", first_message_date="2020-05-01", last_message_date="2020-06-01"
    )
    w6 = review(PlanReviewRequest.model_validate(body(k, q6)))
    w18 = review(PlanReviewRequest.model_validate(body(k, q18)))
    assert [w.id for w in w6] == ["time_gap"] and "6 to 18 months" in w6[0].text
    assert "more than 18 months" in w18[0].text and "about 27 months apart" in w18[0].text
    assert set(w18[0].evidence) == {
        "artifacts/analyses/x21_time_gap-95b66667/results.json",
        "artifacts/analyses/x22_time_gap_irc-8e2057a5/results.json",
    }
    for path in w18[0].evidence:
        assert (ROOT / path).is_file()
    assert ids(body(k, near)) == []
    # Reverse order (questioned before known) and missing dates.
    assert ids(body(q18, k)) == ["time_gap"]
    nodate = side(file_id="E2", account="b", first_message_date=None, last_message_date=None)
    assert ids(body(k, nodate)) == ["dates_unknown"]


def test_dates_unknown_says_which_checks_did_not_run() -> None:
    k = side()
    nodate = side(file_id="E2", account="b", first_message_date=None, last_message_date=None)
    (w,) = review(PlanReviewRequest.model_validate(body(k, nodate)))
    assert w.id == "dates_unknown" and w.level == "note" and w.check == "dates"
    assert w.text == "Dates unknown on one side: the date-gap and AI-era checks didn't run."
    (w,) = review(PlanReviewRequest.model_validate(body(nodate, {**nodate, "file_id": "E3"})))
    assert w.text == "Dates unknown on both sides: the date-gap and AI-era checks didn't run."
    # Only a first date missing: the AI-era check still ran on the last dates.
    nofirst = side(file_id="E2", account="b", first_message_date=None)
    (w,) = review(PlanReviewRequest.model_validate(body(k, nofirst)))
    assert w.text == "Dates unknown on one side: the date-gap check didn't run."
    # Both sides dated: no note.
    assert ids(CLEAN) == []


def test_register_mismatch_and_unchecked() -> None:
    q = side(file_id="E2", account="b", writing_register="email", register_checked=False)
    assert ids(body(side(), q)) == ["register_mismatch", "register_unchecked"]


def test_heavy_quote_removal_is_counted_from_cleaning_stats() -> None:
    heavy = side(
        file_id="E2", account="b", file_n_messages=30, file_excluded={"quote": 8, "forward": 4}
    )
    light = side(file_id="E2", account="b", file_n_messages=300, file_excluded={"quote": 8})
    w = review(PlanReviewRequest.model_validate(body(side(), heavy)))
    assert [x.id for x in w] == ["heavy_quote_removal"] and "12 of 42" in w[0].text
    assert ids(body(side(), light)) == []


@pytest.mark.parametrize(
    "name", ["noreply@example.org", "support@example.org", "DeployBot", "build-bot", "x [bot]"]
)
def test_shared_or_bot_names(name: str) -> None:
    q = side(file_id="E2", account=name, file_accounts=[name])
    assert ids(body(side(), q)) == ["shared_or_bot_name"]


@pytest.mark.parametrize("name", ["abbott", "robotics_fan", "information_age", "alpha_synth"])
def test_ordinary_names_are_not_flagged(name: str) -> None:
    q = side(file_id="E2", account=name, file_accounts=[name])
    assert ids(body(side(), q)) == []


def test_numbered_account_pattern() -> None:
    names = ["user1", "user2", "user3", "alpha_synth"]
    q = side(file_id="E2", account="user2", file_accounts=names)
    assert ids(body(side(), q)) == ["name_pattern"]
    two = side(file_id="E2", account="user2", file_accounts=["user1", "user2"])
    assert ids(body(side(), two)) == []


def test_small_sides_near_minimum_only_with_rules() -> None:
    k = side(n_messages=12)
    q = side(file_id="E2", account="b", n_messages=6)
    w = review(PlanReviewRequest.model_validate(body(k, q)))
    assert [x.id for x in w] == ["small_side"]
    assert "questioned 6 (minimum 5) and known 12 (minimum 10)" in w[0].text
    no_rules = body(k, q)
    del no_rules["min_known"], no_rules["min_questioned"]
    assert ids(no_rules) == []
    # Below the minimum is the gate's problem, not a reviewer warning.
    assert ids(body(side(n_messages=4), side(file_id="E2", account="b", n_messages=3))) == []


def test_links_between_sides_direct_and_through_a_third_account() -> None:
    k, q = side(), side(file_id="E2", account="beta_synth")
    direct = [
        {
            "a": {"file_id": "E1", "account": "alpha_synth"},
            "b": {"file_id": "E2", "account": "beta_synth"},
        }
    ]
    chain = [
        {"a": {"file_id": "E1", "account": "alpha_synth"}, "b": {"file_id": "E3", "account": "c"}},
        {"a": {"file_id": "E3", "account": "c"}, "b": {"file_id": "E2", "account": "beta_synth"}},
    ]
    other = [
        {"a": {"file_id": "E2", "account": "beta_synth"}, "b": {"file_id": "E3", "account": "c"}}
    ]
    assert ids(body(k, q, links=direct)) == ["sides_linked"]
    assert ids(body(k, q, links=chain)) == ["sides_linked"]
    w = review(PlanReviewRequest.model_validate(body(k, q, links=other)))
    assert [x.id for x in w] == ["side_has_links"] and "linked to 1 other account." in w[0].text


def test_sides_linked_action_names_the_recorded_basis() -> None:
    k, q = side(), side(file_id="E2", account="beta_synth")
    ends = {
        "a": {"file_id": "E1", "account": "alpha_synth"},
        "b": {"file_id": "E2", "account": "beta_synth"},
    }

    def action(links: list[dict[str, Any]]) -> str:
        (w,) = review(PlanReviewRequest.model_validate(body(k, q, links=links)))
        assert w.id == "sides_linked"
        return w.action

    docs = action([{**ends, "basis": "case_documents"}])
    assert "You recorded the link as based on case documents." in docs
    assert "note what it was based on" not in docs
    names = action([{**ends, "basis": "account_names"}])
    assert "based on similar account names" in names and "only a lead" in names
    # Not recorded (an old link): ask for it, as before.
    assert "No basis was recorded for the link; note what it was based on." in action([ends])
    chain: list[dict[str, Any]] = [
        {"a": ends["a"], "b": {"file_id": "E3", "account": "c"}, "basis": "examiner_knowledge"},
        {"a": {"file_id": "E3", "account": "c"}, "b": ends["b"]},
    ]
    mixed = action(chain)
    assert "based on your own knowledge" in mixed and "some of these links" in mixed
    # An unknown basis code is refused by the request model.
    with pytest.raises(ValueError):
        PlanReviewRequest.model_validate(body(k, q, links=[{**ends, "basis": "hunch"}]))


def test_ai_era_only_when_the_sides_straddle_the_date() -> None:
    k = side(first_message_date="2021-01-01", last_message_date="2021-06-01")
    q = side(
        file_id="E2", account="b", first_message_date="2023-01-01", last_message_date="2023-02-01"
    )
    w = review(PlanReviewRequest.model_validate(body(k, q)))
    assert [x.id for x in w] == ["time_gap", "ai_era"]
    assert "Only the questioned writing" in w[1].text
    both_after = side(first_message_date="2023-01-01", last_message_date="2023-01-20")
    assert ids(body(both_after, q)) == []


def test_everything_at_once_keeps_priority_order() -> None:
    k = side(
        account="support",
        register_checked=False,
        n_messages=11,
        first_message_date="2019-01-01",
        last_message_date="2019-02-01",
        file_n_messages=20,
        file_excluded={"quote": 30},
    )
    q = side(
        account="user1",
        n_messages=6,
        file_accounts=["user1", "user2", "user3"],
        first_message_date="2023-05-01",
        last_message_date="2023-06-01",
    )
    link = [
        {"a": {"file_id": "E1", "account": "support"}, "b": {"file_id": "E1", "account": "user1"}}
    ]
    assert ids(body(k, q, links=link)) == [
        "sides_linked",
        "same_file",
        "time_gap",
        "ai_era",
        "heavy_quote_removal",
        "shared_or_bot_name",
        "name_pattern",
        "small_side",
        "register_unchecked",
    ]


def test_request_is_structure_only_and_strict(client: TestClient) -> None:
    bad = {**CLEAN, "texts": ["hello"]}
    assert client.post("/v1/plan-review", json=bad).status_code == 400
    extra_side = body(side(messages=["hello"]), side(file_id="E2", account="b"))
    assert client.post("/v1/plan-review", json=extra_side).status_code == 400
    bad_id = body(side(file_id="../x"), side(file_id="E2", account="b"))
    assert client.post("/v1/plan-review", json=bad_id).status_code == 400


# --------------------------------------------------------------------- stand-in model phrasing


def _with(
    make_client: Callable[..., TestClient], answer: dict[str, Any] | Exception
) -> tuple[TestClient, list[Any]]:
    """A stand-in for the local model: returns a fixed answer (or fails)."""
    calls: list[Any] = []

    def fake(warnings: list[dict[str, str]]) -> dict[str, Any]:
        calls.append(warnings)
        if isinstance(answer, Exception):
            raise answer
        return answer

    return make_client(review_phraser=fake), calls


SEVERAL = body(
    side(first_message_date="2019-01-01", last_message_date="2019-02-01"),
    side(account="beta_synth", first_message_date="2022-01-01", last_message_date="2022-02-01"),
)


def test_model_may_reorder_and_reword(make_client: Callable[..., TestClient]) -> None:
    c, calls = _with(
        make_client,
        {"order": ["time_gap"], "texts": {"same_file": "Both sides are from E1, one chat."}},
    )
    out = c.post("/v1/plan-review", json={**SEVERAL, "phrase": True}).json()
    assert out["phrasing"] == "assistant"
    assert [w["id"] for w in out["warnings"]] == ["time_gap", "same_file"]  # none dropped
    assert out["warnings"][1]["text"] == "Both sides are from E1, one chat."
    # The model sees the warning ids, texts and actions only.
    assert set(calls[0][0]) == {"id", "text", "action"}


def test_model_not_asked_unless_phrase(make_client: Callable[..., TestClient]) -> None:
    c, calls = _with(make_client, {"order": []})
    assert c.post("/v1/plan-review", json=SEVERAL).json()["phrasing"] == "deterministic"
    assert calls == []


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        ({"order": ["same_file", "time_gap", "invented"]}, "unknown_warning"),
        ({"texts": {"invented": "Also, the accounts are probably bots."}}, "unknown_warning"),
        ({"texts": {"same_file": "These are likely the same writer."}}, "claim_language"),
        ({"texts": {"same_file": "There is a 90% chance of a false match."}}, "claim_language"),
        ({"texts": {"same_file": "This one is safe to ignore."}}, "claim_language"),
        ({"texts": {"time_gap": "The writing is 7 years apart."}}, "number_not_in_warning"),
        ({"texts": {"same_file": "Both sides are from E1 and E4."}}, "exhibit_not_in_warning"),
        ({"texts": {"same_file": "Two\nlines."}}, "length_or_lines"),
        ({"order": ["same_file", "same_file", "time_gap"]}, "duplicate_warning"),
        ({"order": "time_gap"}, "malformed"),
    ],
)
def test_bad_model_answers_fall_back_to_the_checks(
    make_client: Callable[..., TestClient], answer: dict[str, Any], code: str
) -> None:
    c, _ = _with(make_client, answer)
    plain = c.post("/v1/plan-review", json=SEVERAL).json()
    out = c.post("/v1/plan-review", json={**SEVERAL, "phrase": True}).json()
    assert out["phrasing"] == "deterministic"
    assert code in out["phrasing_rejected_because"]
    assert out["warnings"] == plain["warnings"]


def test_model_failure_keeps_the_warnings(make_client: Callable[..., TestClient]) -> None:
    c, _ = _with(make_client, ConnectionError())
    out = c.post("/v1/plan-review", json={**SEVERAL, "phrase": True})
    assert out.status_code == 200
    assert out.json()["phrasing_rejected_because"] == ["assistant_unavailable"]
    assert [w["id"] for w in out.json()["warnings"]] == ["same_file", "time_gap"]


def test_apply_phrasing_cannot_change_level_or_evidence() -> None:
    ws = review(PlanReviewRequest.model_validate(SEVERAL))
    out, rejected = apply_phrasing(
        ws, {"texts": {"time_gap": "The two sides are about 35 months apart."}}
    )
    assert rejected == []
    assert [(w.id, w.level, w.evidence, w.action) for w in out] == [
        (w.id, w.level, w.evidence, w.action) for w in ws
    ]


# --------------------------------------------------------------------- audit trail


@pytest.fixture
def audit(clock: FakeClock) -> AuditLog:
    return AuditLog(clock)


def test_review_recorded_with_ids_only(
    make_client: Callable[..., TestClient], tmp_path: Path, audit: AuditLog
) -> None:
    c = make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=audit)
    case_id = c.post("/v1/cases", json={"name": f"case {MARKER}"}).json()["case_id"]
    named = body(
        side(account=f"{MARKER}_k", file_name=f"{MARKER}.json"),
        side(account=f"{MARKER}_q"),
        case_id=case_id,
        source="proposal",
    )
    r = c.post("/v1/plan-review", json=named)
    assert r.status_code == 200, r.text
    entry = audit.entries()[-1]
    assert entry["event"] == "plan_reviewed" and entry["case_id"] == case_id
    assert entry["warning_ids"] == ["same_file"] and entry["reviewed"] == "proposal"
    assert entry["known_file_id"] == "E1" and entry["questioned_file_id"] == "E1"
    assert MARKER not in json.dumps(entry)
    hist = c.get(f"/v1/cases/{case_id}/history").json()["events"]
    assert hist[-1]["event"] == "plan_reviewed" and hist[-1]["warning_ids"] == ["same_file"]
    assert MARKER not in json.dumps(hist)
    # Without a case nothing is recorded; an unknown case is 404.
    n = len(audit.entries())
    assert c.post("/v1/plan-review", json=CLEAN).status_code == 200
    assert len(audit.entries()) == n
    assert c.post("/v1/plan-review", json={**CLEAN, "case_id": "0" * 32}).status_code == 404


def test_no_names_in_logs(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    named = body(side(account=f"{MARKER}_k"), side(account=f"{MARKER}_q"))
    with caplog.at_level("DEBUG"):
        assert client.post("/v1/plan-review", json=named).status_code == 200
    assert MARKER not in caplog.text


# --------------------------------------------------------------------- agent server route


def test_agent_server_review_route_with_a_fake_model() -> None:
    """agent/server.py's /review handler, without loading MLX (fake Extractor)."""
    import threading
    import urllib.error
    import urllib.request
    from http.server import ThreadingHTTPServer

    spec = importlib.util.spec_from_file_location("agent_server_r", ROOT / "agent" / "server.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    class Fake:
        name = "fake@0"

        def review(self, warnings: list[dict[str, Any]]) -> dict[str, Any]:
            return {"order": [w["id"] for w in reversed(warnings)]}

        def __call__(self, request: str, files: dict[str, list[str]]) -> dict[str, Any]:
            return {"intent": "unclear"}

    server = ThreadingHTTPServer(("127.0.0.1", 0), mod.make_handler(Fake()))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/review"
        warnings = [
            {"id": "a", "text": "t", "action": "x"},
            {"id": "b", "text": "t", "action": "x"},
        ]
        req = urllib.request.Request(url, data=json.dumps({"warnings": warnings}).encode())
        with urllib.request.urlopen(req, timeout=5) as resp:
            out = json.loads(resp.read())
        assert out == {"review": {"order": ["b", "a"]}, "model": "fake@0"}
        bad = urllib.request.Request(url, data=json.dumps({"warnings": "x"}).encode())
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(bad, timeout=5)
        assert e.value.code == 400
    finally:
        server.shutdown()


@pytest.mark.parametrize("answer", [{}, {"order": []}, {"texts": {}}])
def test_an_answer_that_changes_nothing_is_not_labelled_assistant(
    make_client: Callable[..., TestClient], answer: dict[str, Any]
) -> None:
    """The agent server answers {} when it can't parse the model: no 'assistant' label then."""
    c, _ = _with(make_client, answer)
    out = c.post("/v1/plan-review", json={**SEVERAL, "phrase": True}).json()
    assert out["phrasing"] == "deterministic"
    assert out["phrasing_rejected_because"] == []


def test_a_non_object_answer_is_malformed(make_client: Callable[..., TestClient]) -> None:
    c, _ = _with(make_client, ["not", "an", "object"])  # type: ignore[arg-type]
    out = c.post("/v1/plan-review", json={**SEVERAL, "phrase": True}).json()
    assert out["phrasing"] == "deterministic"
    assert out["phrasing_rejected_because"] == ["malformed"]
