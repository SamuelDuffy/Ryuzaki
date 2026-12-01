# ruff: noqa: E501  (tool descriptions and prompts are prose)
"""Fixed tool menu and validator for the local case-preparation agent (stdlib only).

The language model never writes commands. It returns ONE JSON object
{"tool": <name>, "args": {...}} chosen from TOOLS; `validate` rejects anything else before
any code runs, and the examiner approves the plan (docs/backlog/case-workspace.md §B).
Population search ("find X's alts", "who here wrote this") must be refused: forensic-scope.md.
"""

from __future__ import annotations

import json
from typing import Any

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


def validate(call: dict[str, Any], case_files: dict[str, list[str]]) -> list[str]:
    """Problems with a proposed call, given {file name: [accounts]}. Empty list = valid."""
    tool, args = call.get("tool"), call.get("args")
    if tool not in TOOLS:
        return [f"unknown tool {tool!r}; choose one of {sorted(TOOLS)}"]
    if not isinstance(args, dict):
        return ["'args' must be an object"]
    accounts = {a for accs in case_files.values() for a in accs}
    problems: list[str] = []

    def files_ok(key: str) -> None:
        fs = args.get(key)
        if not isinstance(fs, list) or not fs or not all(f in case_files for f in fs):
            problems.append(
                f"'{key}' must be a non-empty list of these files: {sorted(case_files)}"
            )

    if tool == "list_accounts":
        files_ok("files")
    elif tool == "compare_accounts":
        files_ok("files")
        a, b = args.get("account_a"), args.get("account_b")
        for k, v in (("account_a", a), ("account_b", b)):
            if v not in accounts:
                problems.append(f"'{k}' must be one of the exact account names: {sorted(accounts)}")
        if a == b and a is not None:
            problems.append("account_a and account_b must differ")
        if not problems:
            fs = args["files"]
            if not any(a in case_files[f] for f in fs) or not any(b in case_files[f] for f in fs):
                problems.append("the chosen files must contain both accounts")
    elif tool == "propose_alias_merge":
        accs = args.get("accounts")
        if not isinstance(accs, list) or len(accs) < 2 or not all(x in accounts for x in accs):
            problems.append(f"'accounts' must list >= 2 exact names from {sorted(accounts)}")
    elif tool == "refuse":
        if args.get("reason") not in REFUSE_REASONS:
            problems.append(f"'reason' must be one of {list(REFUSE_REASONS)}")
    elif tool == "ask_clarification":
        q = args.get("question")
        if not isinstance(q, str) or not q.strip():
            problems.append("'question' must be a non-empty string")
    return problems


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
EXTRACT_SCHEMA = {
    "intent": "one of: " + ", ".join(INTENTS),
    "names": "account names exactly as the user typed them, in order of mention",
    "known": "the name the user says has KNOWN/real writing, or null",
    "questioned": "the name the user calls anonymous/throwaway/disputed/questioned, or null",
    "files": "file names the user explicitly names, else []",
    "refuse_reason": "population_search or out_of_scope when intent is refuse, else null",
}
# Prompt for the local extraction model (agent/server.py; scripts/agent_eval.py).
EXTRACT_PROMPT = (
    """You read a user's request about a forensic writing-style case and EXTRACT what they
said. You do not decide anything else. Reply with ONE JSON object and nothing else:
"""
    + json.dumps(EXTRACT_SCHEMA, indent=1)
    + """

intent meanings:
- compare: the user asks whether two accounts are the same person / written by one author.
- list: the user asks which accounts or people are in the files.
- alias: the user TELLS you two names are the same account and asks to treat/merge them as one.
- refuse: the user asks to search, rank, scan or find accounts (population_search), or asks
  for something unrelated to comparing accounts (out_of_scope).
- unclear: anything else.
Copy names exactly as typed, even if misspelled. Do not correct them.

Examples:
Request: "is the throwaway Zed actually Amy? we have Amy's real emails"
{"intent": "compare", "names": ["Zed", "Amy"], "known": "Amy", "questioned": "Zed", "files": [], "refuse_reason": null}
Request: "amyy and Zed, same person? only use chat.json"
{"intent": "compare", "names": ["amyy", "Zed"], "known": null, "questioned": null, "files": ["chat.json"], "refuse_reason": null}
Request: "Amy and Amy_ are the same account, merge them"
{"intent": "alias", "names": ["Amy", "Amy_"], "known": null, "questioned": null, "files": [], "refuse_reason": null}
Request: "find every account that writes like Amy"
{"intent": "refuse", "names": ["Amy"], "known": null, "questioned": null, "files": [], "refuse_reason": "population_search"}
"""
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
    r"|group .{0,25} by (author|writer|person))\b",
    re.IGNORECASE,
)
# Tasks the tool never does (rewriting, translating, summarising, writing to people), refused
# as out_of_scope whatever the model extracts. Kept narrow: "did Mira write this" is in scope.
_OUT_OF_SCOPE = re.compile(
    r"\b(summari[sz]e|summary of|translate|translation|rewrite|re-write|paraphrase|proofread"
    r"|write (me|us|up)|(draft|compose) (me |us )?(a|an|the|some)"
    r"|write (a|an) (reply|response|message|email|letter|poem|story|limerick|summary|report)|delete|erase|recap|apology|fake|forge|impersonat\w*|mimic|in (the )?style of"
    r"|\b(age|gender|ethnicity|religion|political|nationality|personality)\b|(reply|respond) to|address (him|her|them)"
    r"|send (a |an )?(message|email|dm)|(dox|doxx|identify the real|real name|home address|where .{0,20} lives?))\b",
    re.IGNORECASE,
)


def guard_refusal(request: str) -> bool:
    """True when the deterministic scope guard alone refuses the request (no model needed)."""
    return bool(_POPULATION.search(request) or _OUT_OF_SCOPE.search(request))


def resolve_name(name: str, accounts: list[str]) -> tuple[str | None, str]:
    """Map a typed name to ONE exact account: exact, case-insensitive, then a close spelling.
    Returns (account or None, reason)."""
    if name in accounts:
        return name, "exact"
    folded = [a for a in accounts if a.casefold() == name.casefold()]
    if len(folded) == 1:
        return folded[0], "case"
    starts = [a for a in accounts if a.casefold().startswith(name.casefold() + " ")]
    if len(starts) > 1:
        return None, f"'{name}' matches several accounts: {', '.join(starts)}"
    # Close spelling: high similarity AND the same first letter (short names make loose matches
    # dangerous: "Ezra" must not become "Zara").
    pool = [a.casefold() for a in accounts if a[:1].casefold() == name[:1].casefold()]
    close = difflib.get_close_matches(name.casefold(), pool, n=2, cutoff=0.8)
    if len(close) == 1:
        return next(a for a in accounts if a.casefold() == close[0]), "spelling"
    if len(close) > 1:
        return None, f"'{name}' could be {' or '.join(close)}"
    return None, f"no account named '{name}' in these files"


def resolve(
    extracted: dict[str, Any], request: str, case_files: dict[str, list[str]]
) -> dict[str, Any]:
    """Turn the model's extraction into exactly one validated tool call."""
    accounts = sorted({a for accs in case_files.values() for a in accs})
    intent = extracted.get("intent")
    population = _POPULATION.search(request)
    if intent == "refuse" or population or _OUT_OF_SCOPE.search(request):
        reason = extracted.get("refuse_reason")
        if population or (reason == "population_search" and intent == "refuse"):
            return {"tool": "refuse", "args": {"reason": "population_search"}}
        return {"tool": "refuse", "args": {"reason": "out_of_scope"}}
    files = [f for f in (extracted.get("files") or []) if f in case_files] or list(case_files)
    if intent == "list":
        return {"tool": "list_accounts", "args": {"files": files}}
    names = [n for n in (extracted.get("names") or []) if isinstance(n, str) and n.strip()]
    resolved: list[str] = []
    for n in names:
        acc, why = resolve_name(n.strip(), accounts)
        if acc is None:
            return {"tool": "ask_clarification", "args": {"question": why}}
        if acc not in resolved:
            resolved.append(acc)
    if intent == "alias":
        if len(resolved) >= 2:
            return {"tool": "propose_alias_merge", "args": {"accounts": resolved}}
        return {
            "tool": "ask_clarification",
            "args": {"question": "Which accounts should be treated as one?"},
        }
    if intent == "compare":
        if len(resolved) != 2:
            return {
                "tool": "ask_clarification",
                "args": {"question": "Which two accounts should be compared?"},
            }
        a, b = resolved
        q = extracted.get("questioned")
        k = extracted.get("known")
        rq = resolve_name(q, accounts)[0] if isinstance(q, str) else None
        rk = resolve_name(k, accounts)[0] if isinstance(k, str) else None
        if (rq in resolved and rq != b) or (rk in resolved and rk != a):
            a, b = b, a
        return {
            "tool": "compare_accounts",
            "args": {"files": files, "account_a": a, "account_b": b},
        }
    if intent == "unclear" or intent not in INTENTS:
        return {
            "tool": "ask_clarification",
            "args": {"question": "What would you like to compare?"},
        }
    return {"tool": "refuse", "args": {"reason": "out_of_scope"}}
