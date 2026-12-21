"use client";

// Processing > Jobs, gap 9: approved job specs (submitted and run by the local CLI; approved
// here by the lab manager, binding the scope digest shown) and the throughput summary (stage
// latency, failures, counts and review-queue metrics), every number with its provenance. Values
// come from GET /v1/lab/job-specs and /v1/lab/throughput; nothing is computed or filled in here.
import { useState } from "react";
import { RUN_LABEL, type RunStatus } from "@/lib/api/lab";
import {
  jobSpecsApi,
  type CountRow,
  type FailureCount,
  type JobSpecRow,
  type JobSpecs,
  type Provenance,
  type ReviewQueueMetric,
  type StageLatency,
  type Throughput,
} from "@/lib/api/jobSpecs";
import { ApiError } from "@/lib/api/client";
import {
  AvailabilityState,
  DataTable,
  HelpTip,
  Panel,
  Timestamp,
  type Column,
} from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import g from "@/components/global/global.module.css";
import { CaseLink, RunState, plural } from "./parts";

const words = (s: string) => s.replaceAll("_", " ");

export const seconds = (s: number | null | undefined) => {
  if (s === null || s === undefined) return "";
  if (s < 60) return `${s.toFixed(s < 10 ? 1 : 0)} s`;
  if (s < 3600) return `${(s / 60).toFixed(1)} min`;
  return `${(s / 3600).toFixed(1)} h`;
};

const APPROVAL: Record<string, string> = {
  awaiting_approval: "Awaiting approval",
  approved: "Approved",
  invalidated: "Invalidated",
};

const APPROVAL_TONE: Record<string, string | undefined> = { invalidated: "danger", awaiting_approval: "muted" };

function approvalText(r: JobSpecRow, zone: string) {
  const at = r.invalidated_at ?? r.approved_at;
  if (!at) return <span className={g.muted}>None</span>;
  const who = r.invalidated_at ? r.invalidation_reason : r.approved_by_role;
  return (
    <span>
      {words(who ?? "")}, <Timestamp value={at} zone={zone} />
    </span>
  );
}

/** "Audit trail: intake_batch_opened to intake_item_stored, 12 entries in 2 cases, seq 4–88". */
export function provenanceText(p: Provenance): string {
  if (p.source === "audit_trail") {
    const ev = p.events.join(p.events.length === 2 ? " to " : ", ");
    let seq = "";
    if (p.audit_seq_first != null) seq = p.audit_seq_first === p.audit_seq_last ? `, seq ${p.audit_seq_first}` : `, seq ${p.audit_seq_first}–${p.audit_seq_last}`;
    return `Audit trail: ${ev}, ${plural(p.n_records, "entry", "entries")} in ${plural(p.n_cases, "case")}${seq}`;
  }
  const what = { intake_batches: "Intake batches", job_specs: "Job spec files", lead_reviews: "Lead reviews" }[p.source];
  return `${what}: ${plural(p.n_records, "record")} in ${plural(p.n_cases, "case")}`;
}

function SpecStatus({ r }: { r: JobSpecRow }) {
  if (r.status === "awaiting_approval" || r.status === "approved" || r.status === "invalidated") {
    return (
      <span className={g.state} data-tone={APPROVAL_TONE[r.status]}>
        {APPROVAL[r.status]}
      </span>
    );
  }
  return <RunState status={r.status as RunStatus} />;
}

export function JobSpecsPanel({ specs, zone, onChanged }: { specs: JobSpecs; zone: string; onChanged: () => void }) {
  const [error, setError] = useState("");
  const approve = async (r: JobSpecRow) => {
    try {
      await jobSpecsApi.approve(r.case_id, r.spec_id, r.scope_digest);
      setError("");
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "The approval was not recorded.");
    }
    onChanged();
  };
  const cols: Column<JobSpecRow>[] = [
    { id: "spec", header: "Spec", cell: (r) => <span className={g.mono}>{r.spec_id}</span>, sortValue: (r) => r.spec_id, width: "56px" },
    { id: "case", header: "Case", cell: (r) => <CaseLink caseId={r.case_id} name={r.case_name} />, sortValue: (r) => r.case_name, nowrap: true },
    { id: "req", header: "Request", cell: (r) => <span className={g.mono}>{r.request_id}</span>, width: "72px" },
    { id: "src", header: "Sources", cell: (r) => plural(r.n_sources, "file"), sortValue: (r) => r.n_sources, align: "end", width: "80px" },
    {
      id: "scope",
      header: "Scope digest",
      cell: (r) => (
        <span className={g.mono} title={r.scope_digest}>
          {r.scope_digest.slice(0, 12)}
        </span>
      ),
      width: "110px",
    },
    {
      id: "approval",
      header: "Approval",
      cell: (r) => approvalText(r, zone),
    },
    { id: "status", header: "Status", cell: (r) => <SpecStatus r={r} />, sortValue: (r) => r.status, width: "170px" },
    {
      id: "out",
      header: "Committed",
      cell: (r) => (r.n_committed == null ? <span className={g.muted}>Not run</span> : `${r.n_committed} of ${r.n_sources}${r.run_id ? ` (${r.run_id})` : ""}`),
      sortValue: (r) => r.n_committed ?? -1,
      width: "120px",
    },
    {
      id: "act",
      header: <span className={g.muted}>Actions</span>,
      cell: (r) =>
        r.approval_state === "awaiting_approval" && !r.blinded ? (
          <button type="button" className={u.link} onClick={(e) => (e.stopPropagation(), void approve(r))}>
            Approve as lab manager
          </button>
        ) : null,
      width: "170px",
    },
  ];
  return (
    <Panel
      flush
      title="Job specs"
      titleId="job-specs-title"
      meta={plural(specs.rows.length, "spec")}
      help={
        <HelpTip title="Job specs">
          A job spec is a scoped request (case, request and declared source files with their
          SHA-256) submitted from the local runner. Approving it binds the scope digest shown; the
          runner can then execute it once. Running it again with the same key resumes the same
          execution. A changed or missing source ends the approval for good: submit a new spec.
          Role labels are recorded, not authenticated.
        </HelpTip>
      }
    >
      {error && <p className={g.panelNote} role="alert">{error}</p>}
      <DataTable
        caption="Job specs of every case"
        hideCaption
        columns={cols}
        rows={specs.rows}
        rowKey={(r) => `${r.case_id}/${r.spec_id}`}
        rowAttrs={(r) => ({ "data-spec": `${r.case_id}/${r.spec_id}` })}
        empty={
          <AvailabilityState kind="empty" inline title="No job specs">
            Submit one with <code>python -m ryuzaki_api.jobs_cli submit</code>.
          </AvailabilityState>
        }
      />
    </Panel>
  );
}

const STAGE: Record<StageLatency["stage"], string> = {
  upload: "Upload (batch opened to file stored)",
  check_and_commit: "Check and commit (stored to exhibit)",
  end_to_end: "End to end (batch opened to exhibit)",
  approval_wait: "Approval wait (submitted to approved)",
};

const METRIC: Record<ReviewQueueMetric["metric"], string> = {
  open: "Open reviews",
  verified: "Verified",
  rejected: "Rejected",
  unresolved: "Unresolved",
  promoted: "Promoted",
  invalidations: "Invalidations",
  oldest_open_age: "Oldest open review",
  queued_to_first_decision: "Queued to first decision (median)",
};

const GROUP: Record<CountRow["group"], string> = {
  job_status: "Jobs",
  item_state: "Items",
  approval_state: "Job specs",
  executions: "Executions",
};

function countKey(c: CountRow): string {
  if (c.group === "job_status" && c.key in RUN_LABEL) return RUN_LABEL[c.key as RunStatus];
  if (c.group === "approval_state" && c.key in APPROVAL) return APPROVAL[c.key] ?? c.key;
  return words(c.key);
}

function metricValue(m: ReviewQueueMetric) {
  if (m.value == null) return <span className={g.muted}>Unavailable</span>;
  if (m.unit !== "seconds") return m.value;
  return `${seconds(m.value)}${m.p95_seconds != null ? `, 95th percentile ${seconds(m.p95_seconds)}` : ""}`;
}

const Unavailable = ({ why }: { why: string }) => <span className={g.muted}>{why}</span>;

export function ThroughputPanel({ t, zone }: { t: Throughput; zone: string }) {
  const src = <T,>(get: (r: T) => Provenance): Column<T> => ({
    id: "src",
    header: "Source",
    cell: (r) => <span className={g.note}>{provenanceText(get(r))}</span>,
  });
  const stageCols: Column<StageLatency>[] = [
    { id: "stage", header: "Stage", cell: (s) => STAGE[s.stage] },
    { id: "n", header: "Samples", cell: (s) => s.n, align: "end", width: "80px" },
    { id: "p50", header: "Median", cell: (s) => (s.p50_seconds == null ? <Unavailable why="Unavailable" /> : seconds(s.p50_seconds)), align: "end", width: "90px" },
    {
      id: "p95",
      header: "95th percentile",
      cell: (s) => (s.p95_seconds == null ? <Unavailable why={s.status === "unavailable" ? "Unavailable" : "Under 20 samples"} /> : seconds(s.p95_seconds)),
      align: "end",
      width: "150px",
    },
    { id: "max", header: "Longest", cell: (s) => (s.max_seconds == null ? <Unavailable why="Unavailable" /> : seconds(s.max_seconds)), align: "end", width: "90px" },
    src((s) => s.provenance),
  ];
  const failCols: Column<FailureCount>[] = [
    { id: "code", header: "Failure", cell: (f) => `${f.kind === "spec_invalidation" ? "Approval invalidated: " : ""}${words(f.code)}` },
    { id: "n", header: "Events", cell: (f) => f.n_events, align: "end", width: "70px" },
    { id: "items", header: "Items", cell: (f) => f.n_items, align: "end", width: "70px" },
    { id: "cases", header: "Cases", cell: (f) => f.n_cases, align: "end", width: "70px" },
    src((f) => f.provenance),
  ];
  const countCols: Column<CountRow>[] = [
    { id: "g", header: "Of", cell: (c) => GROUP[c.group], width: "110px" },
    { id: "k", header: "State", cell: countKey },
    { id: "n", header: "Count", cell: (c) => c.n, align: "end", width: "70px" },
    src((c) => c.provenance),
  ];
  const reviewCols: Column<ReviewQueueMetric>[] = [
    { id: "m", header: "Measure", cell: (m) => METRIC[m.metric] },
    {
      id: "v",
      header: "Value",
      cell: metricValue,
      align: "end",
      width: "220px",
    },
    { id: "n", header: "Of reviews", cell: (m) => m.n, align: "end", width: "90px" },
    src((m) => m.provenance),
  ];
  const asOf = (
    <span>
      As of <Timestamp value={t.as_of} zone={zone} />, {plural(t.n_cases, "case")}
      {t.audit_head_sha256 ? `, trail entry ${t.audit_head_sha256.slice(0, 12)}` : ""}
    </span>
  );
  return (
    <>
      <Panel
        flush
        title="Stage latency"
        titleId="stage-latency-title"
        meta={asOf}
        help={
          <HelpTip title="Throughput">
            Computed on each read from the audit trail, the intake batches, the job spec files and
            the lead reviews of the cases on this computer. Median and 95th percentile by nearest
            rank; the 95th percentile is not given below 20 samples. Nothing here is estimated.
          </HelpTip>
        }
      >
        <DataTable caption="Stage latency" hideCaption columns={stageCols} rows={t.stages} rowKey={(s) => s.stage} rowAttrs={(s) => ({ "data-stage": s.stage })} />
      </Panel>
      <Panel flush title="Failures" titleId="failures-title">
        <DataTable
          caption="Failures"
          hideCaption
          columns={failCols}
          rows={t.failures}
          rowKey={(f) => `${f.kind}/${f.code}`}
          rowAttrs={(f) => ({ "data-failure": f.code })}
          empty={<AvailabilityState kind="empty" inline title="No failures recorded" />}
        />
      </Panel>
      <Panel flush title="Counts" titleId="counts-title">
        <DataTable caption="Counts" hideCaption columns={countCols} rows={t.counts} rowKey={(c) => `${c.group}/${c.key}`} rowAttrs={(c) => ({ "data-count": `${c.group}/${c.key}` })} />
      </Panel>
      <Panel flush title="Review queue" titleId="review-queue-title" meta="Lead reviews (original-first verification)">
        <DataTable caption="Review queue" hideCaption columns={reviewCols} rows={t.review_queue} rowKey={(m) => m.metric} rowAttrs={(m) => ({ "data-metric": m.metric })} />
      </Panel>
    </>
  );
}
