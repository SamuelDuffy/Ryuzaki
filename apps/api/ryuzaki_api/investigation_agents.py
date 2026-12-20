"""Investigation agents (agent investigator slice 1, AI-1): the deterministic search-and-rules
baseline, and the adapter interface a local model agent implements.

Every agent gets the same thing: the pinned `InvestigationJob` and its `InvestigationTools`
(read-only, scoped, budgeted). It returns `LeadDraft`s, or none with an INCONCLUSIVE reason.
No agent writes anywhere: the route stores what it returns in the job's own draft store.

**Baseline (`deterministic_baseline`, `BASELINE_VERSION`).** No model. For each query of the
objective (or, when the examiner gave none, each distinct word of five or more letters of the
question, at most `DERIVED_TERMS_MAX`):

1. `search` the authorized exhibits;
2. `artifact_lookup` the first `HITS_USED_MAX` distinct hits (times, accounts);
3. `timeline` the window from one hour before the first dated hit to one hour after the last:
   the records there that do not match are the contrary refs (co-temporal records that do not
   corroborate), from exhibits with no hit first;
4. `relationships` of the account with most message hits (its counterpart count goes into the
   discriminator).

Matches with the same `view_sha256` are copies of one text: they count once (one supporting
ref per distinct text). A lead is a `draft` when at least two distinct texts match, else
`unresolved` (one text, or copies of one, is not corroboration). No hits at all, or no draft
lead, makes the job INCONCLUSIVE. Every number in a lead comes from a tool result; the lead
text is a fixed template over metadata (exhibit ids, counts, UTC times, account labels shown in
the workspace) and never quotes evidence text.

Each lead is a `LeadDraftV2` (`investigation-lead-v2`): its typed claim is `term_match` (the
query by index and hash, then the exhibits of the distinct matched texts); each matched artifact
is observed as `text` by the unit's hash and the match's UTF-16 span (never the text); each
contrary record as its `time_utc` (or its `account` when undated); and `created_offset_ms` is
the job clock when the lead was written.

**Local model adapter (`local_model`).** `LocalModelAgent` takes the same tools. It accepts only
a loopback endpoint and a pinned model revision, and is off unless
`Settings.investigation_model_endpoint` is set. This slice ships no model runtime: without an
injected local `propose` function it fails explicitly (`agent_unavailable`), never falls back to
a network service.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Protocol
from urllib.parse import urlsplit

from ryuzaki_core.schemas.artifacts import TextSpan
from ryuzaki_core.schemas.investigation import (
    AgentSpec,
    InconclusiveReason,
    InvestigationJob,
    LeadDraft,
)
from ryuzaki_core.schemas.investigation_v2 import (
    SUBJECTS_MAX,
    CitationObservation,
    ExhibitSubject,
    LeadDraftV2,
    QuerySubject,
    TypedClaim,
)

from .audit import sha256_hex
from .investigation_tools import BudgetExhausted, InvestigationTools, ToolSearchHit
from .transport_artifacts import ArtifactRow

BASELINE_VERSION = "search-rules-v2"
"""v2: emits `investigation-lead-v2` drafts (v1 emitted `investigation-v1`)."""
DERIVED_TERMS_MAX = 6
HITS_USED_MAX = 20
CONTRARY_MAX = 10
WINDOW = timedelta(hours=1)
_WORD = re.compile(r"[^\W\d_]{5,}")


@dataclass
class AgentOutput:
    leads: list[LeadDraft] = field(default_factory=list)
    inconclusive_reason: InconclusiveReason | None = None


class AgentUnavailable(Exception):
    """The agent cannot run (no local runtime): the job fails explicitly, with no fallback."""


class InvestigationAgent(Protocol):
    spec: AgentSpec

    def run(self, job: InvestigationJob, tools: InvestigationTools) -> AgentOutput: ...


# -- the deterministic baseline -----------------------------------------------------------------


def objective_queries(job: InvestigationJob) -> list[str]:
    """The examiner's queries, or the question's distinct long words (casefolded, in order)."""
    if job.objective.queries:
        return list(job.objective.queries)
    words = dict.fromkeys(w.casefold() for w in _WORD.findall(job.objective.question))
    return list(words)[:DERIVED_TERMS_MAX]


def _utc(row: ArtifactRow) -> datetime | None:
    return row.timestamp.utc if row.timestamp is not None else None


def _fmt(t: datetime) -> str:
    return t.strftime("%Y-%m-%d %H:%M UTC")


def _ex(ids: list[str]) -> str:
    return ", ".join(sorted(set(ids), key=lambda f: int(f[1:])))


def _sample(hits: list[ToolSearchHit]) -> list[ToolSearchHit]:
    """At most HITS_USED_MAX, round-robin over the exhibits (in exhibit order, each exhibit's
    hits in search order), so one large exhibit does not crowd out the rest."""
    per_file: dict[str, list[ToolSearchHit]] = {}
    for h in hits:
        per_file.setdefault(h.ref.file_id, []).append(h)
    queues = [per_file[f] for f in sorted(per_file, key=lambda f: int(f[1:]))]
    out: list[ToolSearchHit] = []
    while len(out) < HITS_USED_MAX and any(queues):
        for q in queues:
            if q and len(out) < HITS_USED_MAX:
                out.append(q.pop(0))
    return out


def _contrary(
    tools: InvestigationTools, times: list[datetime], hit_ids: set[str], hit_files: set[str]
) -> list[ArtifactRow]:
    """Records in the hits' time window (plus WINDOW either side) that do not match, from
    exhibits with no hit first."""
    if not times:
        return []
    tl = tools.timeline(min(times) - WINDOW, max(times) + WINDOW)
    if not tl.ok or tl.data is None:
        return []
    others = [r for r in tl.data.rows if r.artifact_id not in hit_ids]
    others.sort(key=lambda r: r.ref.file_id in hit_files)
    return others[:CONTRARY_MAX]


def _row_observation(row: ArtifactRow) -> CitationObservation | None:
    """A contrary record's observed detail: its UTC time as the API serializes it, else its
    account label; None when it has neither."""
    if row.timestamp is not None and row.timestamp.utc is not None:
        utc = row.timestamp.model_dump(mode="json")["utc"]
        return CitationObservation(artifact_id=row.ref.artifact_id(), field="time_utc", value=utc)
    if row.account_label:
        return CitationObservation(
            artifact_id=row.ref.artifact_id(), field="account", value=row.account_label
        )
    return None


def _relation(
    tools: InvestigationTools, hits: list[ToolSearchHit], rows: dict[str, ArtifactRow]
) -> str:
    """The discriminator sentence about the account with most matching messages."""
    accounts = Counter(
        (a.account_ref, h.ref.file_id)
        for h in hits
        if h.artifact_id in rows and (a := rows[h.artifact_id].account) is not None
    )
    if not accounts:
        return ""
    (acc, fid), _n = sorted(accounts.items(), key=lambda x: (-x[1], x[0]))[0]
    rel = tools.relationships(acc, [fid])
    if not rel.ok or rel.data is None:
        return ""
    n_nb = len({e.neighbor.account.account_ref for e in rel.data.edges})
    who = f" Account {rel.data.focus.label} ({fid}) has the most matching messages"
    if not n_nb:
        return f"{who} and no direct or reply counterpart in {fid}."
    return (
        f"{who} and {n_nb} counterpart accounts in {fid}: check what passed between them "
        "before the first match."
    )


class BaselineAgent:
    """The deterministic search-and-rules baseline (no model)."""

    spec = AgentSpec(kind="deterministic_baseline", version=BASELINE_VERSION)

    def run(self, job: InvestigationJob, tools: InvestigationTools) -> AgentOutput:
        queries = objective_queries(job)
        if not queries:
            return AgentOutput(inconclusive_reason="no_queries")
        leads: list[LeadDraft] = []
        any_hit = False
        for i, q in enumerate(queries, start=1):
            try:
                lead = self._lead(job, tools, i, q, len(leads) + 1)
            except BudgetExhausted:
                return AgentOutput(leads, "budget_exhausted")
            if lead is None:
                continue
            any_hit = True
            leads.append(lead)
        if not any_hit:
            return AgentOutput(leads, "no_hits")
        if not any(x.status == "draft" for x in leads):
            return AgentOutput(leads, "insufficient_support")
        return AgentOutput(leads)

    def _lead(
        self, job: InvestigationJob, tools: InvestigationTools, qi: int, query: str, n: int
    ) -> LeadDraft | None:
        found = tools.search(query)
        if not found.ok or found.data is None or not found.data.hits:
            return None
        first: dict[str, ToolSearchHit] = {}
        for h in found.data.hits:
            first.setdefault(h.artifact_id, h)
        all_files = [h.ref.file_id for h in first.values()]
        hits = _sample(list(first.values()))
        looked = tools.artifact_lookup([h.ref for h in hits])
        rows = {r.artifact_id: r for r in (looked.data.rows if looked.data else ())}

        # Evidence order: dated rows by time, then undated, as the Evidence table sorts.
        pos = {h.artifact_id: i for i, h in enumerate(hits)}

        def order(h: ToolSearchHit) -> tuple[bool, str, int]:
            t = _utc(rows[h.artifact_id]) if h.artifact_id in rows else None
            return (t is None, t.isoformat() if t else "", pos[h.artifact_id])

        hits.sort(key=order)
        by_text: dict[str, ToolSearchHit] = {}
        for h in hits:
            by_text.setdefault(h.view_sha256, h)
        distinct = list(by_text.values())
        hit_files = [h.ref.file_id for h in hits]
        times = [t for h in hits if h.artifact_id in rows and (t := _utc(rows[h.artifact_id]))]
        status_counts = Counter(
            rows[h.artifact_id].time_status for h in hits if h.artifact_id in rows
        )
        n_undated = len(hits) - len(times)

        contrary_rows = _contrary(tools, times, set(first), set(hit_files))
        relation = _relation(tools, hits, rows)

        k, u = len(hits), len(distinct)
        span = (
            f"Dated matches run from {_fmt(min(times))} to {_fmt(max(times))}"
            if times
            else "No match has a known time"
        )
        claim = (
            f"Query Q{qi} (SHA-256 {sha256_hex(query)[:12]}) matched {found.data.n_artifacts_hit} "
            f"artifacts; the {len(first)} returned are in exhibits {_ex(all_files)} of the "
            f"{len(job.authorized_exhibits)} authorized. The {k} examined (from exhibits "
            f"{_ex(hit_files)}) hold {u} distinct matched texts by content hash. "
            f"{span}{f' ({n_undated} undated)' if times and n_undated else ''}."
        )
        uncertainty = (
            "A term match shows where words occur, not what they mean or who wrote them. "
            f"{status_counts.get('assumed', 0)} of {k} matches have an assumed time and "
            f"{n_undated} no UTC time; {k - u} repeat another match's text and are not "
            "counted as independent."
        )
        if found.data.truncated or found.data.n_artifacts_hit > k:
            uncertainty += f" Only {k} matching artifacts were examined."
        alternative = (
            "The matches may be copies or quotations of one passage, or unrelated uses of the "
            "same words, rather than independent observations of one event."
        )
        discriminator = (
            f"Open the {u} distinct originals and check whether they describe the same event; "
            "check the Reuse view for a shared source before counting them as independent."
            + relation
            + (
                f" The {len(contrary_rows)} contrary refs are records in the same time window "
                "that do not match: check whether they contradict or simply do not mention it."
                if contrary_rows
                else ""
            )
        )
        supporting = [h.ref for h in distinct]
        hit_ids = {h.artifact_id for h in hits}
        contrary_rows = [r for r in contrary_rows if r.ref.artifact_id() not in hit_ids]
        observations = [
            CitationObservation(
                artifact_id=h.ref.artifact_id(),
                field="text",
                span=TextSpan(view_sha256=h.view_sha256, start=h.start, end=h.end),
            )
            for h in hits
        ] + [o for r in contrary_rows if (o := _row_observation(r)) is not None]
        exhibits = sorted({h.ref.file_id for h in distinct}, key=lambda f: int(f[1:]))
        claim_kind = TypedClaim(
            kind="term_match",
            subjects=(
                QuerySubject(index=qi, sha256=sha256_hex(query)),
                *(ExhibitSubject(file_id=f) for f in exhibits[: SUBJECTS_MAX - 1]),
            ),
        )
        return LeadDraftV2(
            lead_id=f"L{n}",
            job_id=job.job_id,
            case_id=job.case_id,
            snapshot_id=job.snapshot_id,
            question=job.objective.question,
            scoped_claim=claim,
            observed_facts=tuple(h.ref for h in hits),
            uncertainty=uncertainty,
            supporting_refs=tuple(supporting),
            contrary_refs=tuple(r.ref for r in contrary_rows),
            alternative_explanation=alternative,
            discriminator=discriminator,
            status="draft" if u >= 2 else "unresolved",
            claim=claim_kind,
            observations=tuple(observations),
            created_offset_ms=tools.wall_ms(),
        )


# -- the local model adapter ---------------------------------------------------------------------

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

Propose = Callable[[InvestigationJob, InvestigationTools], AgentOutput]


def check_local_endpoint(endpoint: str) -> str:
    """The endpoint, if it is an http(s) loopback URL; ValueError otherwise (no egress)."""
    parts = urlsplit(endpoint)
    if parts.scheme not in ("http", "https") or parts.hostname not in LOOPBACK_HOSTS:
        raise ValueError("the model endpoint must be a loopback http(s) URL")
    return endpoint


class LocalModelAgent:
    """Adapter for a model running inside the agency boundary, over the same tools.

    `propose` is the local runtime binding (it drives the tools and returns drafts). None in
    this slice: running fails explicitly with `AgentUnavailable`."""

    def __init__(
        self,
        endpoint: str,
        model_revision: str,
        version: str = "local-adapter-v1",
        propose: Propose | None = None,
    ) -> None:
        self.endpoint = check_local_endpoint(endpoint)
        self.spec = AgentSpec(kind="local_model", version=version, model_revision=model_revision)
        self._propose = propose

    def run(self, job: InvestigationJob, tools: InvestigationTools) -> AgentOutput:
        if self._propose is None:
            raise AgentUnavailable
        out = self._propose(job, tools)
        for lead in out.leads:
            if (lead.case_id, lead.job_id, lead.snapshot_id) != (
                job.case_id,
                job.job_id,
                job.snapshot_id,
            ):
                raise ValueError("a model draft names another case, job or snapshot")
        return out
