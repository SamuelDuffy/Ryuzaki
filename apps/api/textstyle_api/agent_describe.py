"""POST /v1/describe: one sentence about a case file, written by the local model from its facts.

Only facts are sent to the model: format, kind of writing, how many accounts, message counts and
the date range. No account names, file names or message text (they aren't fields of the request,
which forbids extra fields). The model's sentence is checked deterministically here and replaced
by a template sentence (`source: "template"`) when it fails any check:

- one sentence, at most MAX_SENTENCE_CHARS, no line breaks;
- every number in it (digits or number words) appears in the facts, and every month it names is
  a month of the date range;
- no claims about authorship, likelihood, identity or style (BANNED).

The sentence describes the file, not the comparison. Nothing is logged.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
from collections.abc import Callable
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from .agent_plan import AGENT_ENV
from .errors import ApiError, error_responses

Describer = Callable[[dict[str, object]], str]
MAX_SENTENCE_CHARS = 220
_LABEL = r"^[A-Za-z0-9 ().,'/-]+$"


def describer_from_env() -> Describer | None:
    """The same local agent server as /v1/plan: TEXTSTYLE_AGENT_URL ends in /extract and the
    describe route sits next to it (/describe)."""
    url = os.environ.get(AGENT_ENV)
    if not url:
        return None
    describe_url = url.rsplit("/", 1)[0] + "/describe"

    def call(facts: dict[str, object]) -> str:
        body = json.dumps({"facts": facts}).encode()
        req = urllib.request.Request(
            describe_url, data=body, headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            out = json.loads(resp.read())["sentence"]
        if not isinstance(out, str):
            raise ValueError("sentence must be a string")
        return out

    return call


class FileFacts(BaseModel):
    """What the workspace already shows about a file. Counts only: no names, no text."""

    model_config = ConfigDict(extra="forbid")
    format: str = Field(min_length=1, max_length=60, pattern=_LABEL, examples=["WhatsApp export"])
    kind_of_writing: str = Field(min_length=1, max_length=60, pattern=_LABEL)
    kind_of_writing_checked: bool = Field(
        description="True when the register gate read the writing; false when guessed from the "
        "format."
    )
    n_accounts: int = Field(ge=0, le=1_000_000)
    n_messages: int = Field(ge=0, le=100_000_000)
    account_message_counts: list[Annotated[int, Field(ge=0, le=100_000_000)]] = Field(
        max_length=200, description="Messages per account, largest first (no names)."
    )
    first_message_date: date | None = None
    last_message_date: date | None = None


class DescribeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    facts: FileFacts


class DescribeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sentence: str
    source: Literal["assistant", "template"] = Field(
        description="assistant: written by the local model and passed every check. template: "
        "the model's sentence failed a check, so a fixed sentence built from the facts is "
        "returned instead (not written by the assistant)."
    )
    rejected_because: list[str] = Field(
        default_factory=list, description="Which checks the model's sentence failed (codes)."
    )


_NUMBER_WORDS = {
    w: i
    for i, w in enumerate(
        [
            "zero",
            "one",
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
            "thirteen",
            "fourteen",
            "fifteen",
            "sixteen",
            "seventeen",
            "eighteen",
            "nineteen",
            "twenty",
        ]
    )
}
_NUMBER_WORDS.update(
    {"thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80}
)
_NUMBER_WORDS.update({"ninety": 90, "hundred": 100, "thousand": 1000, "million": 1_000_000})
_NUMBER_WORDS.update({"dozen": 12, "single": 1, "both": 2, "pair": 2, "couple": 2})
_MONTHS = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]
_WEEKDAYS = r"monday|tuesday|wednesday|thursday|friday|saturday|sunday"
BANNED = re.compile(
    r"\b(?:un)?likel\w*|\bprobab\w*|\bpossib\w*|\bchance\w*|\bodds\b|\bpercent\w*|%"
    r"|\bconfiden\w*|\bcertain\w*|\bsame\s+(?:author|person|writer|individual|people|user)"
    r"|\bauthor\w*|\bwrote\b|\bwritten\b|\bwriters?\b|\bidentit\w*|\bidentif\w*|\bmatch\w*"
    r"|\bsuspect\w*|\bguilt\w*|\balias\w*|\balt\b|\bsock\s*puppet\w*|\bimpersonat\w*"
    r"|\bstyle\w*|\btone\b|\bsuggest\w*|\bindicat\w*|\bevidence\w*|\bprove\w*|\bproof\b"
    r"|\bgenuine\w*|\bfake\w*|\bforg\w*|\bdeceiv\w*|\bdecept\w*|\blie[sd]?\b|\bliar\w*"
    rf"|\b(?:{_WEEKDAYS})\b",
    re.IGNORECASE,
)
_DIGITS = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")
_SENTENCE_END = re.compile(r"[.!?](?=\s|$)")


def _allowed_numbers(f: FileFacts) -> set[int]:
    nums = {f.n_accounts, f.n_messages, *f.account_message_counts}
    for d in (f.first_message_date, f.last_message_date):
        if d is not None:
            nums |= {d.year, d.month, d.day}
    return nums


def _allowed_months(f: FileFacts) -> set[str]:
    return {
        _MONTHS[d.month - 1] for d in (f.first_message_date, f.last_message_date) if d is not None
    }


_FENCE = re.compile(r"^```[A-Za-z]*[ \t]*\n(.*?)\n?```$", re.DOTALL)


def clean_sentence(out: str) -> str:
    """The model's reply without harmless wrapping: surrounding whitespace, one code fence
    (```...```), and surrounding backticks or straight / curly double quotes. Nothing inside
    the sentence is changed; `check_sentence` then checks it in full."""
    s = out.strip()
    fenced = _FENCE.match(s)
    if fenced:
        s = fenced.group(1).strip()
    return s.strip('`"“”').strip()


def check_sentence(text: str, facts: FileFacts) -> list[str]:
    """Reason codes the sentence fails (empty = accepted). Deterministic, no model."""
    problems: list[str] = []
    s = text.strip()
    if not s or "\n" in s or len(s) > MAX_SENTENCE_CHARS:
        problems.append("length_or_lines")
    if not s.endswith(".") or len(_SENTENCE_END.findall(s)) != 1:
        problems.append("not_one_sentence")
    if BANNED.search(s):
        problems.append("claim_language")
    allowed = _allowed_numbers(facts)
    for tok in _DIGITS.findall(s):
        if "." in tok or int(tok.replace(",", "")) not in allowed:
            problems.append("number_not_in_facts")
            break
    else:
        words = re.findall(r"[a-z]+", s.lower())
        if any(w in _NUMBER_WORDS and _NUMBER_WORDS[w] not in allowed for w in words):
            problems.append("number_not_in_facts")
    months = set(re.findall(r"\b(?:" + "|".join(_MONTHS) + r")\b", s))
    if months - _allowed_months(facts):
        problems.append("date_not_in_facts")
    return problems


def _day(d: date) -> str:
    return f"{d.day} {_MONTHS[d.month - 1]} {d.year}"


def template_sentence(f: FileFacts) -> str:
    """The fixed sentence used when the model's sentence fails a check."""
    acc = f"{f.n_accounts} account{'' if f.n_accounts == 1 else 's'}"
    msg = f"{f.n_messages} message{'' if f.n_messages == 1 else 's'}"
    span = ""
    if f.first_message_date and f.last_message_date:
        span = f" from {_day(f.first_message_date)} to {_day(f.last_message_date)}"
    how = "read from the writing" if f.kind_of_writing_checked else "guessed from the format"
    return f"{f.format} with {acc} and {msg}{span}; kind of writing: {f.kind_of_writing} ({how})."


def _describer(request: Request) -> Describer | None:
    d: Describer | None = request.app.state.describer
    return d


describe_router = APIRouter(prefix="/v1", tags=["agent"])


@describe_router.post(
    "/describe",
    response_model=DescribeResponse,
    responses=error_responses(400, 503),
    summary="One sentence about a case file from its facts, written by the local assistant",
)
def describe(
    body: DescribeRequest, model: Annotated[Describer | None, Depends(_describer)]
) -> DescribeResponse:
    if model is None:
        raise ApiError(
            503, "agent_unavailable", "No local agent is configured (TEXTSTYLE_AGENT_URL)."
        )
    try:
        out = model(body.facts.model_dump(mode="json"))
    except Exception:  # optional infrastructure; fail closed
        raise ApiError(503, "agent_unavailable", "The local agent did not answer.") from None
    sentence = clean_sentence(out)
    problems = check_sentence(sentence, body.facts)
    if problems:
        return DescribeResponse(
            sentence=template_sentence(body.facts), source="template", rejected_because=problems
        )
    return DescribeResponse(sentence=sentence, source="assistant")
