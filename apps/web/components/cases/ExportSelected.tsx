"use client";

// "Export selected": the examiner ticks which of the visible results go into the export (the
// coverage of the current selection, the selected message's metadata). Nothing is ticked by
// default. The API writes canonical JSON without message text and records the export in the
// case history; the file is saved byte for byte as the API sent it.
import { useRef, useState, type ReactNode } from "react";
import { api, errorText } from "@/lib/api/client";
import type { CaseExportRequest } from "@/lib/api/types";
import e from "./evidence.module.css";

export type ExportChoice = { key: string; label: string; item: CaseExportRequest["items"][number] };

function save(name: string, blob: Blob) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export function ExportSelected({
  caseId,
  snapshotId,
  choices,
  onDone,
  children,
}: {
  caseId: string;
  /** The snapshot the results were computed on (omitted for hypothesis matrices: ER04). */
  snapshotId?: string;
  choices: ExportChoice[];
  onDone: (note: string) => void;
  /** RP09: other export actions beside the button ("Build exhibit"). */
  children?: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const toggle = useRef<HTMLButtonElement>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const chosen = choices.filter((c) => picked.has(c.key));

  const run = async () => {
    setBusy(true);
    setError("");
    try {
      const blob = await api.exportCase(caseId, { snapshot_id: snapshotId ?? null, items: chosen.map((c) => c.item) });
      const sha = (JSON.parse(await blob.text()) as { document_sha256: string }).document_sha256;
      save(`ryuzaki-export-${caseId.slice(0, 8)}-${sha.slice(0, 12)}.json`, blob);
      setOpen(false);
      setPicked(new Set());
      onDone(`Exported ${chosen.length} result${chosen.length === 1 ? "" : "s"} (document ${sha.slice(0, 12)}). Recorded in the case history.`);
    } catch (err) {
      setError(errorText(err, "The export could not be made."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className={e.exportRow}
      onKeyDown={(k) => {
        if (k.key === "Escape" && open) {
          k.stopPropagation();
          setOpen(false);
          toggle.current?.focus();
        }
      }}
    >
      <button
        ref={toggle}
        type="button"
        className={e.action}
        aria-expanded={open}
        aria-controls="ev-export"
        onClick={() => setOpen(!open)}
      >
        Export selected
      </button>
      {children}
      {open && (
        <fieldset id="ev-export" className={e.exportBox} aria-describedby="ev-export-note">
          <legend className={e.exportLegend}>Export</legend>
          {choices.map((c) => (
            <label key={c.key} className={e.exportPick}>
              <input
                type="checkbox"
                checked={picked.has(c.key)}
                onChange={(x) => {
                  const next = new Set(picked);
                  if (x.target.checked) next.add(c.key);
                  else next.delete(c.key);
                  setPicked(next);
                }}
              />
              {c.label}
            </label>
          ))}
          <p id="ev-export-note" className={e.utc}>
            No message text. Recorded in the case history.
          </p>
          {error && (
            <p className={e.warn} role="alert">
              {error}
            </p>
          )}
          <div className={e.exportActions}>
            <button type="button" className={e.action} onClick={() => void run()} disabled={busy || !chosen.length}>
              {busy ? "Exporting…" : "Download"}
            </button>
            <button
              type="button"
              className={e.clear}
              onClick={() => {
                setOpen(false);
                toggle.current?.focus();
              }}
            >
              Cancel
            </button>
          </div>
        </fieldset>
      )}
    </div>
  );
}
