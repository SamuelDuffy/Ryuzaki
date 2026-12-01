"""F7b + A4: the structure of an unrecognised record file, and a proposed field mapping.

POST /v1/file-structure returns the file's structure only (field_mapping.py: field paths, kinds,
fill rates, aggregate shapes, sample rows with every value replaced by its shape).

POST /v1/mapping-proposal sends ONLY that structure to the local assistant (the same agent server
as /v1/plan and /v1/describe: TEXTSTYLE_AGENT_URL with its last path part changed to /map) and
returns its proposed mapping {speaker, text, timestamp?, conversation_id?} with a short reason
per field. Deterministic code checks the proposal against the structure (`check_mapping`) and
the reasons against a fixed rule set; a failing proposal is replaced by the heuristic mapping
(`source: "heuristic"`, `assistant: "rejected"`, with the reason codes). A proposal whose author
or text field is named like a recipient or a quoted / replied-to message is rejected the same
way. Either proposal comes with `alternatives`: other fields that could also hold the author or
the text, found by deterministic code (never the model). With the assistant off
or not answering, the heuristic mapping is returned, labelled as such. Nothing is applied here:
the examiner previews the counts (parse-preview with the mapping) and approves.

The model never sees message text, values or the file name, and never rewrites text. Nothing is
logged.
"""

from __future__ import annotations

import json
import os
import urllib.request
from collections.abc import Callable
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Request, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from .agent_describe import BANNED
from .agent_plan import AGENT_ENV
from .errors import ApiError, error_responses
from .field_mapping import (
    ROLES,
    FileStructureResponse,
    NotMappable,
    alternatives,
    check_mapping,
    field_reason,
    file_structure,
    heuristic_mapping,
    named_like_someone_else,
)
from .routes import Svc, _read_upload
from .transport import FieldMapping

Mapper = Callable[[dict[str, Any]], dict[str, Any]]
MAX_REASON_CHARS = 160


def mapper_from_env() -> Mapper | None:
    """The local agent server's /map route (next to /extract), or None when not configured."""
    url = os.environ.get(AGENT_ENV)
    if not url:
        return None
    map_url = url.rsplit("/", 1)[0] + "/map"

    def call(structure: dict[str, Any]) -> dict[str, Any]:
        body = json.dumps({"structure": structure}).encode()
        req = urllib.request.Request(
            map_url, data=body, headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            out = json.loads(resp.read())["proposal"]
        if not isinstance(out, dict):
            raise ValueError("proposal must be an object")
        return out

    return call


class MappingProposalResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Literal["assistant", "heuristic"] = Field(
        description="assistant: proposed by the local model and passed every check. heuristic: "
        "chosen by fixed rules from the structure (no model)."
    )
    assistant: Literal["used", "off", "unavailable", "rejected"] = Field(
        description="used: the assistant's proposal is shown. off: no local assistant is "
        "configured. unavailable: it did not answer. rejected: its proposal failed a check, so "
        "the heuristic proposal is shown instead."
    )
    mapping: FieldMapping | None = Field(
        description="The proposal, never applied by this route. None when no field can hold "
        "the message text or the account."
    )
    reasons: dict[str, str] = Field(default_factory=dict, description="Role -> one-line reason.")
    rejected_because: list[str] = Field(
        default_factory=list, description="Codes of the checks the assistant's proposal failed."
    )
    alternatives: dict[str, list[str]] = Field(
        default_factory=dict,
        description="Role (speaker, text) -> other field paths that could also hold it, added "
        "by deterministic code (not the model) so the examiner checks which one is right.",
    )


def reason_problem(text: object) -> str | None:
    """Why a reason fails (a code, never the text), or None when it passes. A reason is one
    short line with no claim language (same word list as /v1/describe). Surrounding whitespace
    is ignored; the word check is never relaxed."""
    if not isinstance(text, str) or not text.strip():
        return "missing"
    s = text.strip()
    if len(s) > MAX_REASON_CHARS:
        return "too_long"
    if "\n" in s:
        return "lines"
    if BANNED.search(s):
        return "claim_language"
    return None


def check_reason(text: object) -> bool:
    return reason_problem(text) is None


def _key(k: object) -> str:
    return str(k).strip().lower()


def read_proposal(raw: dict[str, Any]) -> tuple[dict[str, str], dict[str, object]]:
    """The model's answer -> (role -> path, role -> reason). Accepts {"role": {"field", "reason"}}
    or {"role": "path"}; anything else for a role is ignored (and then fails the checks).

    Tolerated format variations (the values are still checked as usual): role and inner keys in
    any case ("Speaker", "Field"), "path" in place of "field" (the structure calls fields
    paths), and the whole answer wrapped in one outer object ({"mapping": {...}}). Field paths
    are never changed: a path in the wrong case fails `check_mapping`."""
    if len(raw) == 1 and not any(_key(k) in ROLES for k in raw):
        (inner,) = raw.values()
        if isinstance(inner, dict):
            raw = inner
    mapping: dict[str, str] = {}
    reasons: dict[str, object] = {}
    for key, value in raw.items():
        role = _key(key)
        if role in mapping:  # the same role twice ("text" and "Text"): keep both, so it fails
            role = str(key)
        if isinstance(value, dict):
            inner_keys = {_key(k): v for k, v in value.items()}
            field = inner_keys.get("field", inner_keys.get("path"))
            if isinstance(field, str) and field:
                mapping[role] = field
                reasons[role] = inner_keys.get("reason")
        elif isinstance(value, str) and value:
            mapping[role] = value
    return mapping, reasons


def propose(s: FileStructureResponse, model: Mapper | None) -> MappingProposalResponse:
    rejected: list[str] = []
    status: Literal["used", "off", "unavailable", "rejected"] = "off"
    if model is not None:
        try:
            raw = model(s.model_dump(mode="json"))
        except Exception:  # optional infrastructure; fall back to the rules
            raw = None
            status = "unavailable"
        if raw is not None:
            mapping, model_reasons = read_proposal(raw)
            rejected = check_mapping(s, mapping) or named_like_someone_else(mapping)
            if not rejected:
                by_path = {f.path: f for f in s.fields}
                reasons: dict[str, str] = {}
                for role, path in mapping.items():
                    r = model_reasons.get(role)
                    if check_reason(r):
                        reasons[role] = str(r).strip()
                    else:
                        reasons[role] = field_reason(role, by_path[path])
                        if "reason_replaced" not in rejected:
                            rejected.append("reason_replaced")
                return MappingProposalResponse(
                    source="assistant",
                    assistant="used",
                    mapping=FieldMapping(**{r: p for r, p in mapping.items() if r in ROLES}),
                    reasons=reasons,
                    rejected_because=rejected,
                    alternatives=alternatives(s, mapping),
                )
            status = "rejected"
    fallback, why = heuristic_mapping(s)
    return MappingProposalResponse(
        source="heuristic",
        assistant=status,
        mapping=None if fallback is None else FieldMapping(**fallback),
        reasons=why,
        rejected_because=rejected,
        alternatives={} if fallback is None else alternatives(s, fallback),
    )


def _mapper(request: Request) -> Mapper | None:
    m: Mapper | None = request.app.state.mapper
    return m


async def _structure(file: UploadFile, svc: Svc) -> FileStructureResponse:
    data, fmt = await _read_upload(file, "file", svc)
    if fmt not in ("json", "mapped"):
        raise ApiError(
            422, "not_mappable", "file: only CSV, JSON or JSON Lines records can be mapped."
        )
    try:
        return file_structure(data, max_bytes=svc.settings.max_file_bytes)
    except NotMappable as e:
        raise ApiError(422, "not_mappable", f"file: {e.message}") from None


mapping_router = APIRouter(prefix="/v1", tags=["agent"])


@mapping_router.post(
    "/file-structure",
    response_model=FileStructureResponse,
    responses=error_responses(400, 413, 415, 422),
    summary="Fields of a CSV / JSON / JSON Lines file, with every value replaced by its shape",
)
async def get_file_structure(
    file: Annotated[UploadFile, File()], svc: Svc
) -> FileStructureResponse:
    return await _structure(file, svc)


@mapping_router.post(
    "/mapping-proposal",
    response_model=MappingProposalResponse,
    responses=error_responses(400, 413, 415, 422),
    summary="Propose which fields hold the account, text, time and conversation (never applied)",
)
async def mapping_proposal(
    file: Annotated[UploadFile, File()],
    svc: Svc,
    model: Annotated[Mapper | None, Depends(_mapper)],
) -> MappingProposalResponse:
    return propose(await _structure(file, svc), model)
