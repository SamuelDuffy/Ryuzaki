"""The reconciliation pass of an investigation job: the agent interface, the deterministic
baseline and the runner (evidence-first review of case notes).

A reconciling agent gets the pinned job, the frozen evidence pass, the pass's lead drafts (its
own output, checked against the freeze), the evidence tools (AI-1's, same scope and pin, a new
budget count) and the notes tools (`investigation_notes_tools.py`). It returns
`ReconciliationRow`s. A model agent implements `ReconcilingAgent.reconcile` with the same
arguments; until one is bound, a `local_model` job fails explicitly (`agent_unavailable`).

**Baseline (deterministic, no model, no text).** For each frozen lead, in order:

1. its query (from the draft's typed claim) is searched again over the authorized exhibits:
   the matched artifacts M (the lead cites only a sample of them);
2. the query is searched in the authorized notes (`notes_search`).

Then each authorized structured prior record R (artifact notes, findings, hypothesis
observations) with in-scope refs P is compared with the lead (cited refs S, contrary refs C,
the content hash of each cited text):

- P cites two or more of S that are one text by content hash: `contradicted`
  (`copies_counted_independent`);
- else P shares a ref with S and also cites one of C: `contradicted` (`cites_contrary_record`);
- else P shares a ref with S: `already_recorded` (`shared_citation`);
- else P cites a ref in M that S does not cite: `independently_supported`
  (`other_matching_record`).

A note that contains every term of the query is `already_recorded` (`note_mentions_query`)
unless the same record was already compared above. A lead with no row is `not_addressed`
(`no_prior_record`); a prior record no lead matched is `not_addressed` (`no_evidence_finding`).
These are rules over references and hashes: they locate agreement and disagreement for the
reviewer, they do not establish either.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from ryuzaki_core.schemas.artifacts import ArtifactRef
from ryuzaki_core.schemas.investigation import AgentSpec, InvestigationJob, LeadDraft
from ryuzaki_core.schemas.investigation_notes import (
    ROWS_MAX,
    EvidencePassFreeze,
    NotesAuthorization,
    NoteSource,
    NotesReconciliation,
    PriorRecordRef,
    ReconciliationBasis,
    ReconciliationReason,
    ReconciliationRow,
    ReconciliationState,
)
from ryuzaki_core.schemas.investigation_v2 import LeadDraftV2, QuerySubject

from .cases import CaseStore
from .investigation_agents import (
    AgentUnavailable,
    BaselineAgent,
    objective_queries,
)
from .investigation_notes_tools import NotesTools, records_digest
from .investigation_tools import BudgetExhausted, InvestigationTools, SnapshotChanged
from .model_runtime.runtime import check_endpoint
from .routes import Services
from .settings import Settings


@dataclass
class ReconcileOutput:
    rows: list[ReconciliationRow] = field(default_factory=list)
    reason: ReconciliationReason | None = None


class ReconcilingAgent(Protocol):
    spec: AgentSpec

    def reconcile(
        self,
        job: InvestigationJob,
        freeze: EvidencePassFreeze,
        leads: list[LeadDraft],
        tools: InvestigationTools,
        notes: NotesTools,
    ) -> ReconcileOutput: ...


# -- the deterministic baseline -----------------------------------------------------------------


def _query_of(job: InvestigationJob, lead: LeadDraft) -> str | None:
    if not isinstance(lead, LeadDraftV2):
        return None
    queries = objective_queries(job)
    for s in lead.claim.subjects:
        if isinstance(s, QuerySubject) and 1 <= s.index <= len(queries):
            return queries[s.index - 1]
    return None


def _uniq(refs: list[ArtifactRef]) -> tuple[ArtifactRef, ...]:
    return tuple({r.artifact_id(): r for r in refs}.values())


class _Rows:
    def __init__(self) -> None:
        self.rows: list[ReconciliationRow] = []

    def add(
        self,
        state: ReconciliationState,
        basis: ReconciliationBasis,
        lead: LeadDraft | None,
        evidence: list[ArtifactRef],
        prior: PriorRecordRef | None,
        prior_refs: list[ArtifactRef],
    ) -> None:
        if len(self.rows) >= ROWS_MAX:
            return
        self.rows.append(
            ReconciliationRow(
                row_id=f"R{len(self.rows) + 1}",
                state=state,
                basis=basis,
                lead_id=lead.lead_id if lead else None,
                evidence_refs=_uniq(evidence)[:100],
                prior=prior,
                prior_refs=_uniq(prior_refs)[:50],
            )
        )


def _compare(
    lead: LeadDraft, rec: PriorRecordRef, matched: set[str]
) -> tuple[ReconciliationState, ReconciliationBasis, list[ArtifactRef], list[ArtifactRef]] | None:
    cited = {r.artifact_id(): r for r in (*lead.observed_facts, *lead.supporting_refs)}
    contrary = {r.artifact_id(): r for r in lead.contrary_refs}
    texts: dict[str, str] = {}
    if isinstance(lead, LeadDraftV2):
        texts = {o.artifact_id: o.span.view_sha256 for o in lead.observations if o.span}
    p = {r.artifact_id(): r for r in rec.refs}
    shared = [a for a in p if a in cited]
    if shared:
        by_text: dict[str, list[str]] = {}
        for a in shared:
            if a in texts:
                by_text.setdefault(texts[a], []).append(a)
        copies = [a for group in by_text.values() if len(group) >= 2 for a in group]
        if copies:
            refs = [cited[a] for a in copies]
            return "contradicted", "copies_counted_independent", refs, [p[a] for a in copies]
        against = [a for a in p if a in contrary]
        if against:
            return (
                "contradicted",
                "cites_contrary_record",
                [cited[a] for a in shared],
                [p[a] for a in against],
            )
        return (
            "already_recorded",
            "shared_citation",
            [cited[a] for a in shared],
            [p[a] for a in shared],
        )
    other = [a for a in p if a in matched and a not in cited]
    if other:
        return (
            "independently_supported",
            "other_matching_record",
            list(lead.supporting_refs),
            [p[a] for a in other],
        )
    return None


class BaselineReconciler:
    """The deterministic reconciliation rules (no model)."""

    spec = BaselineAgent.spec

    def reconcile(
        self,
        job: InvestigationJob,
        freeze: EvidencePassFreeze,  # noqa: ARG002 (the leads are already checked against it)
        leads: list[LeadDraft],
        tools: InvestigationTools,
        notes: NotesTools,
    ) -> ReconcileOutput:
        out = _Rows()
        try:
            got = notes.prior_records()
            records = list(got.data or ()) if got.ok else []
            matched: set[str] = set()
            for lead in leads:
                matched |= self._lead(job, lead, records, tools, notes, out)
            for rec in records:
                if rec.key() not in matched:
                    out.add("not_addressed", "no_evidence_finding", None, [], rec, list(rec.refs))
        except BudgetExhausted:
            return ReconcileOutput(reason="budget_exhausted")
        return ReconcileOutput(out.rows)

    def _lead(
        self,
        job: InvestigationJob,
        lead: LeadDraft,
        records: list[PriorRecordRef],
        tools: InvestigationTools,
        notes: NotesTools,
        out: _Rows,
    ) -> set[str]:
        """One lead's rows; returns the keys of the prior records it matched."""
        query = _query_of(job, lead)
        hits: set[str] = set()
        mentions: tuple[PriorRecordRef, ...] = ()
        searchable: list[NoteSource] = [
            s for s in ("case_notes", "artifact_notes") if s in notes.authorization.sources
        ]
        if query is not None:
            found = tools.search(query)
            if found.ok and found.data is not None:
                hits = {h.artifact_id for h in found.data.hits}
            if searchable:
                got = notes.notes_search(query, searchable)
                mentions = (got.data or ()) if got.ok else ()
        compared: set[str] = set()
        for rec in records:
            c = _compare(lead, rec, hits)
            if c is not None:
                out.add(c[0], c[1], lead, c[2], rec, c[3])
                compared.add(rec.key())
        for rec in mentions:
            if rec.key() not in compared:
                supporting = list(lead.supporting_refs)
                out.add(
                    "already_recorded", "note_mentions_query", lead, supporting, rec, list(rec.refs)
                )
                compared.add(rec.key())
        if not compared:
            out.add("not_addressed", "no_prior_record", lead, list(lead.supporting_refs), None, [])
        return compared


# -- the local model adapter ---------------------------------------------------------------------

Reconcile = Callable[
    [InvestigationJob, EvidencePassFreeze, list[LeadDraft], InvestigationTools, NotesTools],
    ReconcileOutput,
]


class LocalModelReconciler:
    """The second-pass adapter for a local model (loopback only, pinned revision). Without a
    bound `reconcile` it fails explicitly: there is no fallback."""

    def __init__(
        self,
        endpoint: str,
        model_revision: str,
        version: str = "local-adapter-v1",
        reconcile: Reconcile | None = None,
    ) -> None:
        self.endpoint = check_endpoint(endpoint)
        self.spec = AgentSpec(kind="local_model", version=version, model_revision=model_revision)
        self._reconcile = reconcile

    def reconcile(
        self,
        job: InvestigationJob,
        freeze: EvidencePassFreeze,
        leads: list[LeadDraft],
        tools: InvestigationTools,
        notes: NotesTools,
    ) -> ReconcileOutput:
        if self._reconcile is None:
            raise AgentUnavailable
        return self._reconcile(job, freeze, leads, tools, notes)


def reconciler_for(settings: Settings, job: InvestigationJob) -> ReconcilingAgent:
    if job.agent.kind == "deterministic_baseline":
        return BaselineReconciler()
    endpoint = settings.investigation_model_endpoint
    revision = settings.investigation_model_revision
    if not endpoint or not revision or revision != job.agent.model_revision:
        raise AgentUnavailable
    try:
        return LocalModelReconciler(endpoint, revision, job.agent.version)
    except ValueError:
        raise AgentUnavailable from None


# -- the runner -----------------------------------------------------------------------------------


def run_reconciliation(
    svc: Services,
    store: CaseStore,
    job: InvestigationJob,
    freeze: EvidencePassFreeze,
    leads: list[LeadDraft],
    authorization: NotesAuthorization,
    stored: Callable[[], dict[str, Any] | None],
    agent: ReconcilingAgent | None = None,
) -> NotesReconciliation:
    """Run the second pass once (no storage). `agent` overrides the job's agent (tests)."""
    tools = InvestigationTools(svc, store, job)
    notes = NotesTools(store, job, freeze.freeze_digest, authorization, stored)
    spec = agent.spec if agent is not None else job.agent
    try:
        out = (agent or reconciler_for(svc.settings, job)).reconcile(
            job, freeze, leads, tools, notes
        )
    except BudgetExhausted:
        out = ReconcileOutput(reason="budget_exhausted")
    except SnapshotChanged:
        out = ReconcileOutput(reason="snapshot_changed")
    except AgentUnavailable:
        out = ReconcileOutput(reason="agent_unavailable")
    read = {r.prior.key(): r.prior for r in out.rows if r.prior is not None}
    return NotesReconciliation(
        job_id=job.job_id,
        case_id=job.case_id,
        snapshot_id=job.snapshot_id,
        freeze_digest=freeze.freeze_digest,
        authorization_id=authorization.authorization_id,
        agent=spec,
        status="completed"
        if out.reason is None
        else "failed"
        if out.reason == "agent_unavailable"
        else "inconclusive",
        reason=out.reason,
        evidence_tool_calls=tuple(tools.calls),
        notes_tool_calls=tuple(notes.calls),
        rows=tuple(out.rows) if out.reason is None else (),
        n_prior_records=len(read) if out.reason is None else 0,
        prior_records_digest=records_digest(list(read.values())) if out.reason is None else None,
        reconciled_at=store.now().isoformat(),
    )
