"""Golden check of the assistant's deterministic safety code: `agent_tools.resolve` (the gate that
turns the model's extraction into one tool call, incl. every refusal), `agent_tools.validate`,
`agent_review.review` (the skeptical reviewer) and the two rewording checks.

A fixed corpus is generated from the A8 held-out case contexts (synthetic, committed under
agent/eval/) and a seeded generator. Outputs are hashed per case / per family; the golden file
holds hashes only. A refactor must keep every hash. A deliberate rule change regenerates it:

    UPDATE_AGENT_GOLDEN=1 uv run pytest tests/w1_g_api/test_agent_golden.py
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import random
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import textstyle_api.agent_alternatives as agent_alternatives
import textstyle_api.agent_review as agent_review
import textstyle_api.agent_tools as agent_tools

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "tests" / "fixtures" / "synthetic_only" / "agent_golden.json"
INTENTS: list[Any] = ["compare", "list", "alias", "refuse", "other", None, "", 3]
SCOPES = [None, "population_search", "out_of_scope", "in_scope"]
REASONS = [None, "population_search", "out_of_scope", "ranking"]


def _digest(items: Iterator[Any]) -> str:
    h = hashlib.sha256()
    for x in items:
        h.update(json.dumps(x, sort_keys=True, default=str).encode())
    return h.hexdigest()


def _cases() -> list[dict[str, Any]]:
    files = sorted((ROOT / "agent" / "eval").glob("a8*_heldout.jsonl"))
    return [json.loads(line) for f in files for line in f.read_text().splitlines() if line.strip()]


def _extractions(rng: random.Random, files: dict[str, list[str]]) -> Iterator[dict[str, Any]]:
    accounts = [a for accs in files.values() for a in accs]
    names = [
        v
        for a in accounts
        for v in (a, a.lower(), a.upper(), a.split("@")[0], a[:-1], a.replace(" ", "_"))
    ]
    names += ["", "Someone Else", *files]
    for _ in range(20):
        ex: dict[str, Any] = {}
        for key, pool in (("intent", INTENTS), ("scope", SCOPES), ("refuse_reason", REASONS)):
            if rng.random() < 0.8:
                ex[key] = rng.choice(pool)
        if rng.random() < 0.8:
            ex["names"] = rng.sample(names, min(rng.randint(0, 4), len(names)))
        for side in ("known", "questioned"):
            if rng.random() < 0.7:
                ex[side] = rng.choice([*names, None])
            if rng.random() < 0.4:
                ex[side + "_file"] = rng.choice([*files, None, "nope.txt"])
        if rng.random() < 0.5:
            pool = [*files, "missing.json"]
            ex["files"] = rng.sample(pool, rng.randint(0, min(3, len(pool))))
        yield ex


def resolve_hashes() -> dict[str, str]:
    """One hash per A8 case: resolve over 20 extractions x 2 wordings, plus validate."""
    rng = random.Random(20261208)
    out: dict[str, str] = {}
    for c in _cases():
        files = {f: list(v["accounts"]) for f, v in c["context"]["files"].items()}
        results: list[Any] = []
        for ex in _extractions(rng, files):
            for req in (c["request"], "who wrote it, " + c["request"] + " or someone else?"):
                call = agent_tools.resolve(json.loads(json.dumps(ex)), req, files)
                results.append(call)
                results.append(agent_tools.validate(call, files))
        assert c["id"] not in out, f"duplicate A8 case id {c['id']}"
        out[c["id"]] = _digest(iter(results))
    return out


def _review_side(rng: random.Random, names: list[str]) -> dict[str, Any]:
    def day() -> dt.date | None:
        if rng.random() < 0.15:
            return None
        return dt.date(2018, 1, 1) + dt.timedelta(days=rng.randint(0, 2900))

    first, last = day(), day()
    if first and last and first > last:
        first, last = last, first
    regs = [
        "irc",
        "sms",
        "email",
        "forum",
        "essay",
        "wiki_article",
        "wiki_talk",
        "other",
        "unknown",
    ]
    reasons = rng.sample(["quote", "forward", "bot", "system"], rng.randint(0, 3))
    return {
        "file_id": f"E{rng.randint(1, 3)}",
        "file_name": "f.txt",
        "account": rng.choice(names),
        "n_messages": rng.choice([0, 3, 5, 8, 10, 12, 19, 25, 40, 200]),
        "first_message_date": first,
        "last_message_date": last,
        "writing_register": rng.choice(regs),
        "register_checked": rng.random() < 0.6,
        "file_n_messages": rng.choice([None, 0, 10, 50, 400]),
        "file_excluded": {k: rng.choice([0, 3, 20, 80, 500]) for k in reasons},
        "file_accounts": rng.sample(names, rng.randint(0, len(names))),
    }


def review_hash() -> str:
    rng = random.Random(1208)
    names = [
        "Ana Vale",
        "ana.vale",
        "bob",
        "user1",
        "user2",
        "user3",
        "user12",
        "admin",
        "info@corp.example",
        "noreply@x.example",
        "bot_7",
        "team",
        "Kofi Osei",
        "k_osei",
        "x",
        "support",
        "family chat",
        "Dee",
        "M",
    ]
    results: list[Any] = []
    for _ in range(4000):
        k, q = _review_side(rng, names), _review_side(rng, names)
        refs = [{"file_id": s["file_id"], "account": s["account"]} for s in (k, q)]
        refs += [
            {"file_id": f"E{rng.randint(1, 3)}", "account": rng.choice(names)} for _ in range(3)
        ]
        bases = [None, "account_names", "case_documents", "examiner_knowledge", "other"]
        links = [
            {"a": rng.choice(refs), "b": rng.choice(refs), "basis": rng.choice(bases)}
            for _ in range(rng.randint(0, 4))
        ]
        body = agent_review.PlanReviewRequest.model_validate(
            {
                "known": k,
                "questioned": q,
                "links": links,
                "min_known": rng.choice([None, 10, 20]),
                "min_questioned": rng.choice([None, 5, 10]),
            }
        )
        results.append([w.model_dump() for w in agent_review.review(body)])
    return _digest(iter(results))


_PHRASES = [
    "in E2, crew.json, 41 messages",
    "in E3",
    "crew.json",
    "likely the same person",
    "wrote it",
    "a match",
    "about 41 messages",
    "12",
    "E7",
    "probably",
    "",
    " ",
    "line\nbreak",
    "x" * 250,
    "x" * 450,
    "messages",
    "the best option",
    "sent.mbox has 9",
    "Consider the dates",
    "you should check",
    "Check the dates in E1.",
]


def _answer(rng: random.Random, ids: list[str]) -> Any:
    a: dict[str, Any] = {}
    if rng.random() < 0.8:
        pool: list[Any] = [*ids, "zz", 3]
        a["order"] = rng.sample(pool, rng.randint(0, len(pool)))
    if rng.random() < 0.9:
        a["texts"] = {
            rng.choice([*ids, "zz"]): " ".join(rng.sample(_PHRASES, rng.randint(1, 3)))
            for _ in range(rng.randint(0, 4))
        }
    return a if rng.random() < 0.97 else rng.choice([None, [], "x"])


def phrasing_hash() -> str:
    rng = random.Random(4242)
    results: list[Any] = []
    lines = [
        "in E2, crew.json, 41 messages",
        "in E3, sent.mbox, 12 messages",
        "in E1, tips.txt, 9 messages",
    ]
    for _ in range(3000):
        opts = []
        for i in "abc"[: rng.randint(1, 3)]:
            t = rng.choice(lines)
            parts = [x.strip() for x in t.replace("in ", "").replace(" messages", "").split(",")]
            keep = rng.sample(parts, rng.randint(0, 2))
            opts.append(agent_alternatives.AlternativeLine(id=i, text=t, keep=keep))
        got, codes = agent_alternatives.apply_alternatives_phrasing(
            opts, _answer(rng, [o.id for o in opts])
        )
        results.append(([x.model_dump() for x in got], codes))
    body = agent_review.PlanReviewRequest.model_validate(
        {
            "known": {
                "file_id": "E1",
                "file_name": "a.txt",
                "account": "user1",
                "n_messages": 12,
                "writing_register": "irc",
                "register_checked": False,
                "first_message_date": "2019-01-01",
                "last_message_date": "2019-05-01",
                "file_accounts": ["user2", "user3"],
            },
            "questioned": {
                "file_id": "E1",
                "file_name": "a.txt",
                "account": "admin",
                "n_messages": 6,
                "writing_register": "sms",
                "register_checked": True,
                "first_message_date": "2023-01-01",
                "last_message_date": "2023-06-01",
            },
            "min_known": 10,
            "min_questioned": 5,
        }
    )
    warnings = agent_review.review(body)
    for _ in range(3000):
        sub = warnings[: rng.randint(1, len(warnings))]
        ans = _answer(rng, [w.id for w in sub])
        if isinstance(ans, dict):  # the route rejects anything else before apply_phrasing
            got_w, codes = agent_review.apply_phrasing(sub, ans)
            results.append(([w.model_dump() for w in got_w], codes))
    return _digest(iter(results))


def current() -> dict[str, Any]:
    return {"resolve": resolve_hashes(), "review": review_hash(), "phrasing": phrasing_hash()}


def test_agent_safety_code_matches_golden() -> None:
    now = current()
    if os.environ.get("UPDATE_AGENT_GOLDEN") == "1":
        GOLDEN.write_text(json.dumps(now, indent=1, sort_keys=True) + "\n")
        pytest.skip("golden file regenerated")
    golden = json.loads(GOLDEN.read_text())
    changed = sorted(k for k, v in now["resolve"].items() if golden["resolve"].get(k) != v)
    assert not changed, f"resolve/validate output changed for A8 cases: {changed[:20]}"
    assert now["resolve"].keys() == golden["resolve"].keys(), "the A8 case list changed"
    assert now["review"] == golden["review"], "review() output changed"
    assert now["phrasing"] == golden["phrasing"], "a rewording check's output changed"
