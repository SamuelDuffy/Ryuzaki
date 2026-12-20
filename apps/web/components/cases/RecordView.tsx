"use client";

// A record artifact's native detail (RP03): the locator facts from the table row (native time as
// written, native id and whether it repeats, the source line, the time status), then the cells
// only after "Show record", through the audited POST /artifacts/view (recorded before they are
// sent). The cells are held by this component for this selection only.
import { useEffect, useRef, useState } from "react";
import { ApiError, errorText } from "@/lib/api/client";
import { artifactsApi, type ArtifactRecordView, type ArtifactRow } from "@/lib/api/artifacts";
import a from "./artifacts.module.css";
import e from "./evidence.module.css";
import { buttonClass } from "@/components/ui/primitives";

type Shown =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "shown"; record: ArtifactRecordView }
  | { status: "failed"; message: string };

export const RECORD_TIME: Record<string, string> = {
  native_only: "device time as written, not placed on the UTC clock",
  explicit: "offset stated: placed on the UTC clock",
  assumed: "no offset stated: read as UTC (assumed), counted only with assumed times",
  absent: "no time in the source",
  unreadable: "time unreadable",
};

function failure(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.code === "revision_incompatible") return "This exhibit changed since the list was read: the record can’t be shown.";
    if (err.code === "source_unavailable" || err.code === "source_deleted") return "This record’s exhibit can’t be read now.";
    if (err.code === "ref_not_found") return "No record has this reference.";
  }
  return errorText(err, "The record could not be shown.");
}

export function RecordView({ caseId, row, openSignal }: { caseId: string; row: ArtifactRow; openSignal: number }) {
  const [shown, setShown] = useState<Shown>({ status: "idle" });
  const live = useRef(true);
  const loc = row.ref.locator;
  const index = loc.kind === "record" ? loc.record_index : 0;

  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);

  const show = async () => {
    setShown({ status: "loading" });
    try {
      const view = await artifactsApi.view(caseId, row.ref);
      if (live.current && view.record) setShown({ status: "shown", record: view.record });
    } catch (err) {
      if (live.current) setShown({ status: "failed", message: failure(err) });
    }
  };

  // Enter on the table row asks for the view (the same audited request as the button). The
  // panel resets the signal on every new selection, so a reload or reselect never fetches.
  const handled = useRef(0);
  useEffect(() => {
    if (openSignal <= handled.current) return;
    handled.current = openSignal;
    void show();
    // `show` is recreated each render; only a new signal asks again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openSignal]);

  return (
    <>
      <dl className={e.meta}>
        <dt>Record</dt>
        <dd>
          {index}
          <span className={e.sub}>line {row.source_line ?? "–"} of the file</span>
        </dd>
        <dt>Native id</dt>
        <dd>
          {row.native_id ?? "none"}
          {row.native_id_status === "duplicate" && <span className={e.sub}>Another record of this exhibit has the same id.</span>}
        </dd>
        <dt>Native time</dt>
        <dd>
          {row.native_time ? <span className={a.mono}>{row.native_time}</span> : "–"}
          <span className={e.sub}>{RECORD_TIME[row.time_status] ?? row.time_status}</span>
        </dd>
      </dl>
      {shown.status === "shown" ? (
        <div className={e.text} data-testid="artifact-record">
          <table className={a.cells} aria-label="Record cells">
            <tbody>
              {shown.record.cells.map((c, i) => (
                <tr key={`${i}:${c.column}`}>
                  <th scope="row">{c.column}</th>
                  <td>
                    {c.value || "–"}
                    {c.truncated ? " …" : ""}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <span className={e.sub}>
            As written{shown.record.n_cells > shown.record.cells.length ? `, first ${shown.record.cells.length} cells` : ""}. Recorded in
            the case history.
          </span>
        </div>
      ) : (
        <div className={e.openRow}>
          <button type="button" className={buttonClass("primary", { small: true })} data-inspector-open="true" onClick={() => void show()} disabled={shown.status === "loading"}>
            {shown.status === "loading" ? "Opening…" : "Show record"}
          </button>
          <span className={e.sub}>Showing is recorded in the case history.</span>
        </div>
      )}
      {shown.status === "failed" && (
        <p className={e.warn} role="alert">
          {shown.message}
        </p>
      )}
    </>
  );
}
