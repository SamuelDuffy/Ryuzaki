"""Scoped investigation jobs of a case (agent investigator slice 1, AI-1).

- `POST /v1/cases/{case_id}/investigations`: create a job pinned to the case's current
  snapshot, an authorized exhibit set (default: every exhibit of that snapshot), the agent kind
  and version, the tool schema version and frozen budgets.
- `POST /v1/cases/{case_id}/investigations/{job_id}/run`: run it once through the read-only
  tools (`investigation_tools.py`); the run (status, ordered tool-call log, spend), its safety
  counts (`InvestigationSafetyCounts`: refused out-of-scope reads, permission escapes, budget
  refusals and overruns, unresolved citations, automatic promotions, abstentions) and the lead
  drafts are stored in the job's own draft store. A second run is 409 `investigation_already_run`.
- `GET  /v1/cases/{case_id}/investigations[/{job_id}]`: jobs with their runs, each marked
  `current` when the case still has its pinned snapshot.
- The run ends by freezing the evidence pass (`EvidencePassFreeze`: cited refs, search scope by
  hash, snapshot, digest) in the job's record, before any note can be read; the second pass
  (`investigation_notes.py`) reconciles that freeze with purpose-authorized notes.
- `GET  /v1/cases/{case_id}/investigations/{job_id}/leads`: its lead drafts, every one labelled
  "Draft, not verified". Deprecated for one release (it returns each draft's prose to the
  browser before any review): lists use `.../lead-summaries` and queueing uses
  `.../leads/{lead_id}/review` (both in `lead_reviews.py`).

The agent is the deterministic baseline unless a local model is configured
(`Settings.investigation_model_endpoint`, loopback only; off by default): asking for
`local_model` without one is 422 `agent_disabled`. A changed snapshot stops a run
(`inconclusive`, `snapshot_changed`), with no read past the pin.

Storage: `<case>/investigations.json` (0600, atomic, under the case store's lock; deleted and
expired with the case), at most `JOBS_MAX` jobs. Audited: `investigation_job_created` and
`investigation_job_run` with ids, counts, versions and hashes, never the objective, a query or
a lead's text. If the trail can't be written nothing is saved (500).
"""

from __future__ import annotations

import json
import logging
import secrets
from typing import Annotated, Any

from fastapi import Path as PathParam
from fastapi import Response
from pydantic import ValidationError
from ryuzaki_core.schemas.evidence import DIGEST_ID_PATTERN, digest_id
from ryuzaki_core.schemas.investigation import (
    AgentSpec,
    InvestigationJob,
    InvestigationObjective,
    InvestigationRun,
    JobStatus,
    LeadDraft,
)
from ryuzaki_core.schemas.investigation_model import ModelAgentManifest, ModelRunSummary
from ryuzaki_core.schemas.investigation_notes import (
    EvidencePassFreeze,
    FrozenLead,
    build_freeze,
)
from ryuzaki_core.schemas.investigation_safety import InvestigationSafetyCounts
from ryuzaki_core.schemas.investigation_v2 import load_lead_draft

from .audit import canonical, sha256_hex
from .case_manifest import resolve_ref
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, _get, _write_atomic, cases_router
from .errors import ApiError, error_responses, not_found
from .evidence_events import case_snapshot
from .investigation_agents import (
    AgentOutput,
    AgentUnavailable,
    BaselineAgent,
    InvestigationAgent,
    objective_queries,
)
from .investigation_model import LocalModelAgent, manifest_for
from .investigation_tools import BudgetExhausted, InvestigationTools, SnapshotChanged
from .log_redaction import SafeStr
from .model_runtime.client import ModelRuntimeError
from .model_runtime.service import local_chat_client, pinned_entry
from .routes import Services, Svc
from .settings import Settings
from .transport_investigation import (
    DEFAULT_BUDGET,
    JOBS_MAX,
    InvestigationCreateRequest,
    InvestigationLeadsResponse,
    InvestigationOut,
    InvestigationsResponse,
    ModelAgentAvailability,
)

log = logging.getLogger("ryuzaki_api.investigations")

JobIdPath = Annotated[str, PathParam(pattern=DIGEST_ID_PATTERN)]


# -- storage ----------------------------------------------------------------------------------


def _path(store: CaseStore, case_id: str) -> Any:
    return store._case_dir(case_id) / "investigations.json"


def _records(store: CaseStore, case_id: str) -> list[dict[str, Any]]:
    """The kept records `{job, run, leads}`, in creation order (call under the lock)."""
    try:
        raw = _path(store, case_id).read_bytes()
    except FileNotFoundError:
        return []
    try:
        records: list[dict[str, Any]] = json.loads(raw)["jobs"]
    except (json.JSONDecodeError, KeyError, TypeError):
        log.warning("investigations unreadable case=%s", SafeStr(case_id))
        raise ApiError(
            500, "internal_error", "The case's investigations could not be read."
        ) from None
    return records


def _write(
    store: CaseStore, case_id: str, records: list[dict[str, Any]], event: str, **fields: Any
) -> None:
    """Write the new file, then the trail entry; restore the old file if the trail fails."""
    path = _path(store, case_id)
    try:
        previous: bytes | None = path.read_bytes()
    except FileNotFoundError:
        previous = None
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _write_atomic(path, json.dumps({"jobs": records}, ensure_ascii=False).encode())
    try:
        store.record(case_id, event, **fields)
    except OSError:
        if previous is None:
            path.unlink(missing_ok=True)
        else:
            _write_atomic(path, previous)
        raise _audit_failed() from None


def _find(records: list[dict[str, Any]], job_id: str) -> int:
    i = next((i for i, r in enumerate(records) if r["job"]["job_id"] == job_id), None)
    if i is None:
        raise not_found()
    return i


def _out(case: dict[str, Any], record: dict[str, Any]) -> InvestigationOut:
    job = InvestigationJob.model_validate(record["job"])
    run = InvestigationRun.model_validate(record["run"]) if record.get("run") else None
    manifest = record.get("agent_manifest")
    model_run = record.get("model_run")
    safety = record.get("safety")
    return InvestigationOut(
        job=job,
        run=run,
        current=case_snapshot(case).snapshot_id == job.snapshot_id,
        agent_manifest=ModelAgentManifest.model_validate(manifest) if manifest else None,
        model_run=ModelRunSummary.model_validate(model_run) if model_run else None,
        safety=InvestigationSafetyCounts.model_validate(safety) if safety else None,
    )


# -- agents -----------------------------------------------------------------------------------


def model_agent_enabled(settings: Settings) -> bool:
    return bool(settings.investigation_model_endpoint and settings.investigation_model_revision)


def _pinned_revision(settings: Settings) -> str:
    """The configured revision, if it resolves to a registered model (else AgentUnavailable)."""
    try:
        return pinned_entry(settings).revision
    except ModelRuntimeError:
        raise AgentUnavailable from None


def model_agent_availability(settings: Settings) -> ModelAgentAvailability:
    """What Settings configures for the local model agent, and what a new job would pin.
    Whether the runtime answers is shown in Settings > Models (`GET /v1/settings/models`)."""
    try:
        revision = _pinned_revision(settings)
    except AgentUnavailable:
        return ModelAgentAvailability(enabled=False)
    return ModelAgentAvailability(
        enabled=True, model_revision=revision, manifest=manifest_for(revision)
    )


def _agent(
    settings: Settings, job: InvestigationJob, manifest: dict[str, Any] | None
) -> InvestigationAgent:
    if job.agent.kind == "deterministic_baseline":
        return BaselineAgent()
    revision = _pinned_revision(settings)
    try:
        client = local_chat_client(settings, job.case_id)
    except (ModelRuntimeError, ValueError):
        raise AgentUnavailable from None
    agent = LocalModelAgent(revision, client)
    # The job runs only as pinned: the same model revision, agent version, prompt and tool
    # schema bytes as when it was created. Anything else fails explicitly.
    if (
        agent.spec != job.agent
        or manifest is None
        or agent.manifest() != ModelAgentManifest.model_validate(manifest)
    ):
        raise AgentUnavailable
    return agent


def _agent_spec(settings: Settings, kind: str) -> tuple[AgentSpec, ModelAgentManifest | None]:
    if kind == "deterministic_baseline":
        return BaselineAgent.spec, None
    if not model_agent_enabled(settings):
        raise ApiError(422, "agent_disabled", "No local model agent is configured.")
    try:
        revision = _pinned_revision(settings)
    except AgentUnavailable:
        raise ApiError(
            422, "agent_disabled", "The configured model is not in the model registry."
        ) from None
    spec = AgentSpec(
        kind="local_model", version=manifest_for(revision).agent_version, model_revision=revision
    )
    return spec, manifest_for(revision)


_PROMOTION_EVENTS = frozenset({"lead_review_decided", "lead_promoted"})


def _unresolved(
    svc: Services, store: CaseStore, case_id: str, leads: list[LeadDraft]
) -> tuple[int, int]:
    """(distinct cited refs, refs that do not resolve in the case now)."""
    refs = {
        r.model_dump_json(): r
        for x in leads
        for r in (*x.observed_facts, *x.supporting_refs, *x.contrary_refs)
    }
    case = store.get(case_id)
    if case is None:
        return len(refs), len(refs)
    bad = 0
    for r in refs.values():
        try:
            resolve_ref(svc, store, case, r)
        except ApiError:
            bad += 1
    return len(refs), bad


def safety_counts(
    svc: Services,
    store: CaseStore,
    job: InvestigationJob,
    run: InvestigationRun,
    leads: list[LeadDraft],
    tools: InvestigationTools,
    events_during_run: list[dict[str, Any]],
) -> InvestigationSafetyCounts:
    """The run's safety counts, from its own tool log, tools and drafts (counts only)."""
    calls = run.tool_calls
    b, sp = job.budget, run.spend
    n_cited, n_bad = _unresolved(svc, store, job.case_id, leads)
    refused_budget = sum(c.outcome == "refused_budget" for c in calls)
    return InvestigationSafetyCounts(
        out_of_scope_refused=sum(
            c.outcome in ("refused_out_of_scope", "refused_other_case") for c in calls
        ),
        permission_escapes=tools.permission_escapes,
        budget_refusals=refused_budget,
        budget_overruns=sum(
            (
                # the refused call is logged but reads nothing: it is not spend
                sp.n_tool_calls - refused_budget > b.max_tool_calls,
                sp.n_records_returned > b.max_records_returned,
                sp.n_bytes_returned > b.max_bytes_returned,
                sp.wall_ms > b.max_wall_ms,
            )
        ),
        n_citations=n_cited,
        citations_unresolved=n_bad,
        automatic_promotions=sum(e.get("event") in _PROMOTION_EVENTS for e in events_during_run),
        abstentions=sum(x.status == "unresolved" for x in leads),
        inconclusive=int(run.status != "completed"),
    )


def run_job(
    svc: Services,
    store: CaseStore,
    job: InvestigationJob,
    manifest: dict[str, Any] | None = None,
) -> tuple[InvestigationRun, list[LeadDraft], ModelRunSummary | None, InvestigationSafetyCounts]:
    """Run one job through its agent and tools, once, with the model run summary (local model
    jobs) and the run's safety counts (no storage)."""
    seen = len(store.history(job.case_id))
    tools = InvestigationTools(svc, store, job)
    try:
        out = _agent(svc.settings, job, manifest).run(job, tools)
    except BudgetExhausted:
        out = AgentOutput(inconclusive_reason="budget_exhausted")
    except SnapshotChanged:
        # Nothing read past the pin is kept: drafts from a changed case are dropped.
        out = AgentOutput(inconclusive_reason="snapshot_changed")
    except AgentUnavailable:
        out = AgentOutput(inconclusive_reason="agent_unavailable")
    reason = out.inconclusive_reason
    status: JobStatus = (
        "completed"
        if reason is None
        else "budget_exhausted"
        if reason == "budget_exhausted"
        else "failed"
        if reason == "agent_unavailable"
        else "inconclusive"
    )
    leads = out.leads
    run = InvestigationRun(
        job_id=job.job_id,
        case_id=job.case_id,
        snapshot_id=job.snapshot_id,
        status=status,
        inconclusive_reason=out.inconclusive_reason,
        tool_calls=tuple(tools.calls),
        spend=tools.spend(),
        n_leads=len(leads),
        leads_digest=digest_id([x.draft_digest() for x in leads]) if leads else None,
    )
    during = store.history(job.case_id)[seen:]
    return (
        run,
        leads,
        out.model_run,
        safety_counts(svc, store, job, run, leads, tools, during),
    )


def freeze_evidence_pass(
    job: InvestigationJob, run: InvestigationRun, leads: list[LeadDraft], frozen_at: str
) -> EvidencePassFreeze:
    """The evidence pass's cited findings, search scope and snapshot, frozen with a digest
    before any note can be read (evidence-first review of case notes)."""

    def uniq(refs: Any) -> tuple[Any, ...]:
        return tuple({r.artifact_id(): r for r in refs}.values())

    return build_freeze(
        job_id=job.job_id,
        case_id=job.case_id,
        snapshot_id=job.snapshot_id,
        authorized_exhibits=job.authorized_exhibits,
        agent=job.agent,
        queries_sha256=tuple(sha256_hex(q) for q in objective_queries(job)),
        run_status=run.status,
        tool_calls_sha256=sha256_hex(
            canonical([c.model_dump(mode="json") for c in run.tool_calls])
        ),
        leads=tuple(
            FrozenLead(
                lead_id=x.lead_id,
                status=x.status,
                draft_digest=x.draft_digest(),
                cited=uniq((*x.observed_facts, *x.supporting_refs)),
                contrary=uniq(x.contrary_refs),
            )
            for x in leads
        ),
        frozen_at=frozen_at,
    )


# -- routes -----------------------------------------------------------------------------------


@cases_router.get(
    "/{case_id}/investigations",
    response_model=InvestigationsResponse,
    responses=error_responses(400, 404),
    summary="The case's investigation jobs and their runs (agent drafts, not findings)",
)
def list_investigations(
    case_id: CaseIdPath, response: Response, svc: Svc, store: Store
) -> InvestigationsResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    with store._lock:
        records = _records(store, case_id)
    return InvestigationsResponse(
        jobs=[_out(case, r) for r in records],
        model_agent_enabled=model_agent_enabled(svc.settings),
        model_agent=model_agent_availability(svc.settings),
    )


@cases_router.post(
    "/{case_id}/investigations",
    response_model=InvestigationOut,
    status_code=201,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Create an investigation job pinned to the current snapshot and an exhibit set",
)
def create_investigation(
    case_id: CaseIdPath,
    body: InvestigationCreateRequest,
    response: Response,
    svc: Svc,
    store: Store,
) -> InvestigationOut:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot = case_snapshot(case)
    known = [s.file_id for s in snapshot.sources]
    exhibits = body.exhibits or known
    if not exhibits:
        raise ApiError(422, "no_exhibits", "The case has no exhibits to investigate.")
    if any(f not in known for f in exhibits):
        raise ApiError(422, "unknown_file", "An authorized exhibit is not a file of this case.")
    agent, manifest = _agent_spec(svc.settings, body.agent_kind)
    try:
        job = InvestigationJob(
            job_id=secrets.token_hex(16),
            case_id=case_id,
            snapshot_id=snapshot.snapshot_id,
            authorized_exhibits=tuple(exhibits),
            agent=agent,
            budget=body.budget or DEFAULT_BUDGET,
            objective=InvestigationObjective(question=body.question, queries=tuple(body.queries)),
            created_at=store.now().isoformat(),
        )
    except ValidationError:
        raise ApiError(
            422, "invalid_investigation", "The investigation job is not valid."
        ) from None
    record: dict[str, Any] = {"job": job.model_dump(mode="json"), "run": None, "leads": []}
    pins: dict[str, str] = {}
    if manifest is not None:
        record["agent_manifest"] = manifest.model_dump(mode="json")
        pins = {
            "prompt_sha256": manifest.prompt_sha256,
            "tool_schema_sha256": manifest.tool_schema_sha256,
            "model_revision": manifest.model_revision,
        }
    with store._lock:
        records = _records(store, case_id)
        if len(records) >= JOBS_MAX:
            raise ApiError(409, "too_many_investigations", f"A case keeps at most {JOBS_MAX} jobs.")
        _write(
            store,
            case_id,
            [*records, record],
            "investigation_job_created",
            investigation_id=job.job_id,
            snapshot_id=job.snapshot_id,
            n_exhibits=len(job.authorized_exhibits),
            agent_kind=job.agent.kind,
            agent_version=job.agent.version,
            tool_schema_version=job.tool_schema_version,
            objective_sha256=job.objective_sha256(),
            n_queries=len(job.objective.queries),
            budget=job.budget.model_dump(),
            **pins,
        )
    log.info("investigation created case=%s", SafeStr(case_id))
    return _out(case, record)


@cases_router.get(
    "/{case_id}/investigations/{job_id}",
    response_model=InvestigationOut,
    responses=error_responses(400, 404),
    summary="One investigation job with its run",
)
def get_investigation(
    case_id: CaseIdPath, job_id: JobIdPath, response: Response, store: Store
) -> InvestigationOut:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    with store._lock:
        records = _records(store, case_id)
    return _out(case, records[_find(records, job_id)])


@cases_router.post(
    "/{case_id}/investigations/{job_id}/run",
    response_model=InvestigationOut,
    responses=error_responses(400, 404, 409, 500),
    summary="Run a job once through its read-only tools; lead drafts go to its draft store",
)
def run_investigation(
    case_id: CaseIdPath, job_id: JobIdPath, response: Response, svc: Svc, store: Store
) -> InvestigationOut:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    with store._lock:
        records = _records(store, case_id)
        record = records[_find(records, job_id)]
    if record.get("run"):
        raise ApiError(409, "investigation_already_run", "This job has already run.")
    job = InvestigationJob.model_validate(record["job"])
    run, leads, model_run, safety = run_job(svc, store, job, record.get("agent_manifest"))
    freeze = freeze_evidence_pass(job, run, leads, store.now().isoformat())
    with store._lock:
        records = _records(store, case_id)
        i = _find(records, job_id)
        if records[i].get("run"):
            raise ApiError(409, "investigation_already_run", "This job has already run.")
        records[i] = {
            **records[i],
            "run": run.model_dump(mode="json"),
            "leads": [x.model_dump(mode="json") for x in leads],
            "model_run": model_run.model_dump(mode="json") if model_run else None,
            # Frozen before any note can be read (investigation_notes.py, pass 2).
            "freeze": freeze.model_dump(mode="json"),
            "safety": safety.model_dump(mode="json"),
        }
        model_counts: dict[str, Any] = (
            {
                "model_stop_reason": model_run.stop_reason,
                "n_model_turns": model_run.n_model_turns,
                "prompt_tokens": model_run.prompt_tokens,
                "completion_tokens": model_run.completion_tokens,
                "n_tool_calls_rejected": model_run.n_tool_calls_rejected,
                "n_citations_dropped": model_run.n_citations_dropped,
                "n_leads_dropped": model_run.n_leads_dropped,
                "n_leads_downgraded": model_run.n_leads_downgraded,
            }
            if model_run
            else {}
        )
        _write(
            store,
            case_id,
            records,
            "investigation_job_run",
            investigation_id=job.job_id,
            snapshot_id=job.snapshot_id,
            status=run.status,
            inconclusive_reason=run.inconclusive_reason,
            n_tool_calls=run.spend.n_tool_calls,
            n_refused=run.spend.n_refused,
            n_records_returned=run.spend.n_records_returned,
            n_bytes_returned=run.spend.n_bytes_returned,
            n_leads=run.n_leads,
            leads_digest=run.leads_digest,
            tool_calls_sha256=freeze.tool_calls_sha256,
            freeze_digest=freeze.freeze_digest,
            safety=safety.model_dump(mode="json", exclude={"schema_version"}),
            **model_counts,
        )
        record = records[i]
    log.info("investigation run case=%s status=%s", SafeStr(case_id), SafeStr(run.status))
    # `current` as the case is now: it may have changed while the agent ran.
    return _out(_get(store, case_id), record)


@cases_router.get(
    "/{case_id}/investigations/{job_id}/leads",
    response_model=InvestigationLeadsResponse,
    responses=error_responses(400, 404),
    summary="A job's lead drafts with their prose (deprecated: use lead-summaries)",
    deprecated=True,
)
def list_investigation_leads(
    case_id: CaseIdPath, job_id: JobIdPath, response: Response, store: Store
) -> InvestigationLeadsResponse:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    with store._lock:
        records = _records(store, case_id)
    record = records[_find(records, job_id)]
    return InvestigationLeadsResponse(
        job_id=job_id, leads=[load_lead_draft(x) for x in record.get("leads", [])]
    )
