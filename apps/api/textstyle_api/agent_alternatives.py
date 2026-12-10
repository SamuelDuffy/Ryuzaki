"""POST /v1/alternatives-phrasing: assistant wording for the gate's alternatives (TASKS A5).

When the chosen pair fails a check, the workspace's deterministic `suggestAlternatives` picks up
to 3 accounts that would pass, and writes one short line for each ("in E1, crew.json, 412
messages"). This route only rewords those lines: it takes them as given, asks the optional local
model (same agent server as /v1/plan, `/phrase-alternatives`) to reword them, and
returns the model's wording only if `apply_alternatives_phrasing` accepts all of it. It never
chooses, adds, drops or reorders an alternative: the response carries exactly the ids it was
given, in the order given. An answer that changes no line is labelled `deterministic`.

The client is trusted for nothing but wording. Each line may name strings that must survive any
rewording verbatim (`keep`: the exhibit id, file name and message count), and the model may add
no number, exhibit id or file name that the line did not have. Account names are never sent:
the button that picks an alternative keeps its deterministic label. Nothing is logged.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
from collections.abc import Callable
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .agent_plan import AGENT_ENV
from .agent_review import check_rewording
from .errors import error_responses
from .transport import ReviewPhrasing

AlternativesPhraser = Callable[[str, list[dict[str, str]]], dict[str, Any]]

MAX_LINE_CHARS = 200

# Beyond the reviewer's likelihood/verdict words (CLAIMS): no identity, authorship, similarity or
# advice language in a line that only says where an account is and how much it wrote.
_IDENTITY = re.compile(
    r"\bwrote\b|\bwritten\s+by\b|\bauthor\w*|\bsame\s+(?:person|writer|author|individual|user)"
    r"|\bidentit\w*|\bidentif\w*|\bmatch\w*|\bsuspect\w*|\bcandidate\w*|\bsimilar\w*"
    r"|\bconsisten\w*|\bstyle\w*|\breliab\w*|\baccura\w*|\bbest\b|\bstrongest\b|\bideal\b"
    r"|\brecommend\w*|\bshould\b|\bmust\b",
    re.IGNORECASE,
)
# A file name with an extension (crew.json, sent.mbox, export_2.csv).
_FILE = re.compile(r"[\w\-]+\.[A-Za-z][A-Za-z0-9]{1,5}\b")


def alternatives_phraser_from_env() -> AlternativesPhraser | None:
    """The same local agent server as /v1/plan: its /extract URL with /phrase-alternatives."""
    url = os.environ.get(AGENT_ENV)
    if not url:
        return None
    phrase_url = url.rsplit("/", 1)[0] + "/phrase-alternatives"

    def call(side: str, options: list[dict[str, str]]) -> dict[str, Any]:
        body = json.dumps({"side": side, "options": options}).encode()
        req = urllib.request.Request(
            phrase_url, data=body, headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            out = json.loads(resp.read())["phrasing"]
        if not isinstance(out, dict):
            raise ValueError("phrasing must be an object")
        return out

    return call


class AlternativeLine(BaseModel):
    """One suggestion's deterministic line, as the workspace shows it. No account name."""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-z]$", description="Opaque id (a, b, c), in the fixed order.")
    text: str = Field(min_length=1, max_length=MAX_LINE_CHARS)
    keep: list[Annotated[str, Field(min_length=1, max_length=MAX_LINE_CHARS)]] = Field(
        default_factory=list,
        max_length=5,
        description="Parts of `text` any rewording must keep verbatim (exhibit id, file, count).",
    )

    @model_validator(mode="after")
    def _keep_is_in_text(self) -> AlternativeLine:
        if any(k not in self.text for k in self.keep):
            raise ValueError("every keep string must appear in text")
        return self


class AlternativesPhrasingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    side: Literal["known", "questioned"] = Field(
        description="Which side the alternatives would replace."
    )
    options: list[AlternativeLine] = Field(min_length=1, max_length=3)

    @model_validator(mode="after")
    def _unique_ids(self) -> AlternativesPhrasingRequest:
        if len({o.id for o in self.options}) != len(self.options):
            raise ValueError("option ids must be unique")
        return self


class PhrasedLine(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    text: str


class AlternativesPhrasingResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    options: list[PhrasedLine] = Field(
        description="Exactly the ids given, always in the fixed ranking (the model can't reorder)."
    )
    phrasing: ReviewPhrasing
    phrasing_rejected_because: list[str] = Field(default_factory=list)
    note: str = (
        "Wording only: the alternatives come from fixed checks. The assistant can't add, drop or "
        "change one."
    )


def apply_alternatives_phrasing(
    options: list[AlternativeLine], answer: dict[str, Any]
) -> tuple[list[PhrasedLine], list[str]]:
    """The model's wording (never its order) if every check passes, else the lines unchanged
    and the reason codes. A line the model leaves out keeps its deterministic wording."""
    plain = [PhrasedLine(id=o.id, text=o.text) for o in options]
    by_id = {o.id: o for o in options}

    def line_checks(oid: str, t: str) -> list[str]:
        orig = by_id[oid]
        return [
            code
            for code, bad in (
                ("claim_language", bool(_IDENTITY.search(t))),
                ("file_not_in_line", not set(_FILE.findall(t)) <= set(_FILE.findall(orig.text))),
                ("fact_dropped", any(k not in t for k in orig.keep)),
            )
            if bad
        ]

    checked = check_rewording(
        [o.id for o in options],
        {o.id: o.text for o in options},
        answer,
        max_chars=MAX_LINE_CHARS,
        nouns=("item", "line"),
        extra=line_checks,
    )
    if checked is None:
        return plain, ["malformed"]
    _, new_text, problems = checked
    if problems:
        return plain, problems
    # The fixed ranking always stands: an order from the model is checked but not used.
    return [PhrasedLine(id=o.id, text=new_text.get(o.id, o.text)) for o in options], []


def _phraser(request: Request) -> AlternativesPhraser | None:
    p: AlternativesPhraser | None = getattr(request.app.state, "alternatives_phraser", None)
    return p


alternatives_router = APIRouter(prefix="/v1", tags=["agent"])


@alternatives_router.post(
    "/alternatives-phrasing",
    response_model=AlternativesPhrasingResponse,
    responses=error_responses(400, 500),
    summary="Assistant wording for the gate's alternatives: reword only, fixed order",
)
def alternatives_phrasing(
    body: AlternativesPhrasingRequest,
    phrase: Annotated[AlternativesPhraser | None, Depends(_phraser)],
) -> AlternativesPhrasingResponse:
    plain = [PhrasedLine(id=o.id, text=o.text) for o in body.options]
    if phrase is None:  # assistant off: the deterministic lines, labelled as such
        return AlternativesPhrasingResponse(options=plain, phrasing="deterministic")
    try:
        answer = phrase(body.side, [{"id": o.id, "text": o.text} for o in body.options])
    except Exception:  # optional infrastructure: the deterministic lines stand
        return AlternativesPhrasingResponse(
            options=plain,
            phrasing="deterministic",
            phrasing_rejected_because=["assistant_unavailable"],
        )
    lines, rejected = apply_alternatives_phrasing(body.options, answer)
    # Only a line the assistant actually changed makes the answer "assistant" wording: an empty
    # or echoed answer (the agent server returns {} when it can't parse the model) is not.
    changed = any(new.text != old.text for new, old in zip(lines, plain, strict=True))
    return AlternativesPhrasingResponse(
        options=lines,
        phrasing="assistant" if changed and not rejected else "deterministic",
        phrasing_rejected_because=rejected,
    )
