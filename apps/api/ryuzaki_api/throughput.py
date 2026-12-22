"""Lab throughput (competitor gap 9): stage latency, failures and counts, plus review-queue
metrics, each with its provenance. `GET /v1/lab/throughput`.

Every number is computed on the request from records already kept, never stored or estimated:

- Stage latency, from the audit trail, per intake item: `upload` (intake_batch_opened ->
  first intake_item_stored), `check_and_commit` (first intake_item_stored -> case_file_added)
  and `end_to_end` (intake_batch_opened -> case_file_added); per job spec, `approval_wait`
  (job_spec_submitted -> job_spec_approved). Median and 95th percentile by nearest rank; the
  95th percentile is null below 20 samples (`insufficient_samples`), and a stage with no sample
  is `unavailable` with null values.
- Failures, from the audit trail: intake_item_failed by failure code, job_spec_invalidated by
  reason, with event, item and case counts.
- Counts: jobs by status and items by state (intake batch files), specs by approval state (job
  spec files), executions and resumes (audit trail).
- Review queue, from each case's lead reviews (AI-3) as stored: open, decided by outcome,
  promoted, invalidations, the age of the oldest open review and queued-to-first-decision time.

Only the cases on this computer are read (a deleted case's trail entries are not counted). The
response names the last trail entry it read (`audit_head_sha256`), so each audit-derived number
can be recomputed from the trail up to that entry. Ids, codes and times only: no names, no text.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any, Literal

from fastapi import Response
from ryuzaki_core.job_specs import P95_MIN_SAMPLES, nearest_rank
from ryuzaki_core.lab import run_status

from .cases import CaseStore, Store
from .intake import Runner
from .job_specs import _specs
from .lab import lab_router
from .lead_reviews import _stored as _lead_reviews
from .transport_job_specs import (
    CountRow,
    FailureCount,
    Provenance,
    ReviewQueueMetric,
    StageLatency,
    ThroughputResponse,
)

_STAGE_EVENTS = (
    "intake_batch_opened",
    "intake_item_stored",
    "case_file_added",
    "job_spec_submitted",
    "job_spec_approved",
)


def _t(e: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(e["time"])


def _audit_prov(events: list[str], used: list[dict[str, Any]]) -> Provenance:
    seqs = [int(e["seq"]) for e in used]
    return Provenance(
        source="audit_trail",
        events=events,
        n_records=len(used),
        n_cases=len({e.get("case_id") for e in used}),
        audit_seq_first=min(seqs) if seqs else None,
        audit_seq_last=max(seqs) if seqs else None,
    )


Status = Literal["ok", "insufficient_samples", "unavailable"]


def _summary(values: list[float]) -> tuple[Status, float | None, float | None, float | None]:
    if not values:
        return "unavailable", None, None, None
    v = sorted(values)
    p95 = nearest_rank(v, 0.95) if len(v) >= P95_MIN_SAMPLES else None
    status: Status = "ok" if p95 is not None else "insufficient_samples"
    return status, nearest_rank(v, 0.5), p95, v[-1]


def _stage(
    stage: Any, events: list[str], pairs: list[tuple[dict[str, Any], dict[str, Any]]]
) -> StageLatency:
    values = [max(0.0, (_t(b) - _t(a)).total_seconds()) for a, b in pairs]
    status, p50, p95, top = _summary(values)
    used = [e for p in pairs for e in p]
    used = list({int(e["seq"]): e for e in used}.values())
    return StageLatency(
        stage=stage,
        n=len(values),
        status=status,
        p50_seconds=p50,
        p95_seconds=p95,
        max_seconds=top,
        provenance=_audit_prov(events, used),
    )


def _first(entries: Iterable[dict[str, Any]], key: Any) -> dict[Any, dict[str, Any]]:
    out: dict[Any, dict[str, Any]] = {}
    for e in entries:
        k = key(e)
        if k is not None:
            out.setdefault(k, e)
    return out


def _stages(entries: list[dict[str, Any]]) -> list[StageLatency]:
    by: dict[str, list[dict[str, Any]]] = {n: [] for n in _STAGE_EVENTS}
    for e in entries:
        if e["event"] in by:
            by[e["event"]].append(e)
    opened = _first(by["intake_batch_opened"], lambda e: e.get("intake_batch_id"))

    def item(e: dict[str, Any]) -> tuple[str, str] | None:
        b, i = e.get("intake_batch_id"), e.get("intake_item_id")
        return (b, i) if b and i else None

    stored = _first(by["intake_item_stored"], item)
    added = _first(by["case_file_added"], item)
    upload = [(opened[k[0]], s) for k, s in stored.items() if k[0] in opened]
    commit = [(stored[k], a) for k, a in added.items() if k in stored]
    whole = [(opened[k[0]], a) for k, a in added.items() if k[0] in opened]

    def spec(e: dict[str, Any]) -> tuple[str, str] | None:
        s = e.get("job_spec_id")
        return (e["case_id"], s) if s else None

    submitted = _first(by["job_spec_submitted"], spec)
    approved = _first(by["job_spec_approved"], spec)
    wait = [(submitted[k], a) for k, a in approved.items() if k in submitted]
    return [
        _stage("upload", ["intake_batch_opened", "intake_item_stored"], upload),
        _stage("check_and_commit", ["intake_item_stored", "case_file_added"], commit),
        _stage("end_to_end", ["intake_batch_opened", "case_file_added"], whole),
        _stage("approval_wait", ["job_spec_submitted", "job_spec_approved"], wait),
    ]


def _failures(entries: list[dict[str, Any]]) -> list[FailureCount]:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for e in entries:
        if e["event"] == "intake_item_failed":
            groups.setdefault(("intake_failure", str(e.get("failure_code"))), []).append(e)
        elif e["event"] == "job_spec_invalidated":
            groups.setdefault(("spec_invalidation", str(e.get("reason_code"))), []).append(e)
    out = []
    for (kind, code), es in sorted(groups.items(), key=lambda kv: (kv[0][0], -len(kv[1]), kv[0])):
        if kind == "intake_failure":
            items = {(e.get("intake_batch_id"), e.get("intake_item_id")) for e in es}
            event = "intake_item_failed"
        else:
            items = {(e.get("case_id"), e.get("job_spec_id")) for e in es}
            event = "job_spec_invalidated"
        out.append(
            FailureCount(
                code=code,
                kind=kind,
                n_events=len(es),
                n_items=len(items),
                n_cases=len({e.get("case_id") for e in es}),
                provenance=_audit_prov([event], es),
            )
        )
    return out


def _counts(
    batches: list[dict[str, Any]], specs: list[Any], entries: list[dict[str, Any]]
) -> list[CountRow]:
    nb = len({b["case_id"] for b in batches})
    pb = Provenance(source="intake_batches", n_records=len(batches), n_cases=nb)
    rows: list[CountRow] = []
    tally: dict[str, int] = {}
    for b in batches:
        s = run_status(b["state"])
        tally[s] = tally.get(s, 0) + 1
    rows += [
        CountRow(group="job_status", key=k, n=n, provenance=pb) for k, n in sorted(tally.items())
    ]
    tally = {}
    for b in batches:
        for i in b["items"]:
            tally[i["state"]] = tally.get(i["state"], 0) + 1
    rows += [
        CountRow(group="item_state", key=k, n=n, provenance=pb) for k, n in sorted(tally.items())
    ]
    ps = Provenance(
        source="job_specs", n_records=len(specs), n_cases=len({s.scope.case_id for s in specs})
    )
    tally = {}
    for s in specs:
        tally[s.approval_state] = tally.get(s.approval_state, 0) + 1
    rows += [
        CountRow(group="approval_state", key=k, n=n, provenance=ps)
        for k, n in sorted(tally.items())
    ]
    for event, key in (("job_spec_executed", "executed"), ("job_spec_resumed", "resumed")):
        es = [e for e in entries if e["event"] == event]
        rows.append(
            CountRow(group="executions", key=key, n=len(es), provenance=_audit_prov([event], es))
        )
    return rows


def _review_queue(store: CaseStore, case_ids: list[str], now: datetime) -> list[ReviewQueueMetric]:
    recs: list[dict[str, Any]] = []
    cases_with = 0
    for case_id in case_ids:
        found = _lead_reviews(store, case_id)
        cases_with += bool(found)
        recs += found
    prov = Provenance(source="lead_reviews", n_records=len(recs), n_cases=cases_with)

    def current(r: dict[str, Any]) -> str | None:
        d = next((d for d in reversed(r["decisions"]) if d["round"] == r["round"]), None)
        return str(d["decision"]) if d else None

    open_ = [r for r in recs if current(r) is None and not r.get("promoted")]
    since = [
        datetime.fromisoformat(
            r["invalidations"][-1]["at"] if r["invalidations"] else r["queued_at"]
        )
        for r in open_
    ]
    waits = [
        (
            datetime.fromisoformat(r["decisions"][0]["decided_at"])
            - datetime.fromisoformat(r["queued_at"])
        ).total_seconds()
        for r in recs
        if r["decisions"]
    ]
    status, p50, p95, _ = _summary(waits)

    def count(metric: Any, n: int, unit: Any = "reviews") -> ReviewQueueMetric:
        return ReviewQueueMetric(
            metric=metric, value=float(n), unit=unit, n=len(recs), status="ok", provenance=prov
        )

    decided = [current(r) for r in recs]
    oldest = max(((now - t).total_seconds() for t in since), default=None)
    return [
        count("open", len(open_)),
        count("verified", decided.count("verified")),
        count("rejected", decided.count("rejected")),
        count("unresolved", decided.count("unresolved")),
        count("promoted", sum(1 for r in recs if r.get("promoted"))),
        count("invalidations", sum(len(r["invalidations"]) for r in recs), "events"),
        ReviewQueueMetric(
            metric="oldest_open_age",
            value=oldest,
            unit="seconds",
            n=len(open_),
            status="ok" if oldest is not None else "unavailable",
            provenance=prov,
        ),
        ReviewQueueMetric(
            metric="queued_to_first_decision",
            value=p50,
            unit="seconds",
            n=len(waits),
            status=status,
            p95_seconds=p95,
            provenance=prov,
        ),
    ]


@lab_router.get(
    "/throughput",
    response_model=ThroughputResponse,
    summary="Stage latency, failures, counts and review-queue metrics, each with provenance",
)
def lab_throughput(response: Response, store: Store, runner: Runner) -> ThroughputResponse:
    response.headers["Cache-Control"] = "no-store"
    case_ids = [v["case_id"] for v in store.list()]
    batches: list[dict[str, Any]] = []
    specs: list[Any] = []
    for case_id in case_ids:
        runner.access(case_id)
    with store._lock:
        for case_id in case_ids:
            batches += runner.batches(case_id)
            specs += _specs(store, case_id)
        all_entries = store._audit.entries()
        now = store.now()
        review = _review_queue(store, case_ids, now)
    live = set(case_ids)
    entries = [e for e in all_entries if e.get("case_id") in live]
    return ThroughputResponse(
        as_of=now,
        n_cases=len(case_ids),
        audit_entries=len(entries),
        audit_head_sha256=all_entries[-1]["entry_sha256"] if all_entries else None,
        stages=_stages(entries),
        failures=_failures(entries),
        counts=_counts(batches, specs, entries),
        review_queue=review,
    )
