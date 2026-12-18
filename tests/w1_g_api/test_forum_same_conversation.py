"""Forum route: known and questioned writing from the same conversation is not validated for
SUPPORTS (owner decision 2026-12-14, docs/notes/forum-same-conversation.md). Synthetic text only;
the cited rates are read from the committed re-check artifact, never typed here."""

from __future__ import annotations

import copy
import json
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any

from textstyle_api.conversations import (
    FORUM_RECHECK_ANALYSES,
    WHOLE_EXHIBIT,
    ConversationFacts,
    SideConversations,
    facts_for,
    forum_evidence,
)
from textstyle_api.scoring_wiring import LuarPipeline
from textstyle_core.ingest import ParseResult, RawMessage

from .test_i1_conditions import T0, _msgs, _pipe
from .test_scoring_wiring import _forum, _irc

ROOT = Path(__file__).resolve().parents[2]
DEPLOYED = ROOT / FORUM_RECHECK_ANALYSES[0] / "report.json"


def _deployed() -> dict[str, Any]:
    body: dict[str, Any] = json.loads(DEPLOYED.read_text())
    return body


def _parsed(source_id: str, rows: Sequence[tuple[str, str | None]]) -> ParseResult:
    """(speaker, conversation id) rows with synthetic forum text."""
    msgs = tuple(
        RawMessage(index=i, speaker=s, text=_forum(i), conversation_id=c)
        for i, (s, c) in enumerate(rows)
    )
    return ParseResult(source_id, "json_chat", msgs)


def _facts(
    known: set[tuple[str, str]], questioned: set[tuple[str, str]], without: int = 0
) -> ConversationFacts:
    return ConversationFacts(
        SideConversations(frozenset(known), 20, 0),
        SideConversations(frozenset(questioned), 8, without),
    )


SHARED = _facts({("e1", "t1")}, {("e1", "t1"), ("e1", "t2")})
SEPARATE = _facts({("e1", "t1")}, {("e1", "t2")})
MISSING = _facts({("e1", "t1")}, {("e1", "t2")}, without=3)


def _run(pipe: LuarPipeline, conv: ConversationFacts | None, irc: bool = False) -> Any:
    """20 known and 12 questioned messages, dated 3 days apart (a validated time gap)."""
    f = _irc if irc else _forum
    a, qa = _msgs([f(i) for i in range(20)], "A", T0)
    b, qb = _msgs([f(i + 100) for i in range(12)], "B", T0 + timedelta(days=3))
    return pipe(a, qa, b, qb, conversation=conv)


def _cond(rep: Any) -> dict[str, Any] | None:
    for c in rep.eligibility.conditions:
        if c.condition == "conversation":
            return dict(c.model_dump())
    return None


# --- what the parse metadata establishes ------------------------------------------------------


def test_status_from_parse_metadata() -> None:
    data = b"exhibit one"
    p = _parsed("file_a", [("A", "t1")] * 6 + [("B", "t1")] * 6 + [("C", "t2")] * 6)
    assert facts_for([(p, "A", data)], [(p, "B", data)]).status() == ("shared", 1)
    assert facts_for([(p, "A", data)], [(p, "C", data)]).status() == ("separate", 0)
    # The same native id in another exhibit is not merged by label, but not separate either.
    other = _parsed("file_b", [("C", "t1")] * 6)
    assert facts_for([(p, "A", data)], [(other, "C", b"exhibit two")]).status() == (
        "ids_repeat_across_exhibits",
        0,
    )
    # No conversation id on a side: separation cannot be established.
    bare = _parsed("file_b", [("C", None)] * 6)
    f = facts_for([(p, "A", data)], [(bare, "C", b"exhibit two")])
    assert f.status() == ("ids_missing", 0)
    assert (f.questioned.n_messages, f.questioned.n_without) == (6, 6)


def test_whole_file_conversation_is_the_exhibit_not_the_upload_slot() -> None:
    """txt_chat / WhatsApp give conversation_id = source_id: the same bytes uploaded as file_a
    and file_b are one exhibit, so one conversation; different files are different ones."""
    data = b"one chat export"
    pa = _parsed("file_a", [("A", "file_a")] * 6 + [("B", "file_a")] * 6)
    pb = _parsed("file_b", [("A", "file_b")] * 6 + [("B", "file_b")] * 6)
    f = facts_for([(pa, "A", data)], [(pb, "B", data)])
    assert f.status() == ("shared", 1)
    assert {c for _, c in f.known.keys} == {WHOLE_EXHIBIT}
    assert facts_for([(pa, "A", data)], [(pb, "B", b"another export")]).status() == ("separate", 0)


def test_pooled_accounts_count_toward_their_side() -> None:
    p1 = _parsed("f1", [("A", "t1")] * 6)
    p2 = _parsed("f2", [("A2", "t9")] * 6 + [("B", "t9")] * 6)
    f = facts_for([(p1, "A", b"1"), (p2, "A2", b"2")], [(p2, "B", b"2")])
    assert f.status() == ("shared", 1)


def test_evidence_is_copied_from_the_committed_artifact() -> None:
    r = _deployed()
    ev = forum_evidence(r["profile_bundle_sha256"])
    assert ev is not None and ev["source"] == f"{FORUM_RECHECK_ANALYSES[0]}/report.json"
    for cell, c in zip(ev["cells"], r["conditions"], strict=True):
        neg = c["different_author"]["negative_same_conversation"]
        assert cell["false_supports"] == neg["supports"]
        assert cell["n_authors"] == neg["n_authors"]
        assert f"{cell['known']}x{cell['questioned']}" == c["condition"]
    assert forum_evidence("0" * 64) is None
    assert forum_evidence(None) is None


# --- the forum route --------------------------------------------------------------------------


def test_same_conversation_withholds_supports_and_keeps_the_lr() -> None:
    r = _deployed()
    pipe = _pipe(value=0.95)
    pipe = LuarPipeline(pipe.bundle, pipe.scorer, "test-profile", r["profile_bundle_sha256"])
    free = _run(pipe, SEPARATE)
    assert free.decision == "SUPPORTS"
    rep = _run(pipe, SHARED)
    assert rep.decision == "INCONCLUSIVE"
    assert rep.abstention_reason == "same_conversation_not_validated"
    assert rep.log10_likelihood_ratio == free.log10_likelihood_ratio
    c = _cond(rep)
    assert c is not None
    assert (c["state"], c["reason"], c["withholds"]) == (
        "outside_validated_scope",
        "same_conversation",
        ["SUPPORTS"],
    )
    assert c["source"] == f"{FORUM_RECHECK_ANALYSES[0]}/report.json"
    # 20 known, 12 questioned (scored within the 25/25 range): the 10 x 10 re-check cell.
    cell = next(x for x in r["conditions"] if x["condition"] == "10x10")
    neg = cell["different_author"]["negative_same_conversation"]
    assert c["false_supports"]["rate"] == neg["supports"]
    assert c["false_supports"]["n_authors"] == neg["n_authors"]
    assert any(n == f"Not validated for this condition: {c['detail']}" for n in rep.limitations)


def test_same_conversation_keeps_inconsistent() -> None:
    rep = _run(_pipe(value=0.0), SHARED)
    assert rep.decision == "INCONSISTENT"
    c = _cond(rep)
    assert c is not None and c["state"] == "outside_validated_scope"


def test_different_conversations_are_unaffected() -> None:
    rep = _run(_pipe(value=0.95), SEPARATE)
    assert rep.decision == "SUPPORTS"
    c = _cond(rep)
    assert c is not None and (c["state"], c["withholds"]) == ("validated", [])


def test_no_conversation_metadata_is_unknown_and_withheld() -> None:
    for conv in (MISSING, None):
        rep = _run(_pipe(value=0.95), conv)
        assert rep.decision == "INCONCLUSIVE"
        assert rep.abstention_reason == "conversation_separation_unknown"
        assert rep.log10_likelihood_ratio is not None
        c = _cond(rep)
        assert c is not None
        assert (c["state"], c["reason"], c["withholds"]) == (
            "unknown_case_conditions",
            "conversation_ids_missing",
            ["SUPPORTS"],
        )
        assert "could not be checked" in c["detail"]


def test_unmeasured_profile_still_withholds_without_rates() -> None:
    rep = _run(_pipe(value=0.95), SHARED)  # no bundle hash: not measured by the re-check
    c = _cond(rep)
    assert c is not None and c["false_supports"] is None and c["source"] is None
    assert rep.decision == "INCONCLUSIVE"


def test_non_forum_route_is_unaffected() -> None:
    pipe = _pipe(value=0.95)
    b = copy.copy(pipe.bundle)
    b["policies"] = {"irc": b["policies"]["forum"]}
    irc = LuarPipeline(b, pipe.scorer, "test-profile")
    for conv in (SHARED, None):
        rep = _run(irc, conv, irc=True)
        assert rep.decision == "SUPPORTS"
        assert _cond(rep) is None


# --- through the API --------------------------------------------------------------------------


def test_direct_comparison_reads_conversations_from_the_exhibits(make_client: Any) -> None:
    from textstyle_api.scoring import MockScorer, ModelProfile

    real = ModelProfile(
        "real", "test-profile", False, "synthetic", MockScorer(), pipeline=_pipe(value=0.95)
    )
    c = make_client(profiles={"real": real})

    def export(q_thread: str | None) -> bytes:
        rows: list[dict[str, str | None]] = [
            {"speaker": "Ana", "content": _forum(i), "conversation_id": "t1"} for i in range(20)
        ]
        rows += [
            {"speaker": "Cy", "content": _forum(i + 100), "conversation_id": q_thread}
            for i in range(12)
        ]
        return json.dumps(rows).encode()

    def run(q_thread: str | None) -> dict[str, Any]:
        data = export(q_thread)
        files = {
            "file_a": ("a.json", data, "application/json"),
            "file_b": ("b.json", data, "application/json"),
        }
        form = {"speaker_a": "Ana", "speaker_b": "Cy", "model_profile": "real"}
        r = c.post("/v1/comparisons", files=files, data=form | {"writing_register": "forum"})
        assert r.status_code == 201, r.text
        body: dict[str, Any] = c.get(f"/v1/comparisons/{r.json()['job_id']}/report").json()
        report: dict[str, Any] = body["report"]
        return report

    def cond(rep: dict[str, Any]) -> dict[str, Any]:
        return next(x for x in rep["eligibility"]["conditions"] if x["condition"] == "conversation")

    shared = run("t1")
    assert shared["abstention_reason"] == "same_conversation_not_validated"
    assert shared["log10_likelihood_ratio"] is not None
    assert cond(shared)["state"] == "outside_validated_scope"
    separate = run("t2")
    assert separate["decision"] == "SUPPORTS"
    assert cond(separate)["state"] == "validated"
    missing = run(None)
    assert missing["abstention_reason"] == "conversation_separation_unknown"
    assert cond(missing)["state"] == "unknown_case_conditions"
