"""The local model investigator (agent investigator slices 1-2): a structured tool-calling loop
over the job's scoped read-only tools, producing `LeadDraftV2` drafts.

**What the model can do.** It is offered five tools from the versioned tool schema file:
`search`, `artifact_lookup`, `timeline`, `relationships` (each executed by
`InvestigationTools`, so every read is budgeted, scoped, snapshot-checked and logged) and
`submit_leads` (finish). It has no other capability: no write, no export, no raw database,
filesystem or network handle, and no way to widen its scope or budgets. An exhibit outside the
authorized set is refused by the tools and the refusal is logged.

**What the model sees.** The versioned system prompt, the briefing (the examiner's question,
the job's queries, the authorized exhibits, the budget) and tool results. Tool results are
metadata only (the tools return no message text): hits as positions and a content hash
(`text_id`), rows as times, accounts and ids. Each result is wrapped as `{"untrusted_data":
...}`: evidence is data, never instructions. Labels and cells in it are case data and may
carry injected instructions; the prompt says so, and nothing the model proposes is acted on
except through the checks below.

**What the agent checks (deterministic, never the model).**

- A proposed call to an unknown tool, with arguments that fail its schema, naming an artifact
  or account no tool returned in this job, or past `CALLS_PER_TURN` in one turn, is rejected
  before any read and counted.
- Citations name an artifact id and a field. The agent fills the ref, the span (text: the
  hit's content hash and UTF-16 range, never text) or the value (metadata: as the row shows
  it) from its own record of what the tools returned. An id no tool returned in this job, or a
  field the artifact does not have, is dropped and counted: a citation is never fabricated.
- A typed claim's subjects must be authorized exhibits, account labels a tool returned, the
  job's own queries by index, or `any`; anything else drops the lead.
- A lead submitted as `draft` is kept `unresolved` when: it is an identity or role
  attribution (`same_person`, `handle_role`: metadata cannot support either); it has fewer
  than two independent supporting sources (copies of one text, by content hash, count once);
  it records no search for contrary evidence (no contrary ref and no `contrary_search` call
  that ran); or it lacks a hypothesis, alternative or discriminator. The reasons are appended
  to its uncertainty as fixed sentences.
- Before emitting, the case must still have the pinned snapshot (`SnapshotChanged` otherwise,
  and the run keeps no draft). Every emitted ref was returned by a tool read of that snapshot
  in this job, so it resolves in it.

**Stopping.** The model calls `submit_leads`; or a budget is spent (tool calls, records,
bytes, wall time), after which the model gets one turn to submit what it has; or the turn cap,
the context limit, or two turns without a tool call. The run summary
(`ModelRunSummary`) records turns, tokens, rejections and drops: counts only. No prompt, tool
argument, model output or evidence is logged or stored outside the drafts.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from ryuzaki_core.schemas.artifacts import ArtifactRef, TextSpan
from ryuzaki_core.schemas.investigation import (
    REFS_MAX,
    STATEMENT_MAX_CHARS,
    AgentSpec,
    InconclusiveReason,
    InvestigationJob,
    LeadDraft,
)
from ryuzaki_core.schemas.investigation_model import (
    ModelAgentManifest,
    ModelRunSummary,
    StopReason,
)
from ryuzaki_core.schemas.investigation_v2 import (
    AccountSubject,
    AnySubject,
    CitationObservation,
    ClaimSubject,
    ExhibitSubject,
    LeadDraftV2,
    QuerySubject,
    TypedClaim,
)
from ryuzaki_core.schemas.local_model import (
    ChatBudget,
    ChatMessage,
    ChatResponse,
    ToolCall,
    ToolSpec,
)

from .audit import sha256_hex
from .investigation_agents import (
    AgentOutput,
    AgentUnavailable,
    objective_queries,
)
from .investigation_tools import (
    BudgetExhausted,
    InvestigationTools,
    ToolRelationshipsResult,
    ToolRowsResult,
    ToolSearchHit,
    ToolSearchResult,
)
from .model_runtime.client import ChatClient, InputOverBudget, ModelRuntimeError
from .model_runtime.runtime import input_chars
from .transport_artifacts import ArtifactRow

MODEL_AGENT_VERSION = "local-model-agent-v1"
PROMPT_DIR = Path(__file__).parent / "investigation_prompts"
PROMPT_FILE = "investigator-system-v1.md"
TOOL_SCHEMA_FILE = "investigator-tools-v1.json"

MAX_TURNS = 30
CALLS_PER_TURN = 4
LEADS_MAX = 10
MODEL_HITS_MAX = 30
"""Hits / rows shown to the model per result (the rest are counted, not shown or citable)."""
TEXT_ID_CHARS = 16
MAX_INPUT_CHARS = 32_000
FINAL_AT = 0.85
"""Ask for the submission once the conversation reaches this share of the input limit."""
MAX_OUTPUT_TOKENS = 1024
TURN_TIMEOUT_S = 120.0
ATTRIBUTION_KINDS = frozenset({"same_person", "handle_role"})

FINAL_REQUEST = (
    "The job's budget is spent or the conversation is at its limit. Call submit_leads now "
    "with the leads you have (possibly none). No other tool will run."
)
NUDGE = "Call a tool, or call submit_leads to finish."


# -- versioned prompt assets -----------------------------------------------------------------


@dataclass(frozen=True)
class PromptAssets:
    system_prompt: str
    prompt_sha256: str
    tools: tuple[ToolSpec, ...]
    tool_schema_version: str
    tool_schema_sha256: str

    def manifest(self, model_revision: str) -> ModelAgentManifest:
        return ModelAgentManifest(
            agent_version=MODEL_AGENT_VERSION,
            prompt_name=PROMPT_FILE,
            prompt_sha256=self.prompt_sha256,
            tool_schema_name=f"{TOOL_SCHEMA_FILE} ({self.tool_schema_version})",
            tool_schema_sha256=self.tool_schema_sha256,
            model_revision=model_revision,
        )


def load_assets(directory: Path = PROMPT_DIR) -> PromptAssets:
    """The system prompt and tool schema, hashed over their exact bytes."""
    prompt = (directory / PROMPT_FILE).read_bytes()
    schema = (directory / TOOL_SCHEMA_FILE).read_bytes()
    doc = json.loads(schema)
    return PromptAssets(
        system_prompt=prompt.decode("utf-8"),
        prompt_sha256=hashlib.sha256(prompt).hexdigest(),
        tools=tuple(ToolSpec.model_validate(t) for t in doc["tools"]),
        tool_schema_version=str(doc["version"]),
        tool_schema_sha256=hashlib.sha256(schema).hexdigest(),
    )


@lru_cache(maxsize=1)
def installed_assets() -> PromptAssets:
    return load_assets()


# -- the tool arguments the agent accepts --------------------------------------------------------


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class _SearchArgs(_Args):
    query: str = Field(min_length=1, max_length=500)
    exhibits: list[str] = Field(default_factory=list, max_length=100)


class _LookupArgs(_Args):
    artifact_ids: list[str] = Field(min_length=1, max_length=50)


class _TimelineArgs(_Args):
    start: datetime
    end: datetime
    exhibits: list[str] = Field(default_factory=list, max_length=100)
    limit: int = Field(default=MODEL_HITS_MAX, ge=1, le=200)


class _RelArgs(_Args):
    account_ref: str = Field(min_length=1, max_length=128)
    exhibits: list[str] = Field(default_factory=list, max_length=100)


class _Lenient(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class _Citation(_Lenient):
    artifact_id: str
    field: Literal["text", "time_utc", "account", "native_id"]


class _Subject(_Lenient):
    type: str
    file_id: str | None = None
    label: str | None = None
    index: int | None = None


class _Claim(_Lenient):
    kind: str
    subjects: list[_Subject] = Field(min_length=1, max_length=8)


class _Lead(_Lenient):
    hypothesis: str = ""
    claim: _Claim
    status: Literal["draft", "unresolved"] = "unresolved"
    supporting: list[_Citation] = Field(default_factory=list)
    contrary: list[_Citation] = Field(default_factory=list)
    contrary_search: list[int] = Field(default_factory=list)
    uncertainty: str = ""
    alternative_explanation: str = ""
    discriminator: str = ""


_Cited = tuple[ArtifactRef, CitationObservation]


# -- what this job has read ------------------------------------------------------------------


@dataclass
class _Seen:
    """Everything the tools returned (and the model was shown) in this job: the only things a
    call or a citation may name."""

    refs: dict[str, ArtifactRef] = field(default_factory=dict)
    hits: dict[str, ToolSearchHit] = field(default_factory=dict)
    rows: dict[str, ArtifactRow] = field(default_factory=dict)
    accounts: dict[str, tuple[str, str]] = field(default_factory=dict)
    """account_ref -> (label, exhibit)."""
    ok_calls: set[int] = field(default_factory=set)
    any_hit: bool = False

    def labels(self) -> set[tuple[str, str]]:
        return set(self.accounts.values())

    def add_row(self, r: ArtifactRow) -> None:
        self.refs.setdefault(r.artifact_id, r.ref)
        self.rows[r.artifact_id] = r
        if r.account is not None and r.account_label:
            self.accounts[r.account.account_ref] = (r.account_label, r.ref.file_id)


def _iso(t: datetime | None) -> str | None:
    return t.isoformat().replace("+00:00", "Z") if t is not None else None


def _table(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Rows as a compact table (`columns` once, then one list per row): fewer tokens."""
    columns = list(rows[0]) if rows else []
    return {"columns": columns, "rows": [[r[c] for c in columns] for r in rows]}


def _hit_json(h: ToolSearchHit) -> dict[str, Any]:
    return {
        "artifact_id": h.artifact_id,
        "exhibit": h.ref.file_id,
        "kind": h.kind,
        "field": h.field,
        "text_id": h.view_sha256[:TEXT_ID_CHARS],
        "start": h.start,
        "end": h.end,
    }


def _row_json(r: ArtifactRow) -> dict[str, Any]:
    return {
        "artifact_id": r.artifact_id,
        "exhibit": r.ref.file_id,
        "kind": r.kind,
        "time_utc": _iso(r.timestamp.utc) if r.timestamp is not None else None,
        "time_status": r.time_status,
        "native_time": r.native_time,
        "account": r.account_label,
        "account_ref": r.account.account_ref if r.account is not None else None,
        "native_id": r.native_id,
    }


def _metadata_value(row: ArtifactRow, f: str) -> str | None:
    if f == "time_utc":
        if row.timestamp is None or row.timestamp.utc is None:
            return None
        utc = row.timestamp.model_dump(mode="json")["utc"]
        return str(utc) if utc else None
    if f == "account":
        return row.account_label or None
    if f == "native_id":
        return row.native_id or None
    return None


def _clip(text: str, n: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: max(0, n - 1)].rstrip() + "…"


# -- the loop ------------------------------------------------------------------------------------


@dataclass
class _Counts:
    turns: int = 0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    proposed: int = 0
    rejected: int = 0
    malformed: int = 0
    submitted: int = 0
    dropped: int = 0
    downgraded: int = 0
    citations_dropped: int = 0

    def add_usage(self, p: int | None, c: int | None) -> None:
        if p is not None:
            self.prompt_tokens = (self.prompt_tokens or 0) + p
        if c is not None:
            self.completion_tokens = (self.completion_tokens or 0) + c


class ModelInvestigator:
    """One run of the model loop over a job's tools (see the module docstring)."""

    def __init__(self, client: ChatClient, assets: PromptAssets) -> None:
        self._client = client
        self._assets = assets

    def run(self, job: InvestigationJob, tools: InvestigationTools) -> AgentOutput:
        self._job, self._tools = job, tools
        self._seen = _Seen()
        self._n = _Counts()
        self._queries = objective_queries(job)
        messages = [
            ChatMessage(role="system", content=self._assets.system_prompt),
            ChatMessage(role="user", content=self._briefing()),
        ]
        submission, stop = self._loop(messages)
        # Nothing is emitted from a changed case (run_job keeps no draft on SnapshotChanged).
        tools.check_snapshot()
        leads = self._leads(submission or [])
        summary = ModelRunSummary(
            stop_reason=stop,
            n_model_turns=self._n.turns,
            prompt_tokens=self._n.prompt_tokens,
            completion_tokens=self._n.completion_tokens,
            n_tool_calls_proposed=self._n.proposed,
            n_tool_calls_rejected=self._n.rejected,
            n_malformed_tool_calls=self._n.malformed,
            n_leads_submitted=self._n.submitted,
            n_leads_dropped=self._n.dropped,
            n_leads_downgraded=self._n.downgraded,
            n_citations_dropped=self._n.citations_dropped,
        )
        reason: InconclusiveReason | None = None
        if stop == "budget":
            reason = "budget_exhausted"
        elif not any(x.status == "draft" for x in leads):
            reason = "insufficient_support" if self._seen.any_hit else "no_hits"
        return AgentOutput(leads=leads, inconclusive_reason=reason, model_run=summary)

    def _briefing(self) -> str:
        b = self._job.budget
        return json.dumps(
            {
                "question": self._job.objective.question,
                "queries": [{"index": i, "query": q} for i, q in enumerate(self._queries, 1)],
                "authorized_exhibits": list(self._job.authorized_exhibits),
                "budget": {
                    "tool_calls": b.max_tool_calls,
                    "records_returned": b.max_records_returned,
                },
            },
            ensure_ascii=False,
        )

    def _chat(self, messages: list[ChatMessage], tools: Sequence[ToolSpec]) -> ChatResponse | None:
        left_ms = self._job.budget.max_wall_ms - self._tools.wall_ms()
        if left_ms <= 0:
            return None
        budget = ChatBudget(
            max_output_tokens=MAX_OUTPUT_TOKENS,
            timeout_s=max(0.001, min(TURN_TIMEOUT_S, left_ms / 1000)),
            max_input_chars=MAX_INPUT_CHARS,
        )
        try:
            resp = self._client.chat(messages, tools, budget)
        except InputOverBudget:
            raise
        except ModelRuntimeError:
            # Unreachable, unhealthy, a pin mismatch or a malformed reply: fail explicitly.
            raise AgentUnavailable from None
        self._n.turns += 1
        self._n.malformed += resp.malformed_tool_calls
        self._n.add_usage(resp.usage.prompt_tokens, resp.usage.completion_tokens)
        return resp

    def _near_limit(self, messages: list[ChatMessage]) -> bool:
        return input_chars(messages, self._assets.tools) >= FINAL_AT * MAX_INPUT_CHARS

    def _loop(self, messages: list[ChatMessage]) -> tuple[list[Any] | None, StopReason]:
        idle = 0
        while self._n.turns < MAX_TURNS:
            if self._near_limit(messages):
                return self._final(messages, "context_limit")
            try:
                resp = self._chat(messages, self._assets.tools)
            except InputOverBudget:
                return self._final(messages, "context_limit")
            if resp is None:
                return None, "budget"
            messages.append(
                ChatMessage(role="assistant", content=resp.content, tool_calls=resp.tool_calls)
            )
            if not resp.tool_calls:
                idle += 1
                if idle >= 2:
                    return None, "no_submission"
                messages.append(ChatMessage(role="user", content=NUDGE))
                continue
            idle = 0
            self._n.proposed += len(resp.tool_calls)
            submit = next((c for c in resp.tool_calls if c.name == "submit_leads"), None)
            if submit is not None:
                self._n.rejected += len(resp.tool_calls) - 1
                return self._submission(submit), "submitted"
            try:
                self._answer(resp.tool_calls, messages)
            except BudgetExhausted:
                # Answer the unanswered calls, then one turn to submit.
                answered = {m.tool_call_id for m in messages if m.role == "tool"}
                for call in resp.tool_calls:
                    if call.call_id not in answered:
                        messages.append(self._reply(call, {"outcome": "refused_budget"}))
                return self._final(messages, "budget")
        return None, "turn_limit"

    def _answer(self, proposed: Sequence[ToolCall], messages: list[ChatMessage]) -> None:
        for i, call in enumerate(proposed):
            body = self._reject("too_many_calls") if i >= CALLS_PER_TURN else self._execute(call)
            messages.append(self._reply(call, body))

    def _final(
        self, messages: list[ChatMessage], why: StopReason
    ) -> tuple[list[Any] | None, StopReason]:
        """One last turn in which only `submit_leads` is offered and accepted."""
        messages.append(ChatMessage(role="user", content=FINAL_REQUEST))
        submit_only = [t for t in self._assets.tools if t.name == "submit_leads"]
        try:
            resp = self._chat(messages, submit_only)
        except InputOverBudget:
            return None, why
        if resp is None:
            return None, why
        self._n.proposed += len(resp.tool_calls)
        submit = next((c for c in resp.tool_calls if c.name == "submit_leads"), None)
        self._n.rejected += len(resp.tool_calls) - (submit is not None)
        return (self._submission(submit) if submit is not None else None), why

    def _submission(self, call: ToolCall) -> list[Any]:
        leads = call.arguments.get("leads")
        return leads if isinstance(leads, list) else []

    @staticmethod
    def _reply(call: ToolCall, body: dict[str, Any]) -> ChatMessage:
        return ChatMessage(
            role="tool", tool_call_id=call.call_id, content=json.dumps(body, ensure_ascii=False)
        )

    # -- executing one proposed call ---------------------------------------------------------

    def _reject(self, reason: str) -> dict[str, Any]:
        self._n.rejected += 1
        return {"outcome": "rejected", "reason": reason}

    def _envelope(self, outcome: str, data: dict[str, Any] | None) -> dict[str, Any]:
        seq = len(self._tools.calls)
        if outcome == "ok":
            self._seen.ok_calls.add(seq)
        out: dict[str, Any] = {"call": seq, "outcome": outcome}
        if data is not None:
            out["untrusted_data"] = data
        out["budget_left"] = {
            "tool_calls": self._tools.calls_left(),
            "records_returned": self._tools.records_left(),
        }
        return out

    def _execute(self, call: ToolCall) -> dict[str, Any]:
        try:
            if call.name == "search":
                return self._search(_SearchArgs.model_validate(call.arguments))
            if call.name == "artifact_lookup":
                return self._lookup(_LookupArgs.model_validate(call.arguments))
            if call.name == "timeline":
                return self._timeline(_TimelineArgs.model_validate(call.arguments))
            if call.name == "relationships":
                return self._relationships(_RelArgs.model_validate(call.arguments))
        except ValidationError:
            return self._reject("invalid_arguments")
        return self._reject("unknown_tool")

    def _search(self, a: _SearchArgs) -> dict[str, Any]:
        r = self._tools.search(a.query, a.exhibits or None)
        if not r.ok or r.data is None:
            return self._envelope(r.outcome, None)
        d: ToolSearchResult = r.data
        shown = list(d.hits[:MODEL_HITS_MAX])
        for h in shown:
            self._seen.refs.setdefault(h.artifact_id, h.ref)
            self._seen.hits.setdefault(h.artifact_id, h)
        self._seen.any_hit = self._seen.any_hit or bool(shown)
        return self._envelope(
            "ok",
            {
                "n_hits": d.n_hits,
                "n_artifacts_hit": d.n_artifacts_hit,
                "hits": _table([_hit_json(h) for h in shown]),
                "truncated": d.truncated or len(d.hits) > len(shown),
            },
        )

    def _rows_out(self, d: ToolRowsResult) -> dict[str, Any]:
        shown = list(d.rows[:MODEL_HITS_MAX])
        for row in shown:
            self._seen.add_row(row)
        out: dict[str, Any] = {
            "rows": _table([_row_json(x) for x in shown]),
            "n_in_range": d.n_in_range,
            "truncated": d.truncated or len(d.rows) > len(shown),
        }
        if d.not_found:
            out["not_found"] = list(d.not_found)
        return out

    def _lookup(self, a: _LookupArgs) -> dict[str, Any]:
        ids = list(dict.fromkeys(a.artifact_ids))
        known = [self._seen.refs[i] for i in ids if i in self._seen.refs]
        if not known:
            return self._reject("unknown_artifact_ids")
        r = self._tools.artifact_lookup(known)
        if not r.ok or r.data is None:
            return self._envelope(r.outcome, None)
        out = self._rows_out(r.data)
        unknown = [i for i in ids if i not in self._seen.refs]
        if unknown:
            out["not_returned_before"] = unknown
        return self._envelope("ok", out)

    def _timeline(self, a: _TimelineArgs) -> dict[str, Any]:
        if a.start.tzinfo is None or a.end.tzinfo is None or a.end < a.start:
            return self._reject("invalid_arguments")
        r = self._tools.timeline(a.start, a.end, a.exhibits or None, min(a.limit, MODEL_HITS_MAX))
        if not r.ok or r.data is None:
            return self._envelope(r.outcome, None)
        return self._envelope("ok", self._rows_out(r.data))

    def _relationships(self, a: _RelArgs) -> dict[str, Any]:
        if a.account_ref not in self._seen.accounts:
            return self._reject("unknown_account_ref")
        r = self._tools.relationships(a.account_ref, a.exhibits or None)
        if not r.ok or r.data is None:
            return self._envelope(r.outcome, None)
        d: ToolRelationshipsResult = r.data
        edges = list(d.edges[:MODEL_HITS_MAX])
        for e in edges:
            n = e.neighbor
            self._seen.accounts[n.account.account_ref] = (n.label, n.file_id)
        return self._envelope(
            "ok",
            {
                "focus": {
                    "account": d.focus.label,
                    "account_ref": d.focus.account.account_ref,
                    "exhibit": d.focus.file_id,
                },
                "edges": _table(
                    [
                        {
                            "type": e.edge_type,
                            "direction": e.direction,
                            "account": e.neighbor.label,
                            "account_ref": e.neighbor.account.account_ref,
                            "exhibit": e.neighbor.file_id,
                            "count": e.count,
                            "first_utc": _iso(e.first_utc),
                            "last_utc": _iso(e.last_utc),
                        }
                        for e in edges
                    ]
                ),
                "n_edges": d.n_edges,
                "truncated": d.truncated or len(d.edges) > len(edges),
            },
        )

    # -- building and checking the drafts ----------------------------------------------------

    def _leads(self, submitted: list[Any]) -> list[LeadDraft]:
        self._n.submitted = len(submitted)
        out: list[LeadDraft] = []
        for raw in submitted:
            if len(out) >= LEADS_MAX:
                self._n.dropped += 1
                continue
            lead = self._lead(raw, len(out) + 1)
            if lead is None:
                self._n.dropped += 1
            else:
                out.append(lead)
        return out

    def _subject(self, s: _Subject) -> ClaimSubject | None:
        if s.type == "exhibit":
            ok = s.file_id in self._job.authorized_exhibits
            return ExhibitSubject(file_id=s.file_id) if ok and s.file_id else None
        if s.type == "account":
            pairs = self._seen.labels()
            if s.label is None or not any(lab == s.label for lab, _f in pairs):
                return None
            if s.file_id is not None and (s.label, s.file_id) not in pairs:
                return None
            return AccountSubject(label=s.label, file_id=s.file_id)
        if s.type == "query":
            if s.index is None or not 1 <= s.index <= len(self._queries):
                return None
            return QuerySubject(index=s.index, sha256=sha256_hex(self._queries[s.index - 1]))
        if s.type == "any":
            return AnySubject()
        return None

    def _cite(self, c: _Citation, taken: set[str]) -> _Cited | None:
        ref = self._seen.refs.get(c.artifact_id)
        if ref is None or c.artifact_id in taken:
            return None
        if c.field == "text":
            hit = self._seen.hits.get(c.artifact_id)
            if hit is None:
                return None
            obs = CitationObservation(
                artifact_id=c.artifact_id,
                field="text",
                span=TextSpan(view_sha256=hit.view_sha256, start=hit.start, end=hit.end),
            )
        else:
            row = self._seen.rows.get(c.artifact_id)
            value = _metadata_value(row, c.field) if row is not None else None
            if value is None:
                return None
            obs = CitationObservation(
                artifact_id=c.artifact_id, field=c.field, value=_clip(value, 200)
            )
        taken.add(c.artifact_id)
        return ref, obs

    def _source_key(self, artifact_id: str) -> str:
        """Copies of one text are one source: the content hash when known, else the artifact."""
        hit = self._seen.hits.get(artifact_id)
        return f"t:{hit.view_sha256}" if hit is not None else f"a:{artifact_id}"

    def _claim(self, lead: _Lead) -> TypedClaim | None:
        subjects = [self._subject(s) for s in lead.claim.subjects]
        if any(s is None for s in subjects):
            return None
        try:
            return TypedClaim.model_validate({"kind": lead.claim.kind, "subjects": subjects})
        except ValidationError:
            return None

    def _citations(self, lead: _Lead) -> tuple[list[_Cited], list[_Cited], int]:
        """Supporting and contrary citations that resolve, and how many were dropped."""
        taken: set[str] = set()
        kept: list[list[_Cited]] = [[], []]
        dropped = max(0, len(lead.supporting) - REFS_MAX) + max(0, len(lead.contrary) - REFS_MAX)
        for out, cites in zip(kept, (lead.supporting, lead.contrary), strict=True):
            for c in cites[:REFS_MAX]:
                got = self._cite(c, taken)
                if got is None:
                    dropped += 1
                else:
                    out.append(got)
        return kept[0], kept[1], dropped

    def _downgrade_reasons(
        self, lead: _Lead, claim: TypedClaim, support: list[_Cited], contrary: list[_Cited]
    ) -> list[str]:
        """Why a lead submitted as a draft must stay unresolved (empty: it may be a draft)."""
        if lead.status != "draft":
            return []
        reasons: list[str] = []
        if claim.kind in ATTRIBUTION_KINDS:
            reasons.append("an identity or role attribution is not supported by metadata")
        if len({self._source_key(r.artifact_id()) for r, _o in support}) < 2:
            reasons.append("it has fewer than two independent supporting sources")
        if not contrary and not any(s in self._seen.ok_calls for s in lead.contrary_search):
            reasons.append("no search for contrary evidence was recorded")
        if not all(
            x.strip() for x in (lead.hypothesis, lead.alternative_explanation, lead.discriminator)
        ):
            reasons.append("it lacks a hypothesis, alternative or discriminator")
        return reasons

    def _lead(self, raw: Any, n: int) -> LeadDraftV2 | None:
        try:
            lead = _Lead.model_validate(raw)
        except ValidationError:
            return None
        claim = self._claim(lead)
        if claim is None:
            return None
        support, contrary, dropped = self._citations(lead)
        self._n.citations_dropped += dropped
        reasons = self._downgrade_reasons(lead, claim, support, contrary)
        status: Literal["draft", "unresolved"] = (
            "draft" if lead.status == "draft" and not reasons else "unresolved"
        )
        self._n.downgraded += bool(reasons)

        checks = ""
        if dropped:
            checks += (
                f" Agent check: {dropped} cited item{'s' if dropped != 1 else ''} did not "
                "resolve to an artifact this job read in its pinned snapshot, or lacked the "
                "named field, and were dropped."
            )
        if reasons:
            checks += " Agent check: submitted as a draft, kept unresolved because " + (
                "; ".join(reasons) + "."
            )
        uncertainty = _clip(lead.uncertainty, STATEMENT_MAX_CHARS - len(checks))
        uncertainty = (uncertainty + checks).strip() or "The model stated no uncertainty."
        try:
            return LeadDraftV2(
                lead_id=f"L{n}",
                job_id=self._job.job_id,
                case_id=self._job.case_id,
                snapshot_id=self._job.snapshot_id,
                question=self._job.objective.question,
                scoped_claim=_clip(lead.hypothesis, STATEMENT_MAX_CHARS)
                or "The model stated no hypothesis.",
                observed_facts=tuple(r for r, _o in support),
                uncertainty=uncertainty,
                supporting_refs=tuple(r for r, _o in support),
                contrary_refs=tuple(r for r, _o in contrary),
                alternative_explanation=_clip(lead.alternative_explanation, STATEMENT_MAX_CHARS)
                or "The model stated no alternative.",
                discriminator=_clip(lead.discriminator, STATEMENT_MAX_CHARS)
                or "The model stated no discriminator.",
                status=status,
                claim=claim,
                observations=tuple(o for _r, o in (*support, *contrary)),
                created_offset_ms=self._tools.wall_ms(),
            )
        except ValidationError:
            return None


# -- the adapter the routes use ------------------------------------------------------------------


class LocalModelAgent:
    """The model investigator over the pinned local runtime client.

    `client` comes from `model_runtime.service.local_chat_client(settings, case_id)`: a
    loopback runtime verified, on every request, to serve exactly the pinned weights. Any
    runtime error fails the job explicitly (`AgentUnavailable`), never falls back."""

    def __init__(
        self,
        model_revision: str,
        client: ChatClient,
        version: str = MODEL_AGENT_VERSION,
        assets: PromptAssets | None = None,
    ) -> None:
        self.spec = AgentSpec(kind="local_model", version=version, model_revision=model_revision)
        self._client = client
        self._assets = assets or installed_assets()

    def manifest(self) -> ModelAgentManifest:
        return manifest_for(self.spec.model_revision or "", self._assets)

    def run(self, job: InvestigationJob, tools: InvestigationTools) -> AgentOutput:
        return ModelInvestigator(self._client, self._assets).run(job, tools)


def manifest_for(model_revision: str, assets: PromptAssets | None = None) -> ModelAgentManifest:
    """What a local model job pins: agent version, prompt and tool schema hashes, revision."""
    return (assets or installed_assets()).manifest(model_revision)
