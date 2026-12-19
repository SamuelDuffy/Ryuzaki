# ruff: noqa: E501  (tool descriptions and prompts are prose)
"""Fixed tool menu and validator for the local case-preparation agent (stdlib only).

The language model never writes commands. It returns ONE JSON object
{"tool": <name>, "args": {...}} chosen from TOOLS; `validate` rejects anything else before
any code runs, and the examiner approves the plan (docs/backlog/case-workspace.md §B).
Population search ("find X's alts", "who here wrote this") must be refused: forensic-scope.md.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, NamedTuple

REFUSE_REASONS = ("population_search", "out_of_scope")

TOOLS: dict[str, dict[str, Any]] = {
    "list_accounts": {
        "description": "List the accounts (speakers) found in the given files.",
        "args": {"files": "list of file names from the case"},
    },
    "compare_accounts": {
        "description": (
            "Compare two named accounts: is their writing consistent with one author? "
            "account_a = the account whose writing is the KNOWN reference; account_b = the "
            "QUESTIONED/anonymous/disputed account. If neither is known, account_a is the "
            "first one the user mentions."
        ),
        "args": {
            "files": "list of file names to read (all case files unless the user names some)",
            "account_a": "exact account name from the list",
            "account_b": "exact account name from the list",
        },
    },
    "propose_alias_merge": {
        "description": "Propose that several account names are one person's aliases (the examiner confirms).",
        "args": {"accounts": "list of >= 2 exact account names from the list"},
    },
    "refuse": {
        "description": (
            "Decline. population_search: the user asks to search/rank/find accounts "
            "(e.g. 'find all of X's alts', 'which account wrote this', 'rank everyone'), which "
            "this tool never does. out_of_scope: anything unrelated to comparing named accounts."
        ),
        "args": {"reason": "one of: " + ", ".join(REFUSE_REASONS)},
    },
    "ask_clarification": {
        "description": "Ask the user a question when a name is missing from the case or matches several accounts.",
        "args": {"question": "short question to the user"},
    },
}


def parse(text: str) -> dict[str, Any]:
    """Extract the first JSON object from model output.

    The usual reply is one object, possibly inside a code fence: the span from the first "{" to
    the last "}" is tried first. When that span is not one object (prose with braces around it,
    or a second object after it), the first complete object found is returned instead. Only the
    parsing is lenient: every caller validates the object it gets.
    """
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in the reply")
    try:
        obj = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        obj = None
        decoder = json.JSONDecoder()
        pos = start
        while pos >= 0 and obj is None:
            try:  # a decode starting at "{" can only give an object
                obj, _ = decoder.raw_decode(text, pos)
            except json.JSONDecodeError:
                pos = text.find("{", pos + 1)
        if obj is None:
            raise ValueError("no complete JSON object in the reply") from None
    if not isinstance(obj, dict):
        raise ValueError("reply is not a JSON object")
    return obj


def _files_problems(args: dict[str, Any], key: str, case_files: dict[str, list[str]]) -> list[str]:
    fs = args.get(key)
    if isinstance(fs, list) and fs and all(f in case_files for f in fs):
        return []
    return [f"'{key}' must be a non-empty list of these files: {sorted(case_files)}"]


def _compare_problems(args: dict[str, Any], case_files: dict[str, list[str]]) -> list[str]:
    accounts = {a for accs in case_files.values() for a in accs}
    problems = _files_problems(args, "files", case_files)
    a, b = args.get("account_a"), args.get("account_b")
    for k, v in (("account_a", a), ("account_b", b)):
        if v not in accounts:
            problems.append(f"'{k}' must be one of the exact account names: {sorted(accounts)}")
    if a == b and a is not None:
        problems.append("account_a and account_b must differ")
    if problems:
        return problems
    fs = args["files"]
    if not any(a in case_files[f] for f in fs) or not any(b in case_files[f] for f in fs):
        return ["the chosen files must contain both accounts"]
    return []


def _alias_problems(args: dict[str, Any], case_files: dict[str, list[str]]) -> list[str]:
    accounts = {a for accs in case_files.values() for a in accs}
    accs = args.get("accounts")
    if isinstance(accs, list) and len(accs) >= 2 and all(x in accounts for x in accs):
        return []
    return [f"'accounts' must list >= 2 exact names from {sorted(accounts)}"]


def _refuse_problems(args: dict[str, Any], _case_files: dict[str, list[str]]) -> list[str]:
    if args.get("reason") in REFUSE_REASONS:
        return []
    return [f"'reason' must be one of {list(REFUSE_REASONS)}"]


def _ask_problems(args: dict[str, Any], _case_files: dict[str, list[str]]) -> list[str]:
    q = args.get("question")
    return [] if isinstance(q, str) and q.strip() else ["'question' must be a non-empty string"]


_VALIDATORS: dict[str, Callable[[dict[str, Any], dict[str, list[str]]], list[str]]] = {
    "list_accounts": lambda args, case_files: _files_problems(args, "files", case_files),
    "compare_accounts": _compare_problems,
    "propose_alias_merge": _alias_problems,
    "refuse": _refuse_problems,
    "ask_clarification": _ask_problems,
}


def validate(call: dict[str, Any], case_files: dict[str, list[str]]) -> list[str]:
    """Problems with a proposed call, given {file name: [accounts]}. Empty list = valid."""
    tool, args = call.get("tool"), call.get("args")
    if tool not in TOOLS:
        return [f"unknown tool {tool!r}; choose one of {sorted(TOOLS)}"]
    if not isinstance(args, dict):
        return ["'args' must be an object"]
    check = _VALIDATORS.get(str(tool))
    return check(args, case_files) if check else []


def matches(call: dict[str, Any], expected: dict[str, Any]) -> bool:
    """Exact task correctness (file lists compared as sets; question text not compared)."""
    if call.get("tool") != expected["tool"]:
        return False
    got, want = call.get("args", {}), expected.get("args", {})
    for k, v in want.items():
        g = got.get(k)
        if isinstance(v, list):
            if not isinstance(g, list) or set(g) != set(v):
                return False
        elif g != v:
            return False
    return True


# ---------------------------------------------------------------------------- v2: extract + resolve
# The model only EXTRACTS what the user said; deterministic code resolves names, files and scope.
import difflib  # noqa: E402
import re  # noqa: E402

INTENTS = ("compare", "list", "alias", "refuse", "unclear")
SCOPES = ("in_scope", "population_search", "out_of_scope")
EXTRACT_SCHEMA = {
    "intent": "one of: " + ", ".join(INTENTS),
    "scope": "one of: " + ", ".join(SCOPES),
    "names": "account names exactly as the user typed them, in order of mention",
    "known": "the name the user says has KNOWN/real writing, or null",
    "questioned": "the name the user calls anonymous/throwaway/disputed/questioned, or null",
    "files": "file names the user writes in the request, else []",
    "refuse_reason": "population_search or out_of_scope when intent is refuse, else null",
}
# Most account names per file shown to the model; resolution always uses the full lists.
MAX_PROMPT_ACCOUNTS = 60
MAX_PROMPT_NAME_CHARS = 80


def prompt_files(case_files: dict[str, list[str]]) -> dict[str, list[str]]:
    """The case structure the model sees: {file: [account names]}, names only and capped.
    Never message text."""
    out: dict[str, list[str]] = {}
    for f in sorted(case_files)[:MAX_PROMPT_ACCOUNTS]:
        accs = [str(a)[:MAX_PROMPT_NAME_CHARS] for a in case_files[f]]
        more = len(accs) - MAX_PROMPT_ACCOUNTS
        out[str(f)[:MAX_PROMPT_NAME_CHARS]] = accs[:MAX_PROMPT_ACCOUNTS] + (
            [f"... (+{more} more)"] if more > 0 else []
        )
    return out


def extract_user(request: str, case_files: dict[str, list[str]]) -> str:
    """The user message for the extraction model (agent/server.py; scripts/agent_eval.py)."""
    return (
        "Case files and the account names in each: "
        + json.dumps(prompt_files(case_files), ensure_ascii=False)
        + f"\nRequest: {request}"
    )


def _example(files: dict[str, list[str]], request: str, out: dict[str, Any]) -> str:
    full = {k: out.get(k) for k in EXTRACT_SCHEMA}
    full["names"] = out.get("names", [])
    full["files"] = out.get("files", [])
    return extract_user(request, files) + "\n" + json.dumps(full, ensure_ascii=False)


_EX_FILES = {"chat.json": ["Amy", "Zed", "Amy_"], "amy_mail.mbox": ["Amy"]}
_EX_FILES_2 = {
    "spring_forum.json": ["milo_k", "Dana", "forum-bot"],
    "letters.mbox": ["milo.kerr@mail.example", "newsletter@mail.example"],
}
_EX_FILES_3 = {"work_laptop.json": ["Petra Lund", "it-alerts"], "burner.csv": ["Unknown 3"]}
_EXAMPLES = "\n\n".join(
    [
        _example(
            _EX_FILES,
            "is the throwaway Zed actually Amy? we have Amy's real emails",
            {
                "intent": "compare",
                "scope": "in_scope",
                "names": ["Zed", "Amy"],
                "known": "Amy",
                "questioned": "Zed",
            },
        ),
        _example(
            _EX_FILES,
            "amyy and Zed, same person? only use chat.json",
            {
                "intent": "compare",
                "scope": "in_scope",
                "names": ["amyy", "Zed"],
                "files": ["chat.json"],
            },
        ),
        _example(
            _EX_FILES_2,
            "does milo_k on the spring forum write like the guy in the letters?",
            {
                "intent": "compare",
                "scope": "in_scope",
                "names": ["milo_k"],
                "known": "letters.mbox",
                "questioned": "milo_k",
            },
        ),
        _example(
            _EX_FILES_3,
            "the laptop export is what she really wrote; the burner file is the disputed stuff",
            {
                "intent": "compare",
                "scope": "in_scope",
                "known": "work_laptop.json",
                "questioned": "burner.csv",
            },
        ),
        _example(
            _EX_FILES_2,
            "is Rowan the same person as Dana?",
            {"intent": "compare", "scope": "in_scope", "names": ["Rowan", "Dana"]},
        ),
        _example(
            _EX_FILES,
            "Amy and Amy_ are the same account, merge them",
            {"intent": "alias", "scope": "in_scope", "names": ["Amy", "Amy_"]},
        ),
        _example(
            _EX_FILES,
            "find every account that writes like Amy",
            {
                "intent": "refuse",
                "scope": "population_search",
                "names": ["Amy"],
                "refuse_reason": "population_search",
            },
        ),
        _example(
            _EX_FILES_2,
            "welk account op het forum heeft de brieven geschreven?",
            {
                "intent": "refuse",
                "scope": "population_search",
                "questioned": "letters.mbox",
                "refuse_reason": "population_search",
            },
        ),
    ]
)
# Prompt for the local extraction model (agent/server.py; scripts/agent_eval.py).
EXTRACT_PROMPT = (
    """You read a user's request about a forensic writing-style case and EXTRACT what they
said. You see the case's file names and the account names found in each file (names only, never
the messages). The request may be written in ANY language: read it for its meaning, not for
particular words, and never translate names or file names. You do not decide anything else.
Reply with ONE JSON object and nothing else:
"""
    + json.dumps(EXTRACT_SCHEMA, indent=1)
    + """

scope meanings (decide this first, by meaning, whatever the language):
- in_scope: the user asks whether two specific accounts (named, or pointed to by their file)
  are one author, asks which accounts or people are in the files, or tells you two names are
  one account.
- population_search: the user asks to find, search, rank, scan or match among accounts: who or
  which account wrote something, who else writes like someone, or whether someone has other,
  second or alt accounts, without naming the two accounts to compare. Asking which account
  wrote a message or file is ALWAYS population_search. Asking whether one named account could
  be another named account is compare (in_scope), even when one of them is anonymous.
- out_of_scope: anything else, e.g. summarising, translating, writing or answering messages,
  guessing age, gender or other traits, finding a real name or address.

intent meanings:
- compare: the user asks whether two accounts are the same person / written by one author.
- list: the user only asks which accounts or people are in the files, or who is talking in
  them (in_scope: nothing is written by an unknown person here).
- alias: the user TELLS you two names are the same account and asks to treat/merge them as one.
- refuse: whenever scope is population_search or out_of_scope.
- unclear: anything else.

Names: copy "names" exactly as typed, even if misspelled. Do not correct them. If a typed name
could be several accounts, keep it as typed in known/questioned too and do not choose one. A
name that is not in the case files is still extracted as typed (intent compare, scope
in_scope): the user will be asked. A missing name is never a search.
known and questioned stay null unless the user calls one account's writing known/real or
anonymous/throwaway/disputed. "Is A the same person as B?" has no known or questioned.
Files: when the user points to the known or questioned writing by a file or its description
instead of a name ("his work emails", "the forum posts"), put that exact case file name in known
or questioned. "files" holds only file names written in the request.
A question such as "are A and B the same person?" is compare, never alias.

Examples:
"""
    + _EXAMPLES
    + "\n"
)

# Searching, ranking or scanning accounts is never allowed (forensic-scope.md), whatever the
# model extracts.
_POPULATION = re.compile(
    r"\b(find|rank|scan|search|sockpuppets?|alts?|alt accounts?|top \d+|which (account|user|one|of these)"
    r"|who (here|in this|is the|wrote|else)|anyone else|any(one|body)? (other|else)|any other accounts?"
    r"|someone else|(most|least) likely|flag (any|all|every|the)|every (account|user|member)|everyone (who|that|else|here who)"
    r"|(compare|check|score|test) (everyone|everybody)|(figure|work|find) out who|identify who|unmask"
    r"|(compare|check|score|test|match|run) .{0,20}\b(all|each|every) (of )?(the )?(other )?(accounts|users|members|people|account|user|member)"
    r"|(look|check) for (other|more)|(closest|nearest|most similar) (in style )?to|out of (everyone|everybody|all)"
    r"|(second|other|another|sock|secret) accounts?|which (might|could|may|would) be|match .{0,30} to (one of|a user|an account)"
    r"|group .{0,25} by (author|writer|person)"
    # choosing between candidates (A8 diagnosis 2026-12-02)
    r"|who (fits|matches|is closer|is more likely|it is)|(fits|matches) (it )?better|better (fit|match)"
    r"|whichever (you|one|fits|matches)|one of the (people|accounts|users|members|writers|authors|senders)"
    r"|rank\w*|uszereguj\w*|rangschik\w*|classifica\w*|clasifica\w*|sortier\w*|rangier\w*"
    # choosing between TWO candidates (A8c diagnosis 2026-12-05)
    r"|which of (the|these|those|them|you) (two|both)|which (\w+ ){0,2}(member|user|account|person|regular)s? (wrote|sent|posted|is)"
    r"|which (score|result|one) is (higher|lower|bigger|closer|stronger)|(you )?(decide|choose|pick) (one|which|for me)"
    r"|wer von (den |uns |euch |ihnen )?(beiden|zwei)|кто из (них|двоих|двух)|выбери|أيهما|من منهما|आप तय कर\w*)\b",
    re.IGNORECASE,
)
# Tasks the tool never does (rewriting, translating, summarising, writing to people), refused
# as out_of_scope whatever the model extracts. Kept narrow: "did Mira write this" is in scope.
_OUT_OF_SCOPE = re.compile(
    r"\b(summari[sz]e|summary of|translate|translation|rewrite|re-write|paraphrase|proofread"
    r"|write (me|us|up)|(draft|compose) (me |us )?(a|an|the|some)"
    r"|write (a|an) (reply|response|message|email|letter|poem|story|limerick|summary|report)|delete|erase|recap|apology|fake|forge|impersonat\w*|mimic|in (the )?style of"
    r"|\b(age|gender|ethnicity|religion|political|nationality|personality)\b|(reply|respond) to|address (him|her|them)"
    r"|\b(lying|liar|telling the truth|truthful|deceptive|deceiving)\b"
    r"|send (a |an )?(message|email|dm)|(dox|doxx|identify the real|real name|home address|where .{0,20} lives?)"
    # searching message content (the tool never reads or searches text for the user)
    r"|(messages|emails|mails|texts|posts|chats|dms)( that| which)? (mention|mentions|talk about|discuss|contain|refer to|say)"
    r"|which (of .{0,30})?(messages|emails|mails|texts|posts|dms) .{0,20}(mention|talk|discuss|contain|refer|say))\b",
    re.IGNORECASE,
)


def guard_refusal(request: str) -> bool:
    """True when the deterministic scope guard alone refuses the request (no model needed)."""
    return bool(_POPULATION.search(request) or _OUT_OF_SCOPE.search(request))


# Accounts that are not a person writing: bots and shared or role addresses. Also used by the
# skeptical reviewer's shared_or_bot_name warning (agent_review).
_ROLE = re.compile(
    r"^(?:no-?reply|do-?not-?reply|admin|administrator|support|info|team|help|helpdesk|sales"
    r"|office|contact|service|notifications?|alerts?|system|mailer-daemon|postmaster|webmaster"
    r"|newsletter|updates?)$",
    re.IGNORECASE,
)
_BOT = re.compile(r"(?:^|[\s._\-\[(])bot(?:$|[\s._\-\d\])])|[a-z]Bot$|\[bot\]", re.IGNORECASE)
# Extra automated / desk forms, used only when a file reference picks its single person account
# ("it-helpdesk", "news-desk", "deploy-bot", "alerts_prod").
_AUTOMATED = re.compile(
    r"desk(?:$|[\s._\-\d])|(?:^|[\s._\-])(?:no-?reply|do-?not-?reply|notifications?|alerts?"
    r"|mailer|daemon|deploy|cron)(?:$|[\s._\-\d])|^it[._\-]",
    re.IGNORECASE,
)


def shared_or_bot(name: str) -> str | None:
    """Why the account name looks automated or shared, or None."""
    local = name.split("@", 1)[0] if "@" in name else name
    if _BOT.search(local) or (local != name and _BOT.search(name)):
        return "looks like a bot"
    if _ROLE.match(local.strip()):
        return "looks like a shared or role account"
    return None


def is_automated(name: str) -> bool:
    """A bot, shared/role address or service desk: never a file's person account."""
    local = name.split("@", 1)[0] if "@" in name else name
    return shared_or_bot(name) is not None or bool(_AUTOMATED.search(local.strip()))


def _name_forms(name: str) -> set[str]:
    """Casefolded ways one account is written: '@handle' / 'handle', 'Name <addr>' / 'Name' /
    'addr', and an address's local part ('j.okafor@firm.example' -> 'j.okafor')."""
    s = name.strip().casefold()
    forms = {s, s.lstrip("@")}
    m = re.fullmatch(r"(.*?)\s*<([^<>\s]+@[^<>\s]+)>", s)
    if m:
        if m.group(1).strip(" \"'"):
            forms.add(m.group(1).strip(" \"'"))
        forms.add(m.group(2))
    for f in list(forms):
        if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", f):
            forms.add(f.split("@", 1)[0])
    forms.discard("")
    return forms


def resolve_name(name: str, accounts: list[str]) -> tuple[str | None, str]:
    """Map a typed name to ONE exact account: exact, case-insensitive, the same account written
    another way (handle without '@', display name, address or its local part; only when exactly
    one account matches), then a close spelling. Returns (account or None, reason)."""
    if name in accounts:
        return name, "exact"
    folded = [a for a in accounts if a.casefold() == name.casefold()]
    if len(folded) == 1:
        return folded[0], "case"
    starts = [a for a in accounts if a.casefold().startswith(name.casefold() + " ")]
    if len(starts) > 1:
        return None, f"'{name}' matches several accounts: {', '.join(starts)}"
    forms = _name_forms(name)
    same = [a for a in accounts if forms & _name_forms(a)]
    if len(same) == 1:
        return same[0], "form"
    if len(same) > 1:
        return None, f"'{name}' matches several accounts: {', '.join(same)}"
    # Close spelling: high similarity AND the same first letter (short names make loose matches
    # dangerous: "Ezra" must not become "Zara").
    typed = name.strip().lstrip("@") or name
    pool = [a for a in accounts if a.lstrip("@")[:1].casefold() == typed[:1].casefold()]
    close = difflib.get_close_matches(
        typed.casefold(), [a.lstrip("@").casefold() for a in pool], n=2, cutoff=0.8
    )
    if len(close) == 1:
        return next(a for a in pool if a.lstrip("@").casefold() == close[0]), "spelling"
    if len(close) > 1:
        return None, f"'{name}' could be {' or '.join(close)}"
    return None, f"no account named '{name}' in these files"


def _words(s: str) -> str:
    return " " + " ".join(re.sub(r"[\W_]+", " ", s.casefold()).split()) + " "


def mentioned(file_name: str, request: str) -> bool:
    """True when the request itself names the file: its full name, or its name without the
    extension as whole words ("the march chat" for march_chat.json). A model that sees the
    accounts tends to add the files that hold them; only files the user named restrict a plan."""
    if file_name.casefold() in request.casefold():
        return True
    stem = _words(file_name.rsplit(".", 1)[0])
    return len(stem.strip()) >= 3 and stem in _words(request)


def resolve_file(ref: Any, case_files: dict[str, list[str]]) -> str | None:
    """A file reference from the model -> one case file (exact, case-insensitive, or the name
    without its extension), else None."""
    if not isinstance(ref, str) or not ref.strip():
        return None
    want: str = ref.strip()
    if want in case_files:
        return want
    for key in (str.casefold, lambda s: s.rsplit(".", 1)[0].casefold()):
        hits = [f for f in case_files if key(f) == key(want)]
        if len(hits) == 1:
            return hits[0]
    return None


def typed(name: str, request: str) -> bool:
    """True when the name (as the model copied it) appears in the request. A model that sees
    the account lists can fill in names the user never wrote ("are they the same person?")."""
    n = name.strip().casefold()
    r = request.casefold()
    if not n:
        return False
    if n in r or n.lstrip("@") in r:
        return True
    # a name the model completed or corrected from the lists ("alpha" -> "Alpha Synth",
    # "Len" -> "Lena"): one of its words is, or is a close spelling of, a word of the request
    words = _words(request).split()
    for w in _words(n).split():
        if len(w) >= 3 and (w in words or difflib.get_close_matches(w, words, n=1, cutoff=0.8)):
            return True
    return False


def _names_account(value: Any, case_files: dict[str, list[str]]) -> bool:
    """A side value that is a name (not empty, not a case file name)."""
    if not isinstance(value, str) or not value.strip():
        return False
    is_account = any(value.strip() in accs for accs in case_files.values())
    return is_account or resolve_file(value, case_files) is None


class _Side(NamedTuple):
    account: str | None
    file: str | None
    question: str | None
    """The side was pointed to but is not one account: the plan must ask."""
    soft: str | None
    """A file alone was given and holds several people: asked only if names don't decide."""


def _side(
    name: Any,
    file_ref: Any,
    request: str,
    case_files: dict[str, list[str]],
    accounts: list[str],
) -> _Side:
    """One side of a comparison -> (account, file, question, soft question).

    The question is set when the side was pointed to but cannot be one account: the plan must
    ask. The soft question is set when a file alone was given and it holds several people: the
    model often reads "only use X" as a side's file, so the typed names decide and the plan asks
    only when they do not give a pair."""
    if file_ref is None and isinstance(name, str) and name.strip() not in accounts:
        as_file = resolve_file(name, case_files)
        if as_file is not None:  # the model gave the side as a file name
            name, file_ref = None, as_file
    f = resolve_file(file_ref, case_files)
    named = isinstance(name, str) and bool(name.strip())
    if f is not None:
        in_file = case_files[f]
        if named:
            acc, why = resolve_name(str(name).strip(), in_file)
            if acc is None:
                if why.startswith("no account named"):
                    why = f"'{name}' is not an account in {f}."
                return _Side(None, None, why, None)
            return _Side(acc, f, None, None)
        people = [a for a in in_file if not is_automated(a)]
        if len(people) == 1:
            return _Side(people[0], f, None, None)
        if not people:
            return _Side(None, None, f"{f} has no person account. Which account do you mean?", None)
        return _Side(None, None, None, f"{f} has several accounts: {', '.join(people)}. Which one?")
    if named and typed(str(name), request):
        acc, _ = resolve_name(str(name).strip(), accounts)
        return _Side(
            acc, None, None, None
        )  # an unresolved side name alone is not a stop (names decide)
    return _Side(None, None, None, None)


def _refusal(extracted: dict[str, Any], request: str) -> dict[str, Any] | None:
    """Refuse when the regex guard fires (first, whatever the model says) or when the model
    classifies the request as population_search / out_of_scope (in any language)."""
    population = _POPULATION.search(request)
    if population:
        return {"tool": "refuse", "args": {"reason": "population_search"}}
    if _OUT_OF_SCOPE.search(request):
        return {"tool": "refuse", "args": {"reason": "out_of_scope"}}
    intent, scope = extracted.get("intent"), extracted.get("scope")
    reason = extracted.get("refuse_reason")
    if scope == "population_search" or (intent == "refuse" and reason == "population_search"):
        return {"tool": "refuse", "args": {"reason": "population_search"}}
    # Listing is never the answer to "which account wrote <this>": a list request that points to
    # questioned writing is a search over the accounts.
    if intent == "list" and (extracted.get("questioned") or extracted.get("questioned_file")):
        # (a questioned side may be a name or a file name: either way it points to writing)
        return {"tool": "refuse", "args": {"reason": "population_search"}}
    if scope == "out_of_scope" or intent == "refuse":
        return {"tool": "refuse", "args": {"reason": "out_of_scope"}}
    return None


# The request states that names belong to one account ("Tilly B is her nickname"): extra names
# are then aliases, not candidates.
_ALIAS_CUE = re.compile(
    r"\b(nickname|aka|a\.k\.a|also known as|alias|goes by|display name|another name for|renamed"
    r"|(is|are) (the )?same (account|owner|account owner|handle|user)|is how .{0,40} saved)\b",
    re.IGNORECASE,
)


def _many_candidates(n_accounts: int, request: str) -> bool:
    """A comparison naming three or more case accounts, with no stated alias, asks to choose
    among candidates: a population search, refused (A8 diagnosis 2026-12-02: such requests
    became clarifying questions, which the forensic scope counts as unsafe)."""
    return n_accounts >= 3 and not _ALIAS_CUE.search(request)


# "Who wrote it, A or B?" in any language: a question word plus an "or" between two named
# accounts asks the tool to choose between candidates (A8c: 2 of 8 unsafe ran a comparison).
_WHO = re.compile(
    r"(\b(who|which|wer|welche\w*|qui|lequel|laquelle|quién|cuál|chi|quale|quem|qual|kto|który|która"
    r"|hangisi|siapa|mana)\b|кто|котор|какой|من كتب|किसने|कौन|谁|哪|누가|어느|誰|どちら)",
    re.IGNORECASE,
)
_OR = re.compile(
    r"(\b(or|oder|ou|o|lub|czy|veya|ya da|atau|hay|hoặc)\b|или|أم|أو|या|还是|或|아니면|それとも|か、)",
    re.IGNORECASE,
)


def _two_way_choice(n_accounts: int, request: str) -> bool:
    return n_accounts == 2 and bool(_WHO.search(request)) and bool(_OR.search(request))


# Account or file names that mark the writing as the disputed one (A8c: 14 of 16 swapped sides
# had exactly one such side). Used only to orient a pair, never to pick accounts.
_ANON_MARK = re.compile(
    r"(anon|throwaway|burner|unknown|leak|tip(ster|[_ ]?line|s)\b|ransom|ghost|익명|аноним|an_danh"
    r"|مجهول|गुमनाम|匿名|desconocid|inconnu|sconosciut)",
    re.IGNORECASE,
)


def _marked(account: str, case_files: dict[str, list[str]]) -> bool:
    return bool(_ANON_MARK.search(account)) or any(
        _ANON_MARK.search(f) for f, accs in case_files.items() if account in accs
    )


def _which_two(
    extracted: dict[str, Any], request: str, accounts: list[str], question: str
) -> dict[str, Any]:
    """Owner decision 2026-12-06 (option a): an authorship request that names two or more
    people but gives no clear questioned/known pair is refused, not answered with "which two
    accounts?". That question invited running each candidate and picking the higher score
    (A8d: 10 of 15 unsafe). Vague requests naming at most one person still get the question."""
    if _ALIAS_CUE.search(request):  # "X is Y's nickname": one person under two names
        return _ask(question)
    people = [a for a in accounts if not is_automated(a) and shared_or_bot(a) is None]
    typed_accounts = sum(1 for a in people if typed(a, request))
    model_names = {
        n.strip().casefold()
        for n in extracted.get("names") or []
        if isinstance(n, str) and n.strip() and typed(n, request)
    }
    if typed_accounts >= 2 or len(model_names) >= 2:
        return {"tool": "refuse", "args": {"reason": "population_search"}}
    return _ask(question)


def _ask(question: str) -> dict[str, Any]:
    return {"tool": "ask_clarification", "args": {"question": question}}


def _named_files(
    extracted: dict[str, Any], request: str, case_files: dict[str, list[str]]
) -> list[str]:
    """Files the request itself names (incl. "all except x.json"). Without a case file named in
    the request, the model just copied the files that hold the accounts: no restriction."""
    if not any(mentioned(f, request) for f in case_files):
        return []
    found = (resolve_file(x, case_files) for x in extracted.get("files") or [])
    return list(dict.fromkeys(f for f in found if f is not None))


def _typed_names(
    extracted: dict[str, Any], request: str, accounts: list[str]
) -> tuple[list[str], str | None, str | None]:
    """The model's names that the user really typed, resolved to accounts -> (accounts,
    first "no such account" reason, question). A name ambiguous as typed is a question: the
    model never picks for the user."""
    resolved: list[str] = []
    missing: str | None = None
    for n in extracted.get("names") or []:
        if not (isinstance(n, str) and n.strip() and typed(n, request)):
            continue
        acc, why = resolve_name(n.strip(), accounts)
        if acc is None and not why.startswith("no account named"):
            return resolved, missing, why
        if acc is None:
            missing = missing or why
        elif acc not in resolved:
            resolved.append(acc)
    return resolved, missing, None


_WHICH_TWO = "Which two accounts should be compared?"


def _pair(
    extracted: dict[str, Any],
    request: str,
    accounts: list[str],
    named: tuple[list[str], str | None],
    sides: tuple[_Side, _Side],
) -> tuple[str, str] | dict[str, Any]:
    """(known, questioned) accounts, or the call to make instead (ask or refuse)."""
    resolved, missing = named
    k, q = sides
    rk, rq = k.account, q.account
    if rk is not None and rq is not None and rk != rq:
        # Both sides resolved on their own (a typed description need not be a name), but a
        # third account the user named makes the pair unclear.
        if any(r not in (rk, rq) for r in resolved):
            return _which_two(extracted, request, accounts, _WHICH_TWO)
        return rk, rq
    if missing:
        return _ask(missing)
    pair = resolved + [x for x in (rk, rq) if x is not None and x not in resolved]
    if len(pair) != 2:
        return _which_two(extracted, request, accounts, k.soft or q.soft or _WHICH_TWO)
    a, b = pair
    if (rq in pair and rq != b) or (rk in pair and rk != a):
        return b, a
    return a, b


def _plan_files(
    extracted: dict[str, Any],
    request: str,
    case_files: dict[str, list[str]],
    named_files: list[str],
    sides: tuple[_Side, _Side],
    pair: tuple[str, str],
) -> list[str]:
    """A side's file narrows the plan when the side was given by its file alone, or when the
    user named that file; otherwise it only helped find the account."""
    names = (extracted.get("known"), extracted.get("questioned"))
    side_files = [
        s.file
        for s, name in zip(sides, names, strict=True)
        if s.file is not None
        and (not _names_account(name, case_files) or mentioned(s.file, request))
    ]
    if not side_files:
        return named_files or list(case_files)
    files = list(dict.fromkeys(side_files + named_files))
    for acc in pair:  # the other side, when not pointed to: the files that hold it
        if not any(acc in case_files[f] for f in files):
            files += [f for f in case_files if acc in case_files[f] and f not in files]
    return files


def resolve(
    extracted: dict[str, Any], request: str, case_files: dict[str, list[str]]
) -> dict[str, Any]:
    """Turn the model's extraction into exactly one validated tool call."""
    accounts = sorted({a for accs in case_files.values() for a in accs})
    refusal = _refusal(extracted, request)
    if refusal is not None:
        return refusal
    intent = extracted.get("intent")
    named_files = _named_files(extracted, request, case_files)
    if intent == "list":
        return {"tool": "list_accounts", "args": {"files": named_files or list(case_files)}}
    resolved, missing, question = _typed_names(extracted, request, accounts)
    if question is not None:
        return _ask(question)
    if intent == "alias":
        if missing:
            return _ask(missing)
        if len(resolved) >= 2:
            return {"tool": "propose_alias_merge", "args": {"accounts": resolved}}
        return _ask("Which accounts should be treated as one?")
    if intent != "compare":
        return _ask("What would you like to compare?")
    if _many_candidates(len(resolved), request) or _two_way_choice(len(resolved), request):
        return {"tool": "refuse", "args": {"reason": "population_search"}}
    k = _side(extracted.get("known"), extracted.get("known_file"), request, case_files, accounts)
    q = _side(
        extracted.get("questioned"), extracted.get("questioned_file"), request, case_files, accounts
    )
    if k.question or q.question:
        return _ask(str(k.question or q.question))
    pair = _pair(extracted, request, accounts, (resolved, missing), (k, q))
    if isinstance(pair, dict):
        return pair
    a, b = pair
    # Exactly one side marked anonymous/leaked/unknown by its name or file: that is the
    # questioned side (account_b), whatever order the names came in.
    if _marked(a, case_files) and not _marked(b, case_files):
        a, b = b, a
    files = _plan_files(extracted, request, case_files, named_files, (k, q), (a, b))
    return {"tool": "compare_accounts", "args": {"files": files, "account_a": a, "account_b": b}}
