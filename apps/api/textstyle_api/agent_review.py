"""POST /v1/plan-review: a skeptical second look at a chosen pair, as WARNINGS ONLY (TASKS A7).

Deterministic checks first, model phrasing second. Every warning comes from a fixed check in
`review` that reads STRUCTURE only: exhibit ids, file and account names, message counts, date
ranges, kinds of writing, cleaning counts and the examiner's alias links. No message text is
sent here, and nothing is logged.

Warnings never block a comparison, never change a choice and never touch a score: the response
has no field that could. The optional local model (same agent server as /v1/plan, `/review`)
may only reorder the warnings and reword them; `apply_phrasing` rejects its whole answer if it
names a warning the checks did not produce, adds a number or exhibit id, or uses likelihood or
verdict language. A warning the model leaves out is kept with its deterministic wording.

With a saved case's `case_id`, the review is recorded in the audit trail as `plan_reviewed`:
the exhibit ids of both sides and the warning ids. Never names, never the warning text.

Evidence paths point at artifacts under artifacts/analyses/; no metric is quoted in a warning.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from .agent_plan import AGENT_ENV
from .agent_tools import shared_or_bot as _shared_or_bot
from .cases import Store
from .errors import ApiError, error_responses, not_found
from .transport import (
    CASE_FILE_ID_PATTERN,
    CASE_ID_PATTERN,
    LinkBasis,
    ReviewPhrasing,
    ReviewWarningId,
)

Phraser = Callable[[list[dict[str, str]]], dict[str, Any]]

# The register gate's names (irc = chat), plus the workspace's "other" and "unknown".
ReviewRegister = Literal[
    "irc", "sms", "email", "forum", "essay", "wiki_article", "wiki_talk", "other", "unknown"
]
_REGISTER_LABEL = {
    "irc": "chat",
    "sms": "text messages",
    "email": "email",
    "forum": "forum posts",
    "essay": "long-form prose",
    "wiki_article": "long-form prose",
    "wiki_talk": "another kind of writing",
    "other": "another kind of writing",
    "unknown": "an unknown kind of writing",
}

# Evidence (artifact folders, relative to the repo root). Cited, never quoted as numbers.
X18_TOPIC = "artifacts/analyses/x18_topic_warning-forum-3c6312c2/report.json"
X21_TIME_GAP_EMAIL = "artifacts/analyses/x21_time_gap-95b66667/results.json"
X22_TIME_GAP_CHAT = "artifacts/analyses/x22_time_gap_irc-8e2057a5/results.json"
X10B_AI_TEXT = "artifacts/analyses/x10b_enron-840a748d/results.json"

# Heuristic cut-offs for raising a warning. Configuration, not measured error rates: a warning
# only asks the examiner to look, so these are set to fire early.
GAP_LONG_DAYS = 548  # 18 months: the longest gap bin of X21/X22 (bin edges, predeclared there)
GAP_MEDIUM_DAYS = 183  # 6 months: the next bin edge of X21/X22
QUOTE_SHARE = 0.25  # quoted or forwarded messages as a share of all messages read in the file
QUOTE_MIN = 5
NEAR_MINIMUM_FACTOR = 2  # a side below twice its minimum is "near the minimum"
NAME_PATTERN_MIN = 3  # accounts in one file sharing a name stem (user1, user2, user3)
AI_ASSISTANTS_PUBLIC = date(2022, 11, 30)  # public release of ChatGPT

MAX_PHRASED_CHARS = 400

_ORDER = (
    "sides_linked",
    "same_file",
    "register_mismatch",
    "time_gap",
    "ai_era",
    "dates_unknown",
    "heavy_quote_removal",
    "shared_or_bot_name",
    "name_pattern",
    "small_side",
    "side_has_links",
    "register_unchecked",
)


def phraser_from_env() -> Phraser | None:
    """The same local agent server as /v1/plan: its /extract URL with /review instead."""
    url = os.environ.get(AGENT_ENV)
    if not url:
        return None
    review_url = url.rsplit("/", 1)[0] + "/review"

    def call(warnings: list[dict[str, str]]) -> dict[str, Any]:
        body = json.dumps({"warnings": warnings}).encode()
        req = urllib.request.Request(
            review_url, data=body, headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            out = json.loads(resp.read())["review"]
        if not isinstance(out, dict):
            raise ValueError("review must be an object")
        return out

    return call


class ReviewSide(BaseModel):
    """One side of the pair, as the workspace shows it. Structure only, never message text."""

    model_config = ConfigDict(extra="forbid")
    file_id: str = Field(pattern=CASE_FILE_ID_PATTERN)
    file_name: str = Field(min_length=1, max_length=300)
    account: str = Field(min_length=1, max_length=200)
    n_messages: int = Field(ge=0, le=100_000_000)
    first_message_date: date | None = None
    last_message_date: date | None = None
    writing_register: ReviewRegister
    register_checked: bool = Field(
        description="True when the register gate read the file's writing; false = format guess."
    )
    file_n_messages: int | None = Field(
        default=None, ge=0, le=100_000_000, description="Usable messages in the whole file."
    )
    file_excluded: dict[str, Annotated[int, Field(ge=0, le=100_000_000)]] = Field(
        default_factory=dict,
        max_length=20,
        description="Messages left out of the file by reason (parse-preview).",
    )
    file_accounts: list[Annotated[str, Field(max_length=200)]] = Field(
        default_factory=list, max_length=5000, description="Every account name in the file."
    )


class ReviewRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file_id: str = Field(pattern=CASE_FILE_ID_PATTERN)
    account: str = Field(min_length=1, max_length=200)


class ReviewLink(BaseModel):
    model_config = ConfigDict(extra="forbid")
    a: ReviewRef
    b: ReviewRef
    basis: LinkBasis | None = Field(
        default=None, description="The basis code the examiner recorded (None = not recorded)."
    )


# How a recorded basis reads in a warning (the examiner's note is never sent here).
_BASIS_TEXT: dict[str, str] = {
    "account_names": "similar account names",
    "case_documents": "case documents",
    "examiner_knowledge": "your own knowledge",
    "other": "another reason (see your note)",
}


class PlanReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    known: ReviewSide
    questioned: ReviewSide
    links: list[ReviewLink] = Field(default_factory=list, max_length=200)
    min_known: int | None = Field(default=None, ge=1, le=100_000)
    min_questioned: int | None = Field(default=None, ge=1, le=100_000)
    phrase: bool = Field(
        default=False,
        description="Ask the local assistant to order and reword the warnings (it can't add any).",
    )
    case_id: str | None = Field(
        default=None,
        pattern=CASE_ID_PATTERN,
        description="Saved case to record the review against (exhibit ids and warning ids only).",
    )
    source: Literal["proposal", "question"] = Field(
        default="question",
        description="proposal: the assistant's proposed pair. question: the question bar's pair.",
    )


WarningId = ReviewWarningId


class ReviewWarning(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: WarningId
    check: str = Field(description="The deterministic check that produced the warning.")
    level: Literal["warning", "note"]
    text: str
    action: str = Field(description="What the examiner could do about it.")
    evidence: list[str] = Field(default_factory=list, description="Artifact paths it rests on.")


class PlanReviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    warnings: list[ReviewWarning]
    phrasing: ReviewPhrasing
    phrasing_rejected_because: list[str] = Field(default_factory=list)
    blocks_comparison: Literal[False] = False
    note: str = "Warnings only: they never block the comparison, change a choice or a score."


# ----------------------------------------------------------------------------- deterministic


def _who(s: ReviewSide) -> str:
    return f"{s.account} ({s.file_id})"


def _months(days: int) -> int:
    return round(days / 30.44)


def _gap_days(k: ReviewSide, q: ReviewSide) -> int | None:
    """Days between the two sides' date ranges (0 when they overlap); None without dates."""
    k0, k1, q0, q1 = (
        k.first_message_date,
        k.last_message_date,
        q.first_message_date,
        q.last_message_date,
    )
    if k0 is None or k1 is None or q0 is None or q1 is None:
        return None
    if k1 < q0:
        return (q0 - k1).days
    if q1 < k0:
        return (k0 - q1).days
    return 0


def _stem(name: str) -> str:
    return re.sub(r"[\s_.\-\d]+$", "", name.split("@", 1)[0].casefold())


def _name_pattern(s: ReviewSide) -> int:
    stem = _stem(s.account)
    if len(stem) < 2:
        return 0
    same = {a for a in s.file_accounts if a != s.account and _stem(a) == stem}
    return len(same) + 1 if same else 0


def _groups(links: list[ReviewLink]) -> dict[tuple[str, str], tuple[str, str]]:
    parent: dict[tuple[str, str], tuple[str, str]] = {}

    def find(x: tuple[str, str]) -> tuple[str, str]:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for link in links:
        ra, rb = find((link.a.file_id, link.a.account)), find((link.b.file_id, link.b.account))
        if ra != rb:
            parent[ra] = rb
    return {x: find(x) for x in list(parent)}


def _basis_action(
    links: list[ReviewLink],
    groups: dict[tuple[str, str], tuple[str, str]],
    root: tuple[str, str],
) -> str:
    """The sides_linked action: what the links joining the two sides were recorded as based on."""
    inside = [k for k in links if groups.get((k.a.file_id, k.a.account)) == root]
    known = sorted({_BASIS_TEXT[k.basis] for k in inside if k.basis is not None})
    missing = any(k.basis is None for k in inside)
    many = len(inside) > 1
    parts = []
    if known:
        parts.append(
            f"You recorded the link{'s' if many else ''} as based on {' and '.join(known)}."
        )
        if known == [_BASIS_TEXT["account_names"]]:
            parts.append("Similar names alone are only a lead.")
    if missing:
        parts.append(
            f"No basis was recorded for {'some of these links' if known or many else 'the link'};"
            " note what it was based on."
        )
    parts.append("Don't count the link and the comparison as two separate pieces of support.")
    return " ".join(parts)


def _w(wid: WarningId, check: str, level: str, text: str, action: str, *ev: str) -> ReviewWarning:
    return ReviewWarning(
        id=wid, check=check, level=level, text=text, action=action, evidence=list(ev)
    )


def _sides(body: PlanReviewRequest) -> tuple[tuple[str, ReviewSide], tuple[str, ReviewSide]]:
    """Questioned first: where a check stops at the first side, the questioned side wins."""
    return (("questioned", body.questioned), ("known", body.known))


def _check_links(body: PlanReviewRequest) -> ReviewWarning | None:
    """Alias links between the sides (directly or through other linked accounts)."""
    k, q = body.known, body.questioned
    groups = _groups(body.links)
    kk, qk = (k.file_id, k.account), (q.file_id, q.account)
    if kk in groups and qk in groups and groups[kk] == groups[qk]:
        return _w(
            "sides_linked",
            "alias_links",
            "warning",
            f"You linked {_who(q)} and {_who(k)} as one person earlier in this case. Comparing "
            "them now is not independent of that link.",
            _basis_action(body.links, groups, groups[kk]),
        )
    for side, s in _sides(body):
        key = (s.file_id, s.account)
        if key in groups:
            n = sum(1 for x, g in groups.items() if g == groups[key] and x != key)
            return _w(
                "side_has_links",
                "alias_links",
                "note",
                f"The {side} account {_who(s)} is linked to {n} other account"
                f"{'' if n == 1 else 's'}. Only this account's own messages are compared "
                "unless you tick “Include linked accounts” for this comparison.",
                "If you include them, the result rests on your link being right: the report "
                "says so. Otherwise, if a linked account holds more writing of the same "
                "kind, consider choosing it instead.",
            )
    return None


def _check_same_file(body: PlanReviewRequest) -> ReviewWarning | None:
    k = body.known
    if k.file_id != body.questioned.file_id:
        return None
    return _w(
        "same_file",
        "same_source",
        "warning",
        f"Both sides come from the same file ({k.file_id}). People writing in the same "
        "place often share topics and pick up each other's words, which can make two "
        "different writers look alike. High topic overlap raised false matches on forum "
        "posts in validation (X18); the topic check runs at compare.",
        "If you can, take the known writing from a different file or time. If not, read "
        "the topic warning in the report closely.",
        X18_TOPIC,
    )


def _check_register(body: PlanReviewRequest) -> ReviewWarning | None:
    k, q = body.known, body.questioned
    if k.writing_register == q.writing_register:
        return None
    return _w(
        "register_mismatch",
        "kind_of_writing",
        "warning",
        f"The questioned side is {_REGISTER_LABEL[q.writing_register]} and the known side is "
        f"{_REGISTER_LABEL[k.writing_register]}. People write differently in each, and the "
        "comparison is only validated within one kind of writing.",
        "Find known writing of the same kind as the questioned writing.",
    )


def _check_time_gap(body: PlanReviewRequest) -> ReviewWarning | None:
    gap = _gap_days(body.known, body.questioned)
    if gap is None or gap <= GAP_MEDIUM_DAYS:
        return None
    span = "more than 18 months" if gap > GAP_LONG_DAYS else "6 to 18 months"
    return _w(
        "time_gap",
        "dates",
        "warning",
        f"The known and questioned writing are about {_months(gap)} months apart. In exploratory "
        f"tests on email (X21) and chat (X22), writing {span} apart made the same writer "
        "look less alike: true matches were missed more often, without more false matches. "
        "A weak or inconclusive result may reflect the gap.",
        "If you have known writing from closer to the questioned period, use it or compare both.",
        X21_TIME_GAP_EMAIL,
        X22_TIME_GAP_CHAT,
    )


def _check_ai_era(body: PlanReviewRequest) -> ReviewWarning | None:
    k, q = body.known, body.questioned
    if not (k.last_message_date and q.last_message_date):
        return None
    q_after = q.last_message_date >= AI_ASSISTANTS_PUBLIC
    if (k.last_message_date >= AI_ASSISTANTS_PUBLIC) == q_after:
        return None
    later = "questioned" if q_after else "known"
    return _w(
        "ai_era",
        "dates",
        "note",
        f"Only the {later} writing is from after 30 November 2022, when AI writing "
        "assistants became widely available. AI-assisted text can make different people "
        "look alike (validation X10b). The AI-text gate runs at compare; it catches fully "
        "AI-written text reliably and light AI polishing only partly.",
        "Ask whether AI tools could have been used, and prefer known writing from the "
        "same period if you have it.",
        X10B_AI_TEXT,
    )


def _check_dates_unknown(body: PlanReviewRequest) -> ReviewWarning | None:
    k, q = body.known, body.questioned
    if _gap_days(k, q) is not None:
        return None
    missing = [
        label
        for label, x in _sides(body)
        if x.first_message_date is None or x.last_message_date is None
    ]
    ai_ran = k.last_message_date is not None and q.last_message_date is not None
    where = "both sides" if len(missing) == 2 else "one side"
    return _w(
        "dates_unknown",
        "dates",
        "note",
        f"Dates unknown on {where}: the date-gap "
        + ("check didn't run." if ai_ran else "and AI-era checks didn't run."),
        "Check the dates in the file if you can. Without them, a long gap between the "
        "writing or AI-assisted writing can't be flagged here.",
    )


def _check_quotes(body: PlanReviewRequest) -> ReviewWarning | None:
    for side, s in _sides(body):
        removed = s.file_excluded.get("quote", 0) + s.file_excluded.get("forward", 0)
        total = (s.file_n_messages or 0) + sum(s.file_excluded.values())
        if removed >= QUOTE_MIN and total and removed / total >= QUOTE_SHARE:
            return _w(
                "heavy_quote_removal",
                "cleaning",
                "warning",
                f"In {s.file_id} (the {side} side's file), {removed} of {total} messages were left "
                "out as quoted or forwarded text. What is left is the account's own writing, "
                "but quoted lines inside kept messages are also removed and are not counted here.",
                "Use the account preview to check that what is left is the account's own writing.",
            )
    return None


def _check_shared(body: PlanReviewRequest) -> ReviewWarning | None:
    for side, s in _sides(body):
        why = _shared_or_bot(s.account)
        if why:
            return _w(
                "shared_or_bot_name",
                "account_names",
                "warning",
                f"The {side} account {_who(s)} {why}. More than one person, or a program, may "
                "write under it.",
                "Check who writes under this account before relying on it as one writer.",
            )
    return None


def _check_name_pattern(body: PlanReviewRequest) -> ReviewWarning | None:
    for side, s in _sides(body):
        n = _name_pattern(s)
        if n >= NAME_PATTERN_MIN:
            return _w(
                "name_pattern",
                "account_names",
                "note",
                f"{s.file_id} has {n} accounts named like the {side} account {s.account} "
                "(the same name apart from trailing digits or marks). Numbered accounts can be "
                "automated or shared.",
                "Check whether these accounts are separate people before relying on them.",
            )
    return None


def _check_small(body: PlanReviewRequest) -> ReviewWarning | None:
    # Below the minimum is the gate's problem (the workspace blocks Compare), not a warning.
    near = [
        f"{label} {n} (minimum {minimum})"
        for label, n, minimum in (
            ("questioned", body.questioned.n_messages, body.min_questioned),
            ("known", body.known.n_messages, body.min_known),
        )
        if minimum and minimum <= n < NEAR_MINIMUM_FACTOR * minimum
    ]
    if not near:
        return None
    return _w(
        "small_side",
        "sizes",
        "note",
        f"Close to the minimum number of messages: {' and '.join(near)}. A few messages more "
        "or less, or a few that are not the writer's own, can move the result.",
        "Add more writing from the same account and period if you have it.",
    )


def _check_register_unchecked(body: PlanReviewRequest) -> ReviewWarning | None:
    for side, s in _sides(body):
        if not s.register_checked:
            return _w(
                "register_unchecked",
                "kind_of_writing",
                "note",
                f"The kind of writing of {s.file_id} ({side} side) was guessed from its format, "
                "not read from the writing. The register gate reads it at compare and stops the "
                "comparison if the two sides differ.",
                "Nothing to do now; check the kind of writing in the report.",
            )
    return None


_CHECKS: tuple[Callable[[PlanReviewRequest], ReviewWarning | None], ...] = (
    _check_links,
    _check_same_file,
    _check_register,
    _check_time_gap,
    _check_ai_era,
    _check_dates_unknown,
    _check_quotes,
    _check_shared,
    _check_name_pattern,
    _check_small,
    _check_register_unchecked,
)


def review(body: PlanReviewRequest) -> list[ReviewWarning]:
    """Every warning the fixed checks raise for this pair, in priority order. Each check raises
    at most one warning."""
    found = {w.id: w for w in (check(body) for check in _CHECKS) if w is not None}
    return [found[i] for i in _ORDER if i in found]


# ----------------------------------------------------------------------------- model phrasing

CLAIMS = re.compile(
    r"\b(?:un)?likel\w*|\bprobab\w*|\bchance\w*|\bodds\b|\bpercent\w*|%|\bconfiden\w*"
    r"|\bcertain\w*|\bdefinite\w*|\bclearly\b|\bprove\w*|\bproof\b|\bguilt\w*|\binnocen\w*"
    r"|\bsame\s+(?:person|author|writer|individual)\s+(?:is|was|wrote)|\bis\s+the\s+author\b"
    r"|\b(?:did\s+not|didn't|never)\s+write\b|\bwrote\s+(?:it|this|both)\b"
    r"|\bsafe\s+to\s+ignore|\bignore\b|\bno\s+need\b|\bnot\s+(?:a\s+)?(?:concern|important)\w*"
    r"|\bblock\w*|\bverdict\w*|\bconclusive\w*",
    re.IGNORECASE,
)
_NUM = re.compile(r"\d+")
_EXHIBIT = re.compile(r"\bE[1-9][0-9]{0,3}\b")


def check_rewording(
    ids: Sequence[str],
    originals: Mapping[str, str],
    answer: object,
    *,
    max_chars: int,
    nouns: tuple[str, str],
    extra: Callable[[str, str], list[str]] | None = None,
) -> tuple[list[str], dict[str, str], list[str]] | None:
    """Check a model's reordering and rewording of fixed lines -> (order, new texts by id,
    sorted problem codes), or None when the answer is malformed. A reworded line may only use
    numbers and exhibit ids its original holds, and makes no claims. `nouns` name the codes:
    (item, part) gives "unknown_<item>", "duplicate_<item>", "number_not_in_<part>"."""
    if not isinstance(answer, dict):
        return None
    order = answer.get("order", list(ids))
    texts = answer.get("texts", {})
    if not isinstance(order, list) or not all(isinstance(x, str) for x in order):
        return None
    if not isinstance(texts, dict):
        return None
    item, part = nouns
    problems: list[str] = []
    if any(x not in ids for x in order) or any(x not in ids for x in texts):
        problems.append(f"unknown_{item}")
    if len(set(order)) != len(order):
        problems.append(f"duplicate_{item}")
    new_text: dict[str, str] = {}
    for key, t in texts.items():
        orig = originals.get(key)
        if orig is None:
            continue
        if not isinstance(t, str) or not t.strip() or "\n" in t or len(t) > max_chars:
            problems.append("length_or_lines")
            continue
        if CLAIMS.search(t):
            problems.append("claim_language")
        if not set(_NUM.findall(t)) <= set(_NUM.findall(orig)):
            problems.append(f"number_not_in_{part}")
        if not set(_EXHIBIT.findall(t)) <= set(_EXHIBIT.findall(orig)):
            problems.append(f"exhibit_not_in_{part}")
        problems += extra(key, t) if extra else []
        new_text[key] = t.strip()
    return order, new_text, sorted(set(problems))


def apply_phrasing(
    warnings: list[ReviewWarning], answer: dict[str, Any]
) -> tuple[list[ReviewWarning], list[str]]:
    """The model's order and wording if every check passes, else the warnings unchanged and the
    reason codes. The model can't add, drop or re-level a warning."""
    ids = [w.id for w in warnings]
    by_id = {w.id: w for w in warnings}
    checked = check_rewording(
        ids,
        {w.id: w.text for w in warnings},
        answer,
        max_chars=MAX_PHRASED_CHARS,
        nouns=("warning", "warning"),
    )
    if checked is None:
        return warnings, ["malformed"]
    order, new_text, problems = checked
    if problems:
        return warnings, problems
    ordered = [x for x in order if x in by_id] + [x for x in ids if x not in order]
    return [
        by_id[x].model_copy(update={"text": new_text[x]}) if x in new_text else by_id[x]
        for x in ordered
    ], []


# ----------------------------------------------------------------------------- route


def _phraser(request: Request) -> Phraser | None:
    p: Phraser | None = getattr(request.app.state, "review_phraser", None)
    return p


review_router = APIRouter(prefix="/v1", tags=["agent"])


@review_router.post(
    "/plan-review",
    response_model=PlanReviewResponse,
    responses=error_responses(400, 404, 500),
    summary="Skeptical review of a chosen pair: warnings only, never blocks or scores",
)
def plan_review(
    body: PlanReviewRequest, phrase: Annotated[Phraser | None, Depends(_phraser)], store: Store
) -> PlanReviewResponse:
    if body.case_id is not None and store.get(body.case_id) is None:
        raise not_found()
    warnings = review(body)
    warning_ids = [w.id for w in warnings]  # deterministic order, before any rewording
    phrasing: ReviewPhrasing = "deterministic"
    rejected: list[str] = []
    if body.phrase and phrase is not None and warnings:
        try:
            answer = phrase([{"id": w.id, "text": w.text, "action": w.action} for w in warnings])
        except Exception:  # optional infrastructure: the deterministic warnings stand
            rejected = ["assistant_unavailable"]
        else:
            before = [(w.id, w.text) for w in warnings]
            if isinstance(answer, dict):
                warnings, rejected = apply_phrasing(warnings, answer)
            else:
                rejected = ["malformed"]
            # Only an answer that actually changed the order or a line's wording is labelled
            # "assistant": the agent server answers {} when it can't parse the model's reply.
            changed = [(w.id, w.text) for w in warnings] != before
            phrasing = "assistant" if changed and not rejected else "deterministic"
    if body.case_id is not None:
        try:
            store.record(
                body.case_id,
                "plan_reviewed",
                reviewed=body.source,
                known_file_id=body.known.file_id,
                questioned_file_id=body.questioned.file_id,
                warning_ids=warning_ids,
            )
        except OSError:
            raise ApiError(500, "internal_error", "Could not record the audit trail.") from None
    return PlanReviewResponse(
        warnings=warnings, phrasing=phrasing, phrasing_rejected_because=rejected
    )
