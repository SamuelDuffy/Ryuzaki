"use client";

// A request's processing runs. Each run is an RP02 intake batch whose items were declared (size
// and SHA-256) before any byte was sent; status, counts and failure history are read from the
// batch every time. The selected run's items are listed below the runs, each with its declared
// digest, state, the exhibit it became and its failure history.
import { useState } from "react";
import { errorText } from "@/lib/api/client";
import { intakeApi } from "@/lib/api/intake";
import { labApi, type LabRequestOut, type ProcessingRunOut } from "@/lib/api/lab";
import { bytesText } from "@/lib/api/settings";
import { Button, DataTable, HelpTip, Panel, Timestamp, type Column } from "@/components/ui";
import g from "@/components/global/global.module.css";
import type { Act } from "./RequestPage";
import { ExhibitLink, Progress, RunState } from "./parts";

type Item = ProcessingRunOut["items"][number];
const words = (s: string) => s.replaceAll("_", " ");

export function RunsPanel({
  caseId,
  out,
  onAct,
  onError,
  onReload,
  zone,
}: {
  caseId: string;
  out: LabRequestOut;
  onAct: Act;
  onError: (m: string) => void;
  onReload: () => void;
  zone: string;
}) {
  const req = out.request;
  const [busy, setBusy] = useState(false);
  const [picked, setPicked] = useState<string | null>(null);
  const canRun = req.state === "in_progress";
  const last = out.runs[out.runs.length - 1]?.run.run_id ?? null;
  const active = out.runs.find((r) => r.run.run_id === picked) ?? out.runs.find((r) => r.run.run_id === last) ?? null;

  const start = async (files: File[]) => {
    if (!files.length) return;
    setBusy(true);
    try {
      // Inputs are declared (size, SHA-256) and the run registered before any byte is sent.
      const batch = await intakeApi.open(caseId, files);
      await labApi.startRun(caseId, req.request_id, batch.batch_id);
      for (const [k, f] of files.entries()) {
        const item = batch.items[k];
        if (item) await intakeApi.upload(caseId, batch.batch_id, item.item_id, f);
      }
    } catch (e) {
      onError(errorText(e, "The run could not be started."));
    } finally {
      setBusy(false);
      onReload();
    }
  };
  const retry = (r: ProcessingRunOut) =>
    void onAct(labApi.retryRun(caseId, req.request_id, r.run.run_id), `Run ${r.run.run_id}: failed items retried (attempt ${r.run.attempts.length + 1}).`);
  const cancel = (r: ProcessingRunOut) => void onAct(labApi.cancelRun(caseId, req.request_id, r.run.run_id), `Run ${r.run.run_id} cancelled.`);

  const cols: Column<ProcessingRunOut>[] = [
    { id: "run", header: "Run", cell: (r) => <span className={g.mono}>{r.run.run_id}</span>, width: "64px" },
    { id: "status", header: "Status", cell: (r) => <RunState status={r.status} testId={`run-status-${r.run.run_id}`} />, width: "190px" },
    { id: "ok", header: "Committed", cell: (r) => r.throughput.n_committed, align: "end", width: "96px" },
    { id: "bad", header: "Failed", cell: (r) => r.throughput.n_failed, align: "end", width: "72px" },
    { id: "in", header: "Inputs", cell: (r) => r.throughput.n_inputs, align: "end", width: "72px" },
    { id: "dup", header: "Duplicate", cell: (r) => r.throughput.n_duplicate, align: "end", width: "88px" },
    { id: "att", header: "Attempts", cell: (r) => r.throughput.n_attempts, align: "end", width: "84px" },
    {
      id: "progress",
      header: "Progress",
      cell: (r) => <Progress done={r.throughput.n_committed} failed={r.throughput.n_failed} total={r.throughput.n_inputs} label={`${bytesText(r.throughput.bytes_committed)} committed`} />,
      width: "180px",
    },
    { id: "start", header: "Started", cell: (r) => <Timestamp value={r.run.created_at} zone={zone} />, width: "200px" },
    {
      id: "took",
      header: "Took",
      cell: (r) => (r.throughput.elapsed_seconds == null ? <span className={g.muted}>Running</span> : `${Math.round(r.throughput.elapsed_seconds)} s`),
      align: "end",
      width: "72px",
    },
    {
      id: "act",
      header: <span className={g.muted}>Actions</span>,
      headerText: "Actions",
      cell: (r) => {
        const closed = r.status === "cancelled" || r.status === "abandoned";
        return (
          <span style={{ display: "inline-flex", gap: 6 }} onClick={(e) => e.stopPropagation()}>
            {canRun && !closed && r.throughput.n_failed > 0 && (
              <Button small variant="primary" icon="refresh" onClick={() => retry(r)}>
                Retry failed
              </Button>
            )}
            {!closed && (
              <Button small variant="ghost" onClick={() => cancel(r)}>
                Cancel
              </Button>
            )}
          </span>
        );
      },
    },
  ];

  const icols: Column<Item>[] = [
    { id: "item", header: "Item", cell: (i) => <span className={g.mono}>{i.item_id}</span>, width: "64px" },
    {
      id: "sha",
      header: "Declared SHA-256",
      cell: (i) => {
        const d = active?.run.inputs.find((x) => x.item_id === i.item_id);
        return d ? <span className={g.mono} title={d.sha256}>{d.sha256.slice(0, 12)}</span> : "";
      },
      width: "140px",
    },
    {
      id: "state",
      header: "State",
      cell: (i) =>
        i.failure_code ? (
          <span className={g.state} data-tone="danger">
            failed: {words(i.failure_code)}
          </span>
        ) : (
          words(i.state)
        ),
      width: "200px",
    },
    { id: "ex", header: "Exhibit", cell: (i) => (i.file_id ? <ExhibitLink caseId={caseId} fileId={i.file_id} /> : <span className={g.muted}>None</span>), width: "90px" },
    { id: "hist", header: "Failure history", cell: (i) => (i.failures?.length ? i.failures.map(words).join(", then ") : <span className={g.muted}>None</span>) },
  ];

  return (
    <Panel
      title="Processing runs"
      titleId="runs-h"
      meta={out.runs.length ? `${out.runs.length}` : undefined}
      help={
        <HelpTip title="Processing runs">
          Files go through the intake queue. Each is declared with its SHA-256 before it is sent and refused if the received bytes differ. Retry reads the failed items again; the failure history keeps
          every attempt.
        </HelpTip>
      }
      actions={
        canRun ? (
          <>
            {/* The file input is hidden from layout (never an off-screen wide box): the button opens it. */}
            <input
              id="run-files"
              type="file"
              multiple
              hidden
              aria-label="Files for a processing run"
              onChange={(e) => {
                const files = Array.from(e.target.files ?? []);
                e.target.value = "";
                void start(files);
              }}
            />
            <Button small icon="intake" disabled={busy} onClick={() => document.getElementById("run-files")?.click()}>
              {busy ? "Sending…" : "New run from files"}
            </Button>
          </>
        ) : undefined
      }
      flush
    >
      {!canRun && <p className={g.panelNote} style={{ borderTop: 0 }}>Runs are started while the request is in progress.</p>}
      {out.runs.length > 0 && (
        <DataTable
          caption="Processing runs"
          hideCaption
          columns={cols}
          rows={out.runs}
          rowKey={(r) => r.run.run_id}
          rowData={(r) => ({ "data-run": r.run.run_id })}
          activeKey={active?.run.run_id ?? null}
          onActiveChange={(k) => setPicked(k)}
        />
      )}
      {active && (
        <div style={{ borderTop: "1px solid var(--line)" }}>
          <p className={g.panelNote} style={{ borderTop: 0, fontWeight: 600, color: "var(--text-2)" }}>
            Items of run {active.run.run_id}
          </p>
          <DataTable caption={`Run ${active.run.run_id} items`} hideCaption columns={icols} rows={active.items} rowKey={(i) => i.item_id} rowData={(i) => ({ "data-item": i.item_id })} />
        </div>
      )}
    </Panel>
  );
}
