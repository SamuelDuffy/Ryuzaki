"""POST /v1/plan: turn a plain-English request into a PROPOSED action for the examiner to approve.

The local extraction model (agent/server.py, reached via TEXTSTYLE_AGENT_URL) only reads the
request. Everything that decides anything is deterministic and runs here:
`agent_tools.resolve` (exact account names, files, A/B order), the scope guard (search / rank /
find-alts requests are refused whatever the model says; forensic-scope.md) and `validate`.
The endpoint never runs a comparison: the client shows the plan and the examiner submits
/v1/comparisons themselves. Request text is never logged.
"""

from __future__ import annotations

import json
import os
import urllib.request
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from . import agent_tools
from .errors import ApiError, error_responses

AGENT_ENV = "TEXTSTYLE_AGENT_URL"
Extractor = Callable[[str, list[str]], dict[str, Any]]


def extractor_from_env() -> Extractor | None:
    url = os.environ.get(AGENT_ENV)
    if not url:
        return None

    def call(request: str, files: list[str]) -> dict[str, Any]:
        body = json.dumps({"request": request, "files": files}).encode()
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            out: dict[str, Any] = json.loads(resp.read())["extraction"]
        return out

    return call


class PlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request: str = Field(min_length=1, max_length=2000)
    files: dict[str, list[str]] = Field(
        description="Case files and the accounts found in each (from /v1/parse-preview)."
    )


class PlanResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    proposed_tool: str
    proposed_args: dict[str, Any]
    requires_approval: bool = True
    note: str


def _extractor(request: Request) -> Extractor | None:
    ext: Extractor | None = request.app.state.extractor
    return ext


_NOTES = {
    "compare_accounts": "Review the plan, then submit it as a comparison.",
    "list_accounts": "Lists the accounts in the chosen files.",
    "propose_alias_merge": "Confirm that these names are one person before merging.",
    "refuse": "This request is outside what the tool does.",
    "ask_clarification": "More information is needed.",
}

plan_router = APIRouter(prefix="/v1", tags=["agent"])


@plan_router.post(
    "/plan",
    response_model=PlanResponse,
    responses=error_responses(400, 503),
    summary="Propose an action from a plain-English request (never executes it)",
)
def plan(
    body: PlanRequest, extract: Annotated[Extractor | None, Depends(_extractor)]
) -> PlanResponse:
    if not body.files or any(not isinstance(v, list) for v in body.files.values()):
        raise ApiError(400, "malformed_request", "files must map file names to account lists.")
    # The scope guard is deterministic, so it refuses before (and without) the model: a
    # population-search request is refused the same way whether or not the agent is running.
    if agent_tools.guard_refusal(body.request):
        call = agent_tools.resolve({}, body.request, body.files)
        return PlanResponse(
            proposed_tool=call["tool"], proposed_args=call["args"], note=_NOTES[call["tool"]]
        )
    if extract is None:
        raise ApiError(
            503, "agent_unavailable", "No local agent is configured (TEXTSTYLE_AGENT_URL)."
        )
    try:
        extraction = extract(body.request, sorted(body.files))
    except Exception:  # the model server is optional infrastructure; fail closed
        raise ApiError(503, "agent_unavailable", "The local agent did not answer.") from None
    call = agent_tools.resolve(extraction, body.request, body.files)
    problems = agent_tools.validate(call, body.files)
    if problems:  # should not happen: resolve only emits valid calls; fail closed
        call = {
            "tool": "ask_clarification",
            "args": {"question": "Could you rephrase the request?"},
        }
    return PlanResponse(
        proposed_tool=call["tool"], proposed_args=call["args"], note=_NOTES[call["tool"]]
    )
