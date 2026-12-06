"""Fixes from the diagnosis of the real-model trial (docs/notes/agent-real-model-trial.md).

Each test feeds a stand-in model reply in the shape that failed (or could have failed) and checks
that harmless format variation is now read, while every safety check still rejects what it
rejected before. No model is loaded; all inputs are synthetic.
"""

from __future__ import annotations

import csv
import importlib.util
import io
import json
from datetime import date
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.agent_describe import BANNED, FileFacts, check_sentence, clean_sentence
from textstyle_api.agent_mapping import check_reason, propose, read_proposal, reason_problem
from textstyle_api.agent_tools import parse
from textstyle_api.app import create_app
from textstyle_api.field_mapping import FileStructureResponse, file_structure

ROOT = Path(__file__).resolve().parents[2]


def _server() -> ModuleType:
    spec = importlib.util.spec_from_file_location("agent_server", ROOT / "agent" / "server.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _csv_flat() -> FileStructureResponse:
    """The trial's csv_flat layout: author, message, timestamp (synthetic values)."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["author", "message", "timestamp"])
    names = ["Kalo Mira", "Tenra Vosu", "Pelno Bazu", "Fegor Drino", "Suka Lomi"]
    for i in range(60):
        words = " ".join(["kalo", "mi", "tenra", "vosu", "pel"][: 2 + i % 4] * (1 + i % 3))
        w.writerow([names[i % 5], f"{words} {i}.", f"2024-03-01T{i % 24:02d}:{i % 60:02d}:00"])
    return file_structure(buf.getvalue().encode(), max_bytes=10**6)


GOOD = {
    "speaker": {"field": "author", "reason": "Short repeated text, fill rate 1.0."},
    "text": {"field": "message", "reason": "Longest varied text, fill rate 1.0."},
    "timestamp": {"field": "timestamp", "reason": "Holds ISO times."},
    "conversation_id": None,
}


# ---------------------------------------------------------------- A4: reading the reply


@pytest.mark.parametrize(
    "reply",
    [
        # Prose before the object that itself contains braces: the old first-"{"-to-last-"}"
        # span was not JSON, the server returned {} and the API reported `missing_role`.
        "The fields are {author, message, timestamp}. Mapping:\n" + json.dumps(GOOD),
        # A second object (or prose with braces) after the answer.
        json.dumps(GOOD) + '\nNote: "conversation_id" is {} because there is no thread field.',
        # A code fence (worked before; kept working).
        "```json\n" + json.dumps(GOOD, indent=2) + "\n```",
    ],
)
def test_server_reads_a_mapping_wrapped_in_prose_with_braces(reply: str) -> None:
    mod = _server()
    ext = object.__new__(mod.Extractor)
    ext._chat = lambda system, user, max_tokens: reply
    raw = ext.map_fields({"fields": []})
    assert raw == GOOD
    res = propose(_csv_flat(), lambda s: raw)
    assert (res.source, res.assistant, res.rejected_because) == ("assistant", "used", [])


def test_parse_still_refuses_a_reply_without_a_complete_object() -> None:
    for bad in ["no json here", '{"speaker": {"field": "author"', "} backwards {"]:
        with pytest.raises(ValueError):
            parse(bad)


@pytest.mark.parametrize(
    "raw",
    [
        # Key casing.
        {
            "Speaker": {"Field": "author", "Reason": "Short repeated text."},
            "TEXT": {"field": "message", "reason": "Longest varied text."},
        },
        # "path" in place of "field" (the structure lists fields under "path").
        {"speaker": {"path": "author"}, "text": {"path": "message"}},
        # The whole answer under one outer key.
        {"mapping": {"speaker": {"field": "author"}, "text": {"field": "message"}}},
    ],
)
def test_harmless_shape_variations_are_read(raw: dict[str, Any]) -> None:
    """Each of these used to lose the speaker and text and fail with `missing_role` only."""
    mapping, _ = read_proposal(raw)
    assert mapping == {"speaker": "author", "text": "message"}
    res = propose(_csv_flat(), lambda s: raw)
    assert res.source == "assistant"
    assert res.mapping is not None
    assert (res.mapping.speaker, res.mapping.text) == ("author", "message")


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        # Field paths are never re-cased or trimmed: a wrong path is still an unknown field.
        ({"speaker": {"field": "Author"}, "text": {"field": "message"}}, "unknown_field"),
        ({"speaker": {"field": "author "}, "text": {"field": "message"}}, "unknown_field"),
        # The same role twice under different casing is not silently resolved.
        (
            {"speaker": "author", "text": {"field": "message"}, "Text": {"field": "timestamp"}},
            "unknown_role",
        ),
        # Roles are still only the four roles.
        ({"author": "author", "text": "message"}, "unknown_role"),
        # Unwrapping happens only for ONE outer key that is not a role.
        ({"mapping": {"speaker": "author", "text": "message"}, "note": "x"}, "unknown_role"),
    ],
)
def test_role_and_field_checks_are_unchanged(raw: dict[str, Any], code: str) -> None:
    res = propose(_csv_flat(), lambda s: raw)
    assert (res.source, res.assistant) == ("heuristic", "rejected")
    assert code in res.rejected_because


# ---------------------------------------------------------------- A4: reasons


@pytest.mark.parametrize(
    ("reason", "code"),
    [
        # The shapes a 7B model writes about fill rates and field names: all still rejected.
        ("100% filled, short repeated values.", "claim_language"),
        ("Fill rate of 100 percent.", "claim_language"),
        ("The author field has short repeated values.", "claim_language"),
        ("Short repeated values indicating account names.", "claim_language"),
        ("Likely the message body.", "claim_language"),
        ("Who wrote each message.", "claim_language"),
        (None, "missing"),
        ("   ", "missing"),
        ("x" * 200, "too_long"),
        ("Short repeated values.\nFill rate 1.0.", "lines"),
    ],
)
def test_reason_problems_are_coded_and_the_word_check_is_not_relaxed(
    reason: object, code: str
) -> None:
    assert reason_problem(reason) == code
    assert not check_reason(reason)


def test_reason_with_only_surrounding_whitespace_is_accepted() -> None:
    """A trailing newline after a good reason used to fail the one-line check."""
    raw = dict(GOOD, speaker={"field": "author", "reason": "Short repeated text.\n"})
    res = propose(_csv_flat(), lambda s: raw)
    assert res.rejected_because == []
    assert res.reasons["speaker"] == "Short repeated text."


def test_map_prompt_examples_pass_the_reason_check_and_do_not_prime_claim_words() -> None:
    """The old prompt defined the speaker as 'the account that wrote the message' and gave no
    example reason; the model's reasons mostly failed the check (9 of 10 proposals)."""
    mod = _server()
    for reason in mod.MAP_EXAMPLE_REASONS.values():
        assert check_reason(reason), reason
        assert reason in mod.MAP_PROMPT
    # Role definitions, output shape and examples (everything before the list of don'ts).
    before_avoid_list = mod.MAP_PROMPT.split("Write rates as decimals")[0]
    assert not BANNED.search(before_avoid_list)
    for word in ("author", "likely", "indicates", "percent sign"):
        assert word in mod.MAP_PROMPT
    # Every word the prompt tells the model to avoid is one the check rejects.
    for word in mod.AVOID_WORDS.split(", "):
        assert BANNED.search(word), word


# ---------------------------------------------------------------- A3: descriptions

FACTS = FileFacts(
    format="Email mailbox",
    kind_of_writing="Email",
    kind_of_writing_checked=True,
    n_accounts=1,
    n_messages=267,
    account_message_counts=[267],
    first_message_date=date(2020, 2, 7),
    last_message_date=date(2021, 6, 8),
)
GOOD_SENTENCE = (
    "Email mailbox with 1 account and 267 messages from 7 February 2020 to 8 June 2021, "
    "kind of writing: Email."
)


@pytest.mark.parametrize(
    "reply",
    [
        "```\n" + GOOD_SENTENCE + "\n```",
        "```text\n" + GOOD_SENTENCE + "\n```",
        "`" + GOOD_SENTENCE + "`",
        "“" + GOOD_SENTENCE + "”",
        '"' + GOOD_SENTENCE + '"\n',
    ],
)
def test_wrapped_sentence_is_unwrapped_then_checked(reply: str) -> None:
    """A fenced sentence used to fail `length_or_lines` and `not_one_sentence`."""
    assert check_sentence(reply.strip(), FACTS)  # failed before
    assert clean_sentence(reply) == GOOD_SENTENCE
    c = TestClient(create_app(describer=lambda facts: reply))
    body = c.post("/v1/describe", json={"facts": FACTS.model_dump(mode="json")}).json()
    assert (body["source"], body["sentence"]) == ("assistant", GOOD_SENTENCE)


@pytest.mark.parametrize(
    ("sentence", "code"),
    [
        # The single-account mailboxes failed `claim_language`: still rejected when fenced.
        ("All 267 messages were written by 1 account in an Email mailbox.", "claim_language"),
        ("An Email mailbox from a single author with 267 messages.", "claim_language"),
        # Undated files failed `number_not_in_facts`: an invented year is still rejected.
        ("Email mailbox with 1 account and 267 messages from 2019.", "number_not_in_facts"),
        # Two sentences, or text after the fence, are still not one sentence.
        ("Email mailbox with 267 messages. It has 1 account.", "not_one_sentence"),
    ],
)
def test_unwrapping_never_relaxes_the_sentence_checks(sentence: str, code: str) -> None:
    facts = (
        FACTS
        if "2019" not in sentence
        else FACTS.model_copy(update={"first_message_date": None, "last_message_date": None})
    )
    assert code in check_sentence(clean_sentence("```\n" + sentence + "\n```"), facts)
    assert code in check_sentence(clean_sentence(sentence), facts)


def test_text_outside_a_fence_is_not_dropped() -> None:
    reply = "```\n" + GOOD_SENTENCE + "\n```\nI hope this helps."
    assert clean_sentence(reply) == reply.strip().strip('`"').strip()
    assert check_sentence(clean_sentence(reply), FACTS)


def test_describe_prompt_names_the_trial_failure_causes() -> None:
    """Prompt guidance for each A3 rejection seen in the trial (the checks are unchanged)."""
    p = _server().DESCRIBE_PROMPT
    assert "under 30 words" in p and "one line" in p  # length_or_lines, not_one_sentence
    assert "do not list the per-account counts" in p  # long sentences, extra numbers
    assert "single" in p and "first_message_date is null" in p  # number_not_in_facts
    assert "author" in p and "written" in p and "Call the people accounts" in p  # claims
