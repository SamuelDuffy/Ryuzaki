"use client";

// Processing > Jobs (LE04, first slice): every intake batch and lab run on this computer from one
// read endpoint (GET /v1/lab/jobs): status, attempts and timings. A batch a lab run processes is
// listed once, as that run. Read-only: retry and cancel stay in Intake, Runs and the request.
import { useCallback, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { RUN_LABEL, type RunStatus } from "@/lib/api/lab";
import { jobsApi, type JobRow, type Jobs } from "@/lib/api/custody";
import { readPrefs } from "@/lib/prefs";
import {
  AvailabilityState,
  DataTable,
  FilterBar,
  HelpTip,
  Panel,
  Timestamp,
  ViewHeader,
  type Column,
} from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import { Crumbs } from "@/components/global/frames";
import g from "@/components/global/global.module.css";
import { CaseLink, Progress, RunState, plural } from "./parts";
import { jobSpecsApi, type JobSpecs, type Throughput } from "@/lib/api/jobSpecs";
import { JobSpecsPanel, ThroughputPanel } from "./JobAutomation";

const duration = (s: number | null | undefined) => {
  if (s === null || s === undefined) return "";
  if (s < 60) return `${Math.round(s)} s`;
  if (s < 3600) return `${Math.round(s / 60)} min`;
  return `${(s / 3600).toFixed(1)} h`;
};

export function JobsPage() {
  const router = useRouter();
  const [jobs, setJobs] = useState<Jobs | null>(null);
  const [error, setError] = useState("");
  const [status, setStatus] = useState<RunStatus | "">("");
  const [zone, setZone] = useState("UTC");
  const [specs, setSpecs] = useState<JobSpecs | null>(null);
  const [throughput, setThroughput] = useState<Throughput | null>(null);
  const load = useCallback(async () => {
    try {
      const [j, s, t] = await Promise.all([jobsApi.list(), jobSpecsApi.list(), jobSpecsApi.throughput()]);
      setJobs(j);
      setSpecs(s);
      setThroughput(t);
      setError("");
    } catch {
      setError("Jobs need the Ryuzaki service running on this computer.");
    }
  }, []);
  useEffect(() => {
    setZone(readPrefs().zone);
    void load();
  }, [load]);
  const running = jobs?.rows.some((r) => r.status === "running") ?? false;
  useEffect(() => {
    if (!running) return;
    const t = setTimeout(() => void load(), 1500);
    return () => clearTimeout(t);
  }, [running, jobs, load]);
  const rows = useMemo(
    () => (jobs?.rows ?? []).filter((r) => !status || r.status === status),
    [jobs, status],
  );

  const cols: Column<JobRow>[] = [
    {
      id: "kind",
      header: "Job",
      cell: (r) =>
        r.kind === "lab_run"
          ? `Lab run ${r.run_id} of ${r.request_id}`
          : "Intake batch",
      sortValue: (r) => r.kind,
      width: "160px",
    },
    {
      id: "case",
      header: "Case",
      cell: (r) => <CaseLink caseId={r.case_id} name={r.case_name} />,
      sortValue: (r) => r.case_name,
      nowrap: true,
    },
    {
      id: "status",
      header: "Status",
      cell: (r) => <RunState status={r.status} />,
      sortValue: (r) => r.status,
      width: "180px",
    },
    {
      id: "progress",
      header: "Items",
      cell: (r) => (
        <Progress done={r.n_committed} failed={r.n_failed} total={r.n_items} />
      ),
      sortValue: (r) => r.n_failed,
      width: "170px",
    },
    {
      id: "att",
      header: "Attempts",
      cell: (r) => r.attempts,
      sortValue: (r) => r.attempts,
      align: "end",
      width: "84px",
    },
    {
      id: "start",
      header: "Started",
      cell: (r) => <Timestamp value={r.created_at} zone={zone} />,
      sortValue: (r) => r.created_at,
      width: "180px",
    },
    {
      id: "last",
      header: "Last change",
      cell: (r) => <Timestamp value={r.updated_at} zone={zone} />,
      sortValue: (r) => r.updated_at,
      width: "180px",
    },
    {
      id: "took",
      header: "Took",
      cell: (r) => duration(r.elapsed_seconds),
      sortValue: (r) => r.elapsed_seconds ?? -1,
      align: "end",
      width: "72px",
    },
  ];

  return (
    <main id="main" className={g.page}>
      <Crumbs
        trail={[{ label: "Processing", href: "/lab" }, { label: "Jobs" }]}
      />
      <ViewHeader
        title="Jobs"
        description="Every intake batch and lab run, approved job specs, and throughput with its sources."
        help={
          <HelpTip title="Jobs">
            One list of the processing on this computer. A batch that a
            request&apos;s run processes is shown once, as that run. Attempts
            count the first attempt and every retry. Retry and cancel are in
            Intake, Runs and the request. Enter opens the request or the
            case&apos;s intake.
          </HelpTip>
        }
      />
      {error && (
        <AvailabilityState
          kind="unavailable"
          title={error}
          action={{ label: "Try again", onClick: () => void load() }}
        />
      )}
      {jobs && (
        <ul className={g.summary} aria-label="Job counts">
          <li>
            <b>{jobs.n_total}</b>
            {jobs.n_total === 1 ? "job" : "jobs"}
          </li>
          {(Object.keys(RUN_LABEL) as RunStatus[])
            .filter((s) => jobs.n_by_status[s])
            .map((s) => (
              <li
                key={s}
                data-tone={s === "completed_with_errors" ? "danger" : undefined}
              >
                <b>{jobs.n_by_status[s]}</b>
                {RUN_LABEL[s].toLowerCase()}
              </li>
            ))}
        </ul>
      )}
      {jobs && (
        <Panel flush aria-label="Jobs">
          <FilterBar
            count={
              rows.length === jobs.rows.length
                ? plural(jobs.n_total, "job")
                : `${rows.length} of ${plural(jobs.n_total, "job")}`
            }
            active={!!status}
            onReset={() => setStatus("")}
          >
            <select
              className={u.input}
              style={{ width: "auto" }}
              aria-label="Status"
              value={status}
              onChange={(e) => setStatus(e.target.value as RunStatus | "")}
            >
              <option value="">Every status</option>
              {(Object.keys(RUN_LABEL) as RunStatus[]).map((s) => (
                <option key={s} value={s}>
                  {RUN_LABEL[s]}
                </option>
              ))}
            </select>
          </FilterBar>
          <DataTable
            caption="Intake batches and lab runs of every case"
            hideCaption
            columns={cols}
            rows={rows}
            rowKey={(r) => r.job_id}
            rowAttrs={(r) => ({ "data-job": r.job_id })}
            onOpen={(r) =>
              router.push(
                r.kind === "lab_run"
                  ? `/lab/${r.case_id}/${r.request_id}`
                  : "/lab/intake",
              )
            }
            empty={
              <AvailabilityState kind="empty" inline title="No jobs">
                Files added to a case and processing runs appear here.
              </AvailabilityState>
            }
          />
        </Panel>
      )}
      {specs && <JobSpecsPanel specs={specs} zone={zone} onChanged={() => void load()} />}
      {throughput && <ThroughputPanel t={throughput} zone={zone} />}
      {!jobs && !error && <p className={g.note}>Reading jobs…</p>}
    </main>
  );
}
