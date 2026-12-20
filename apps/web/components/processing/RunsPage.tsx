"use client";

// Processing > Runs: every processing run of the requests in the queue, newest first, with its
// progress, failed items and retry. The selected run opens in the inspector with its items, each
// linked to the exhibit it became, and the request and case it belongs to. Runs are read from
// each request (GET .../lab/requests/{id}); blinded requests (an ER07 review session) are left out
// and counted.
import { useCallback, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { errorText } from "@/lib/api/client";
import { RUN_LABEL, labApi, type LabRequestOut, type ProcessingRunOut, type RunStatus } from "@/lib/api/lab";
import { readPrefs } from "@/lib/prefs";
import { AvailabilityState, Button, ButtonLink, DataTable, Facts, FilterBar, HelpTip, Inspector, InspectorSection, Panel, Timestamp, ViewHeader, type Column } from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import { Crumbs } from "@/components/global/frames";
import g from "@/components/global/global.module.css";
import { CaseLink, ExhibitLink, Progress, RunState, plural } from "./parts";

type Row = { key: string; caseId: string; caseName: string; requestId: string; inProgress: boolean; run: ProcessingRunOut };
const words = (s: string) => s.replaceAll("_", " ");

export function RunsPage() {
  const router = useRouter();
  const [rows, setRows] = useState<Row[] | null>(null);
  const [blinded, setBlinded] = useState(0);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [closed, setClosed] = useState(false);
  const [status, setStatus] = useState<RunStatus | "attention" | "">("");
  const [active, setActive] = useState<string | null>(null);
  const [zone, setZone] = useState("UTC");
  useEffect(() => setZone(readPrefs().zone), []);

  const load = useCallback(async () => {
    try {
      const q = await labApi.queue(closed);
      setBlinded(q.rows.filter((r) => r.blinded && r.n_runs > 0).length);
      const outs = await Promise.all(
        q.rows
          .filter((r) => r.n_runs > 0 && !r.blinded)
          .map((r) =>
            labApi
              .get(r.case_id, r.request_id)
              .then((o) => o)
              .catch(() => null),
          ),
      );
      const flat: Row[] = [];
      for (const o of outs.filter((x): x is LabRequestOut => !!x))
        for (const run of o.runs)
          flat.push({ key: `${o.request.case_id}/${o.request.request_id}/${run.run.run_id}`, caseId: o.request.case_id, caseName: o.case_name, requestId: o.request.request_id, inProgress: o.request.state === "in_progress", run });
      flat.sort((a, b) => b.run.run.created_at.localeCompare(a.run.run.created_at));
      setRows(flat);
      setError("");
    } catch {
      setError("Runs need the Ryuzaki service running on this computer.");
    }
  }, [closed]);
  useEffect(() => void load(), [load]);
  const running = rows?.some((r) => r.run.status === "running") ?? false;
  useEffect(() => {
    if (!running) return;
    const t = setTimeout(() => void load(), 1500);
    return () => clearTimeout(t);
  }, [running, rows, load]);

  const shown = useMemo(
    () =>
      (rows ?? []).filter((r) => {
        if (!status) return true;
        if (status === "attention") return r.run.throughput.n_failed > 0 && r.run.status !== "cancelled" && r.run.status !== "abandoned";
        return r.run.status === status;
      }),
    [rows, status],
  );
  const sel = shown.find((r) => r.key === active) ?? null;

  const retry = async (r: Row) => {
    setNote("");
    try {
      await labApi.retryRun(r.caseId, r.requestId, r.run.run.run_id);
      setNote(`Run ${r.run.run.run_id} of ${r.requestId}: failed items retried (attempt ${r.run.run.attempts.length + 1}).`);
      await load();
    } catch (e) {
      setError(errorText(e, "The run could not be retried."));
    }
  };
  const canRetry = (r: Row) => r.inProgress && r.run.throughput.n_failed > 0 && r.run.status !== "cancelled" && r.run.status !== "abandoned";

  const cols: Column<Row>[] = [
    { id: "run", header: "Run", cell: (r) => <span className={g.mono}>{r.run.run.run_id}</span>, width: "60px" },
    { id: "req", header: "Request", cell: (r) => <span className={g.mono}>{r.requestId}</span>, sortValue: (r) => r.requestId, width: "80px" },
    { id: "case", header: "Case", cell: (r) => <CaseLink caseId={r.caseId} name={r.caseName} />, sortValue: (r) => r.caseName, nowrap: true },
    { id: "status", header: "Status", cell: (r) => <RunState status={r.run.status} />, sortValue: (r) => r.run.status, width: "180px" },
    {
      id: "progress",
      header: "Progress",
      cell: (r) => <Progress done={r.run.throughput.n_committed} failed={r.run.throughput.n_failed} total={r.run.throughput.n_inputs} />,
      sortValue: (r) => r.run.throughput.n_failed,
      width: "170px",
    },
    { id: "att", header: "Attempts", cell: (r) => r.run.throughput.n_attempts, align: "end", width: "84px" },
    { id: "start", header: "Started", cell: (r) => <Timestamp value={r.run.run.created_at} zone={zone} />, sortValue: (r) => r.run.run.created_at, width: "180px" },
    {
      id: "act",
      header: <span className={g.muted}>Actions</span>,
      headerText: "Actions",
      cell: (r) =>
        canRetry(r) ? (
          <span onClick={(e) => e.stopPropagation()}>
            <Button small variant="primary" icon="refresh" onClick={() => void retry(r)}>
              Retry failed
            </Button>
          </span>
        ) : null,
      width: "130px",
    },
  ];
  const n = (s: (r: Row) => boolean) => (rows ?? []).filter(s).length;

  return (
    <main id="main" className={g.page}>
      <Crumbs trail={[{ label: "Processing", href: "/lab" }, { label: "Runs" }]} />
      <ViewHeader
        title="Runs"
        description="Processing runs of every request: progress, failed items and retry."
        help={
          <HelpTip title="Runs">
            A run sends a request&apos;s files through the intake queue. Retry reads the failed items again and is offered while the request is in progress. Open a run&apos;s request to start a new run or
            cancel one.
          </HelpTip>
        }
      />
      {error && <AvailabilityState kind="unavailable" title={error} action={{ label: "Try again", onClick: () => void load() }} />}
      {note && (
        <p className={g.status} role="status">
          {note}
        </p>
      )}
      {rows && (
        <ul className={g.summary} aria-label="Run counts">
          <li>
            <b>{rows.length}</b>
            {rows.length === 1 ? "run" : "runs"}
          </li>
          <li>
            <b>{n((r) => r.run.status === "running")}</b>running
          </li>
          <li data-tone={n((r) => r.run.throughput.n_failed > 0) ? "danger" : undefined}>
            <b>{n((r) => r.run.throughput.n_failed > 0)}</b>with failed items
          </li>
          {blinded > 0 && (
            <li>
              <b>{blinded}</b>withheld during a review session
            </li>
          )}
        </ul>
      )}
      {rows && (
        <Panel flush aria-label="Runs">
          <FilterBar count={shown.length === rows.length ? plural(rows.length, "run") : `${shown.length} of ${plural(rows.length, "run")}`} active={!!status} onReset={() => setStatus("")}>
            <select className={u.input} style={{ width: "auto" }} aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value as RunStatus | "attention" | "")}>
              <option value="">Every status</option>
              <option value="attention">Needs attention (failed items)</option>
              {(Object.keys(RUN_LABEL) as RunStatus[]).map((s) => (
                <option key={s} value={s}>
                  {RUN_LABEL[s]}
                </option>
              ))}
            </select>
            <label className={g.inline}>
              <input type="checkbox" checked={closed} onChange={(e) => setClosed(e.target.checked)} />
              Include closed requests
            </label>
          </FilterBar>
          <DataTable
            caption="Processing runs of every request"
            hideCaption
            columns={cols}
            rows={shown}
            rowKey={(r) => r.key}
            rowAttrs={(r) => ({ "data-run": r.key })}
            activeKey={active}
            onActiveChange={(k) => setActive(k)}
            onOpen={(r) => router.push(`/lab/${r.caseId}/${r.requestId}`)}
            empty={
              <AvailabilityState kind="empty" inline title="No runs" action={{ label: "Open requests", href: "/lab" }}>
                A run is started from a request that is in progress.
              </AvailabilityState>
            }
          />
        </Panel>
      )}
      {!rows && !error && <p className={g.note}>Reading runs…</p>}
      {sel && (
        <Inspector
          title={`Run ${sel.run.run.run_id}`}
          subtitle={`${sel.requestId} · ${sel.caseName}`}
          onClose={() => setActive(null)}
          actions={
            <ButtonLink href={`/lab/${sel.caseId}/${sel.requestId}`} small icon="external">
              Request
            </ButtonLink>
          }
        >
          <InspectorSection title="Run">
            <Facts
              items={[
                ["Status", <RunState key="s" status={sel.run.status} />],
                ["Inputs", sel.run.throughput.n_inputs],
                ["Committed", sel.run.throughput.n_committed],
                ["Failed", sel.run.throughput.n_failed],
                ["Duplicate", sel.run.throughput.n_duplicate],
                ["Attempts", sel.run.throughput.n_attempts],
                ["Started", <Timestamp key="t" value={sel.run.run.created_at} zone={zone} />],
                ["Case", <CaseLink key="c" caseId={sel.caseId} name={sel.caseName} />],
              ]}
            />
            {canRetry(sel) && (
              <div style={{ marginTop: 10 }}>
                <Button small variant="primary" icon="refresh" onClick={() => void retry(sel)}>
                  Retry failed
                </Button>
              </div>
            )}
          </InspectorSection>
          <InspectorSection title="Items">
            <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 6, fontSize: "var(--fs-sm)" }}>
              {sel.run.items.map((i) => (
                <li key={i.item_id} style={{ display: "grid", gridTemplateColumns: "36px minmax(0,1fr) auto", gap: 8, alignItems: "baseline" }}>
                  <span className={g.mono}>{i.item_id}</span>
                  <span>
                    {i.failure_code ? (
                      <span className={g.state} data-tone="danger">
                        failed: {words(i.failure_code)}
                      </span>
                    ) : (
                      words(i.state)
                    )}
                    {i.failures?.length ? <span className={g.muted}> · history: {i.failures.map(words).join(", then ")}</span> : null}
                  </span>
                  {i.file_id ? <ExhibitLink caseId={sel.caseId} fileId={i.file_id} /> : <span className={g.muted}>No exhibit</span>}
                </li>
              ))}
            </ul>
          </InspectorSection>
        </Inspector>
      )}
    </main>
  );
}
