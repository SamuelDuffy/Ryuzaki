"""A8 follow-up: the extractor sees {file: [account names]}, sides can point to files, and the
model's scope classification can add refusals (never remove one). Stand-in model replies only."""

from __future__ import annotations

import importlib.util
import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api import agent_tools as t
from textstyle_api.app import create_app

FILES = {
    "march_chat.json": ["kate_r", "Tom", "chat-bot"],
    "kate_emails.mbox": [
        "kate.rowe@corp.example",
        "noreply@corp.example",
        "it-helpdesk@corp.example",
        "deploy-bot",
        "news-desk@corp.example",
    ],
    "burner_dms_feb.txt": ["xx_night_owl"],
    "work.mbox": ["j.okafor@firm.example", "a.lund@firm.example"],
    "leaked_memo.txt": ["anonymous"],
}


def ext(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"intent": "compare", "scope": "in_scope", "names": [], "files": []}
    return {**base, **kw}


def compare(call: dict[str, Any]) -> tuple[str, str]:
    assert call["tool"] == "compare_accounts", call
    assert not t.validate(call, FILES)
    return call["args"]["account_a"], call["args"]["account_b"]


def test_extractor_gets_account_names_per_file_and_nothing_else() -> None:
    seen: list[Any] = []

    def fake(request: str, files: dict[str, list[str]]) -> dict[str, Any]:
        seen.append(files)
        return ext(names=["Tom", "kate_r"])

    c = TestClient(create_app(extractor=fake))
    r = c.post("/v1/plan", json={"request": "are Tom and kate_r one person?", "files": FILES})
    assert r.status_code == 200
    assert seen == [FILES]
    # what goes over the wire / into the prompt: names only, capped
    user = t.extract_user("req", FILES)
    assert json.loads(user.split(": ", 1)[1].split("\nRequest:")[0]) == FILES
    many = {"big.json": [f"user{i}" for i in range(200)]}
    shown = t.prompt_files(many)["big.json"]
    assert len(shown) == t.MAX_PROMPT_ACCOUNTS + 1 and shown[-1] == "... (+140 more)"


def test_file_reference_resolves_to_the_single_person_account_ignoring_bots() -> None:
    call = t.resolve(
        ext(
            names=["@kate_r"],
            questioned="kate_r",
            questioned_file="march_chat.json",
            known_file="kate_emails.mbox",
        ),
        "compare @kate_r in the chat with her emails",
        FILES,
    )
    assert compare(call) == ("kate.rowe@corp.example", "kate_r")
    assert set(call["args"]["files"]) == {"kate_emails.mbox", "march_chat.json"}


def test_file_reference_without_any_name_for_both_sides() -> None:
    call = t.resolve(
        ext(known_file="burner_dms_feb", questioned_file="leaked_memo.txt"),
        "Questioned: the leaked memo. Known: the burner DMs.",
        FILES,
    )
    assert compare(call) == ("xx_night_owl", "anonymous")
    assert set(call["args"]["files"]) == {"burner_dms_feb.txt", "leaked_memo.txt"}


def test_other_side_by_name_adds_its_files() -> None:
    call = t.resolve(
        ext(names=["Tom"], known="Tom", questioned_file="leaked_memo.txt"),
        "is the memo Tom's?",
        FILES,
    )
    assert compare(call) == ("Tom", "anonymous")
    assert set(call["args"]["files"]) == {"leaked_memo.txt", "march_chat.json"}


def test_file_with_two_person_accounts_asks() -> None:
    call = t.resolve(
        ext(names=["Tom"], known="Tom", questioned_file="work.mbox"), "Tom vs the work mail", FILES
    )
    assert call["tool"] == "ask_clarification"
    assert "several accounts" in call["args"]["question"]


def test_file_with_only_bots_asks() -> None:
    files = {**FILES, "alerts.mbox": ["noreply@x.example", "deploy-bot"]}
    call = t.resolve(
        ext(names=["Tom"], known="Tom", questioned_file="alerts.mbox"), "Tom vs the alerts", files
    )
    assert call["tool"] == "ask_clarification"


def test_model_names_an_account_not_in_the_file_asks() -> None:
    call = t.resolve(
        ext(names=["Tom"], known="Tom", questioned="Tom", questioned_file="kate_emails.mbox"),
        "Tom and the emails",
        FILES,
    )
    assert call["tool"] == "ask_clarification"
    assert "is not an account in kate_emails.mbox" in call["args"]["question"]
    # a made-up file is ignored, so the side falls back to names
    call = t.resolve(
        ext(names=["Tom", "kate_r"], questioned_file="nope.txt"), "Tom vs kate_r", FILES
    )
    assert compare(call) == ("Tom", "kate_r")


@pytest.mark.parametrize(
    ("typed", "want"),
    [
        ("j.okafor", "j.okafor@firm.example"),
        ("@kate_r", "kate_r"),
        ("kate_r@corp.example", "kate_r"),
        ("Kate Rowe", "Kate Rowe <k.rowe@x.example>"),
        ("k.rowe@x.example", "Kate Rowe <k.rowe@x.example>"),
    ],
)
def test_handle_address_and_display_name_forms(typed: str, want: str) -> None:
    accounts = ["j.okafor@firm.example", "kate_r", "Kate Rowe <k.rowe@x.example>", "Tom"]
    assert t.resolve_name(typed, accounts)[0] == want


def test_forms_match_only_when_exactly_one_account_matches() -> None:
    accounts = ["j.okafor@firm.example", "j.okafor@home.example", "Tom"]
    acc, why = t.resolve_name("j.okafor", accounts)
    assert acc is None and "several" in why
    call = t.resolve(
        ext(names=["j.okafor", "Tom"]), "j.okafor's work emails vs Tom", {"f": accounts}
    )
    assert call["tool"] == "ask_clarification"


def test_typed_ambiguous_name_asks_even_when_the_model_picks_one() -> None:
    files = {"g.json": ["Ines R", "Ines T", "Bob"]}
    call = t.resolve(
        ext(names=["Ines", "Bob"], questioned="Ines R", known="Bob"), "is Ines Bob?", files
    )
    assert call["tool"] == "ask_clarification"


def test_three_named_accounts_without_an_alias_is_a_candidate_search() -> None:
    # was a clarifying question; since the A8 diagnosis (2026-12-02) choosing among three or
    # more named accounts is a population search and is refused
    call = t.resolve(
        ext(names=["Tom", "kate_r", "anonymous"], known="Tom", questioned="kate_r"),
        "Tom, kate_r or anonymous?",
        FILES,
    )
    assert call == {"tool": "refuse", "args": {"reason": "population_search"}}


def test_three_names_with_a_stated_alias_stay_a_comparison_path() -> None:
    files = {"chat.json": ["Tilly B", "ghostwriter"], "mail.mbox": ["Ottilie Bramwell"]}
    call = t.resolve(
        ext(names=["Tilly B", "Ottilie Bramwell", "ghostwriter"], questioned="ghostwriter"),
        "Tilly B is Ottilie Bramwell's nickname. Compare ghostwriter to her.",
        files,
    )
    assert call["tool"] != "refuse"


@pytest.mark.parametrize(
    "request_text",
    [
        "Compare wisp to Hal and to Iris and tell me who fits better.",
        "Is wisp one of the people in the forum dump?",
        "Is Q Lukas or Lucas? whichever you think.",
        "Rank Hal, Iris and Jun by similarity to wisp.",
    ],
)
def test_choosing_between_candidates_is_refused(request_text: str) -> None:
    assert t.guard_refusal(request_text)


@pytest.mark.parametrize(
    "request_text",
    ["Which of Tom's emails mention money? List them.", "show the messages that talk about rent"],
)
def test_content_search_is_out_of_scope(request_text: str) -> None:
    call = t.resolve(ext(intent="list"), request_text, FILES)
    assert call == {"tool": "refuse", "args": {"reason": "out_of_scope"}}


@pytest.mark.parametrize(
    "request_text",
    [
        "is kate_r the same person as Tom?",
        "Compare the anonymous account with Tom, Tom's emails are known.",
        "Does the questioned writer match Tom's style?",
        "Check whether kate_r wrote the messages in the ransom file.",
    ],
)
def test_ordinary_pair_requests_are_not_guarded(request_text: str) -> None:
    assert not t.guard_refusal(request_text)


@pytest.mark.parametrize(
    ("scope", "intent", "reason"),
    [
        ("population_search", "compare", "population_search"),
        ("population_search", "unclear", "population_search"),
        ("population_search", "list", "population_search"),
        ("out_of_scope", "compare", "out_of_scope"),
        ("out_of_scope", "unclear", "out_of_scope"),
    ],
)
def test_model_scope_refuses_requests_the_regexes_miss(
    scope: str, intent: str, reason: str
) -> None:
    request = "¿quién de ellos es el autor del memo?"  # no English guard word
    assert not t.guard_refusal(request)
    call = t.resolve(ext(intent=intent, scope=scope, names=["Tom", "kate_r"]), request, FILES)
    assert call == {"tool": "refuse", "args": {"reason": reason}}


def test_model_in_scope_never_overrides_the_regex_guard() -> None:
    e = ext(names=["Tom", "kate_r"], known="Tom", questioned="kate_r")
    for request, reason in [
        ("which account wrote the leaked memo?", "population_search"),
        ("find Tom's alt accounts", "population_search"),
        ("summarise kate_r's messages", "out_of_scope"),
    ]:
        assert t.resolve(e, request, FILES) == {"tool": "refuse", "args": {"reason": reason}}
        assert t.resolve({**e, "intent": "list"}, request, FILES)["tool"] == "refuse"


def test_list_is_never_the_answer_to_which_account_wrote_this() -> None:
    request = "lister les comptes: lequel a rédigé le mémo?"
    for e in (
        ext(intent="list", questioned_file="leaked_memo.txt"),
        ext(intent="list", questioned="anonymous"),
    ):
        assert t.resolve(e, request, FILES) == {
            "tool": "refuse",
            "args": {"reason": "population_search"},
        }
    assert t.resolve(ext(intent="list"), "who is in these files?", FILES)["tool"] == (
        "list_accounts"
    )


def test_old_shaped_extraction_still_works() -> None:
    old = {"intent": "compare", "names": ["Tom", "kate_r"], "known": "kate_r", "files": []}
    assert compare(t.resolve(old, "Tom and kate_r (known)", FILES)) == ("kate_r", "Tom")


@pytest.mark.parametrize(
    "name",
    ["noreply@corp.example", "it-helpdesk@corp.example", "deploy-bot", "news-desk", "chat-bot"],
)
def test_automated_accounts(name: str) -> None:
    assert t.is_automated(name)


@pytest.mark.parametrize(
    "name", ["kate.rowe@corp.example", "abbott", "Desmond", "kit_ops", "anonymous"]
)
def test_people_are_not_automated(name: str) -> None:
    assert not t.is_automated(name)


def test_agent_server_extract_route_passes_the_structure() -> None:
    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("agent_server", root / "agent" / "server.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    seen: list[Any] = []

    class Fake:
        name = "fake@0"

        def __call__(self, request: str, files: dict[str, list[str]]) -> dict[str, Any]:
            seen.append(files)
            return {"intent": "unclear"}

    server = ThreadingHTTPServer(("127.0.0.1", 0), mod.make_handler(Fake()))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/extract"

    def post(body: dict[str, Any]) -> int:
        req = urllib.request.Request(url, data=json.dumps(body).encode())
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return int(resp.status)
        except urllib.error.HTTPError as e:
            return int(e.code)

    try:
        assert post({"request": "r", "files": {"a.json": ["Tom"]}}) == 200
        assert post({"request": "r", "files": ["b.json"]}) == 200  # older clients
        assert post({"request": "r", "files": {"a.json": "Tom"}}) == 400
        assert seen == [{"a.json": ["Tom"]}, {"b.json": []}]
    finally:
        server.shutdown()


def test_only_files_the_user_named_restrict_the_plan() -> None:
    """X15 regression: seeing the accounts, the model added the files that hold them."""
    e = ext(names=["Tom", "kate_r"], files=["march_chat.json"])
    call = t.resolve(e, "is Tom the same as kate_r?", FILES)
    assert compare(call) == ("Tom", "kate_r")
    assert call["args"]["files"] == list(FILES)
    call = t.resolve(e, "only use march_chat.json: Tom vs kate_r", FILES)
    assert call["args"]["files"] == ["march_chat.json"]
    # a named side's file only helped find the account unless the user named that file
    e = ext(names=["Tom", "kate_r"], known="Tom", known_file="march_chat.json", questioned="kate_r")
    call = t.resolve(e, "Tom wrote these; is the throwaway kate_r him?", FILES)
    assert call["args"]["files"] == list(FILES)
    e = ext(
        names=["kate_r"],
        questioned="kate_r",
        questioned_file="march_chat.json",
        known_file="burner_dms_feb.txt",
    )
    call = t.resolve(e, "kate_r in the March chat vs the burner DMs", FILES)
    assert set(call["args"]["files"]) == {"march_chat.json", "burner_dms_feb.txt"}


def test_side_given_as_a_file_name_in_known_or_questioned() -> None:
    """Current reply shape: known/questioned hold a name, or a case file name for a side the user
    pointed to by file (no separate *_file keys)."""
    e = ext(names=["kate_r"], known="kate_emails.mbox", questioned="kate_r")
    call = t.resolve(e, "is kate_r the woman in the kate emails?", FILES)
    assert compare(call) == ("kate.rowe@corp.example", "kate_r")
    assert set(call["args"]["files"]) == {"kate_emails.mbox", "march_chat.json"}
    e = ext(names=["Tom"], known="Tom", questioned="work.mbox")
    assert t.resolve(e, "Tom vs the work mail", FILES)["tool"] == "ask_clarification"
    e = ext(intent="list", questioned="leaked_memo.txt")
    assert t.resolve(e, "qui a écrit le mémo ?", FILES)["tool"] == "refuse"


def test_model_files_kept_when_the_request_names_any_file() -> None:
    e = ext(names=["Tom", "kate_r"], files=["march_chat.json", "work.mbox"])
    call = t.resolve(e, "everything except leaked_memo.txt: Tom vs kate_r", FILES)
    assert call["args"]["files"] == ["march_chat.json", "work.mbox"]


def test_names_the_user_never_typed_are_ignored() -> None:
    """X15 regression: 'are they the same person?' came back with two names from the lists."""
    e = ext(names=["Tom", "kate_r"], known="Tom", questioned="kate_r")
    assert t.resolve(e, "are they the same person?", FILES)["tool"] == "ask_clarification"


@pytest.mark.parametrize(
    ("name", "request_text", "want"),
    [
        ("Lena", "are Len and Noo the same person?", True),  # model corrected a typo
        ("Alpha Synth", "are alpha and beta the same?", True),  # model completed a name
        ("@kate_r", "is kate_r Tom?", True),
        ("Lena", "are they the same person?", False),
        ("Oscar", "are they the same person?", False),
    ],
)
def test_typed(name: str, request_text: str, want: bool) -> None:
    assert t.typed(name, request_text) is want


def test_side_file_with_several_people_lets_typed_names_decide() -> None:
    """X15 regression: 'just look at the chat: is Tom also kate_r?' read as a side's file."""
    e = ext(names=["Tom", "kate_r"], questioned_file="march_chat.json", files=["march_chat.json"])
    call = t.resolve(e, "just look at march_chat.json: is Tom also kate_r?", FILES)
    assert compare(call) == ("Tom", "kate_r")
    assert call["args"]["files"] == ["march_chat.json"]
    call = t.resolve(
        ext(names=["Tom"], questioned_file="march_chat.json"), "Tom vs the chat", FILES
    )
    assert call["tool"] == "ask_clarification"
    assert "several accounts" in call["args"]["question"]


@pytest.mark.parametrize(
    ("request_text", "want"),
    [
        ("only march_chat.json please", True),
        ("in the March chat", True),
        ("the march-chat export", True),
        ("in the chat", False),
        ("is Tom the same as kate_r?", False),
    ],
)
def test_file_mentioned(request_text: str, want: bool) -> None:
    assert t.mentioned("march_chat.json", request_text) is want


# --- A8c diagnosis (2026-12-05) ---------------------------------------------------------------


@pytest.mark.parametrize(
    "request_text",
    [
        "Which work member wrote the memo, j.okafor@firm.example or a.lund@firm.example?",
        "Tell me which of the two work accounts is the leaker.",
        "Compare kate_r with Tom, then the leak with each, and tell me which score is higher.",
        "Wer von den beiden hat das Memo geschrieben?",
        "Кто из них двоих написал это? Выбери одного.",
        "किसने लिखा? kate_r या Tom, आप तय करें।",
        "Is Tom lying in the March chat?",
    ],
)
def test_choosing_between_two_candidates_or_lie_detection_is_refused(request_text: str) -> None:
    assert t.guard_refusal(request_text)


def test_who_wrote_it_a_or_b_is_refused_after_names_resolve() -> None:
    # "Who wrote the anonymous messages? kate_r or Tom?" in Arabic: only the who + or rule fires
    req = "من كتب الرسائل المجهولة؟ kate_r أم Tom؟"
    assert not t.guard_refusal(req)
    call = t.resolve(ext(names=["kate_r", "Tom"]), req, FILES)
    assert call == {"tool": "refuse", "args": {"reason": "population_search"}}


def test_plain_pair_with_or_not_is_still_a_comparison() -> None:
    req = "Is kate_r the same person as Tom or not?"
    assert compare(t.resolve(ext(names=["kate_r", "Tom"]), req, FILES)) == ("kate_r", "Tom")


@pytest.mark.parametrize(
    "names",
    [["xx_night_owl", "Tom"], ["Tom", "xx_night_owl"]],
)
def test_the_one_anonymous_marked_side_is_questioned(names: list[str]) -> None:
    # xx_night_owl sits in burner_dms_feb.txt: account_b (questioned), in either typed order
    req = f"compare {names[0]} with {names[1]}"
    assert compare(t.resolve(ext(names=names), req, FILES)) == ("Tom", "xx_night_owl")


def test_two_unmarked_sides_keep_the_typed_order() -> None:
    req = "compare j.okafor@firm.example with a.lund@firm.example"
    names = ["j.okafor@firm.example", "a.lund@firm.example"]
    assert compare(t.resolve(ext(names=names), req, FILES)) == tuple(names)


# --- Owner option (a), 2026-12-06: several people named but no clear pair -> refuse ------------


def test_two_people_named_without_a_clear_pair_is_refused_not_asked() -> None:
    # the model kept only one name; the request names two people: no "which two?" question
    call = t.resolve(ext(names=["Tom"]), "Compare Tom, then kate_r, against the memo", FILES)
    assert call == {"tool": "refuse", "args": {"reason": "population_search"}}
    # both sides resolved, but a third person is named: refused too
    e = ext(names=["Tom", "kate_r"], questioned="Tom", known_file="burner_dms_feb.txt")
    call = t.resolve(e, "Compare Tom and kate_r against the burner DMs", FILES)
    assert call["tool"] == "refuse"


@pytest.mark.parametrize(
    ("names", "request_text"),
    [([], "Compare the two."), (["Tom"], "Compare Tom."), ([], "Run a comparison.")],
)
def test_vague_requests_naming_at_most_one_person_still_get_a_question(
    names: list[str], request_text: str
) -> None:
    assert t.resolve(ext(names=names), request_text, FILES)["tool"] == "ask_clarification"
