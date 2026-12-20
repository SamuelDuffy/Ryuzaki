"use client";

// A request's processing runs: each is an RP02 intake batch whose items were declared (size and
// SHA-256) before any byte was sent. Status, counts and failure history are read from the batch;
// the run keeps its inputs and its retry attempts.
import { useRef, useState } from "react";
import Link from "next/link";
import { errorText } from "@/lib/api/client";
import { intakeApi } from "@/lib/api/intake";
import {
  RUN_LABEL,
  labApi,
  type LabRequestOut,
  type ProcessingRunOut,
} from "@/lib/api/lab";
import l from "./lab.module.css";
import { bytes, exhibitHref, time, type Act } from "./labText";

export function RunsPanel({
  caseId,
  out,
  onAct,
  onError,
  onReload,
}: {
  caseId: string;
  out: LabRequestOut;
  onAct: Act;
  onError: (m: string) => void;
  onReload: () => void;
}) {
  const req = out.request;
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const canRun = req.state === "in_progress";

  const start = async (files: File[]) => {
    if (!files.length) return;
    setBusy(true);
    try {
      // Inputs are declared (size, SHA-256) and the run registered before any byte is sent.
      const batch = await intakeApi.open(caseId, files);
      await labApi.startRun(caseId, req.request_id, batch.batch_id);
      for (const [k, f] of files.entries()) {
        const item = batch.items[k];
        if (item)
          await intakeApi.upload(caseId, batch.batch_id, item.item_id, f);
      }
    } catch (e) {
      onError(errorText(e, "The run could not be started."));
    } finally {
      setBusy(false);
      onReload();
    }
  };

  return (
    <section className={l.panel} aria-labelledby="runs-h">
      <div className={l.panelHead}>
        <h2 id="runs-h">Processing runs</h2>
        <span className={l.note}>
          Files go through the intake queue. Each is declared with its SHA-256
          before it is sent.
        </span>
        <span className={l.spacer} />
        {canRun && (
          <>
            <input
              ref={input}
              type="file"
              multiple
              className={l.hidden}
              aria-label="Files for a processing run"
              tabIndex={-1}
              onChange={(e) => {
                const files = Array.from(e.target.files ?? []);
                e.target.value = "";
                void start(files);
              }}
            />
            <button
              type="button"
              className={l.ghost}
              disabled={busy}
              onClick={() => input.current?.click()}
            >
              {busy ? "Sending…" : "New run from files"}
            </button>
          </>
        )}
      </div>
      {!canRun && (
        <p className={l.note}>
          Runs are started while the request is in progress.
        </p>
      )}
      {out.runs.length > 0 && (
        <div className={l.wrap}>
          <table className={l.table} aria-label="Processing runs">
            <thead>
              <tr>
                <th scope="col">Run</th>
                <th scope="col">Status</th>
                <th scope="col" className={l.num}>
                  Inputs
                </th>
                <th scope="col" className={l.num}>
                  Committed
                </th>
                <th scope="col" className={l.num}>
                  Failed
                </th>
                <th scope="col" className={l.num}>
                  Duplicate
                </th>
                <th scope="col" className={l.num}>
                  Bytes committed
                </th>
                <th scope="col" className={l.num}>
                  Attempts
                </th>
                <th scope="col">Started</th>
                <th scope="col" className={l.num}>
                  Took
                </th>
                <th scope="col">
                  <span className={l.sr}>Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {out.runs.map((r) => (
                <RunRow
                  key={r.run.run_id}
                  r={r}
                  canRun={canRun}
                  onRetry={() =>
                    void onAct(
                      labApi.retryRun(caseId, req.request_id, r.run.run_id),
                      `Run ${r.run.run_id}: failed items retried (attempt ${r.run.attempts.length + 1}).`,
                    )
                  }
                  onCancel={() =>
                    void onAct(
                      labApi.cancelRun(caseId, req.request_id, r.run.run_id),
                      `Run ${r.run.run_id} cancelled.`,
                    )
                  }
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
      {out.runs.map((r) => (
        <div key={r.run.run_id} className={l.wrap}>
          <table className={l.table} aria-label={`Run ${r.run.run_id} items`}>
            <thead>
              <tr>
                <th scope="col">Run {r.run.run_id} item</th>
                <th scope="col">Declared SHA-256</th>
                <th scope="col">State</th>
                <th scope="col">Exhibit</th>
                <th scope="col">Failure history</th>
              </tr>
            </thead>
            <tbody>
              {r.items.map((it) => {
                const decl = r.run.inputs.find((x) => x.item_id === it.item_id);
                return (
                  <tr key={it.item_id} data-item={it.item_id}>
                    <th scope="row">{it.item_id}</th>
                    <td className={l.mono}>
                      {decl ? decl.sha256.slice(0, 12) : ""}
                    </td>
                    <td>
                      {it.failure_code
                        ? `failed: ${it.failure_code.replaceAll("_", " ")}`
                        : it.state.replaceAll("_", " ")}
                    </td>
                    <td>
                      {it.file_id ? (
                        <Link href={exhibitHref(caseId, it.file_id)}>
                          {it.file_id}
                        </Link>
                      ) : (
                        <span className={l.muted}>None</span>
                      )}
                    </td>
                    <td>
                      {it.failures?.length ? (
                        it.failures
                          .map((c) => c.replaceAll("_", " "))
                          .join(", then ")
                      ) : (
                        <span className={l.muted}>None</span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ))}
    </section>
  );
}

function RunRow({
  r,
  canRun,
  onRetry,
  onCancel,
}: {
  r: ProcessingRunOut;
  canRun: boolean;
  onRetry: () => void;
  onCancel: () => void;
}) {
  const t = r.throughput;
  const closed = r.status === "cancelled" || r.status === "abandoned";
  return (
    <tr data-run={r.run.run_id}>
      <th scope="row">{r.run.run_id}</th>
      <td data-testid={`run-status-${r.run.run_id}`}>{RUN_LABEL[r.status]}</td>
      <td className={l.num}>{t.n_inputs}</td>
      <td className={l.num}>{t.n_committed}</td>
      <td className={l.num}>{t.n_failed}</td>
      <td className={l.num}>{t.n_duplicate}</td>
      <td className={l.num}>{bytes(t.bytes_committed)}</td>
      <td className={l.num}>{t.n_attempts}</td>
      <td>{time(r.run.created_at)}</td>
      <td className={l.num}>
        {t.elapsed_seconds === null || t.elapsed_seconds === undefined ? (
          <span className={l.muted}>Running</span>
        ) : (
          `${Math.round(t.elapsed_seconds)} s`
        )}
      </td>
      <td>
        <span className={l.actions}>
          {canRun && !closed && t.n_failed > 0 && (
            <button type="button" className={l.act} onClick={onRetry}>
              Retry failed
            </button>
          )}
          {!closed && (
            <button type="button" className={l.act} onClick={onCancel}>
              Cancel
            </button>
          )}
        </span>
      </td>
    </tr>
  );
}
