"use client";

// "Export selected": the examiner ticks which of the visible results go into the export (the
// coverage of the current selection; the rows ticked in the table, or else the item open in the
// detail pane). Nothing is ticked by default. A choice that can't be made now is shown disabled
// with its reason. The panel opens in the page flow under its buttons and pushes the list down.
// The API writes canonical JSON without message text and records the export in the case
// history; the file is saved byte for byte as the API sent it.
import { useRef, useState, type ReactNode } from "react";
import { api, errorText, retentionWarns } from "@/lib/api/client";
import type { CaseExportRequest } from "@/lib/api/types";
import { Button, buttonClass } from "@/components/ui";
import f from "./retentionAck.module.css";
import e from "./evidence.module.css";

type ExportItemIn = CaseExportRequest["items"][number];

export type ExportChoice = {
  key: string;
  label: string;
  item: ExportItemIn | null;
  /** Why the choice can't be made now (it is shown disabled with this). */
  disabledReason?: string;
};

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

const usable = (c: ExportChoice): c is ExportChoice & { item: ExportItemIn } => !!c.item && !c.disabledReason;

export function ExportSelected({
  caseId,
  snapshotId,
  choices,
  onDone,
  children,
  open: openProp,
  onClose,
}: {
  caseId: string;
  /** The snapshot the results were computed on (omitted for hypothesis matrices: ER04). */
  snapshotId?: string;
  choices: ExportChoice[];
  onDone: (note: string) => void;
  /** RP09: other export actions beside the button ("Build exhibit"). */
  children?: ReactNode;
  /** Controlled (Evidence opens it from its bar or the selection row; no toggle button here). */
  open?: boolean;
  onClose?: () => void;
}) {
  const [openLocal, setOpenLocal] = useState(false);
  const controlled = openProp !== undefined;
  const open = controlled ? openProp : openLocal;
  const setOpen = (v: boolean) => {
    if (controlled) {
      if (!v) onClose?.();
    } else setOpenLocal(v);
  };
  const toggle = useRef<HTMLButtonElement>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [needsAck, setNeedsAck] = useState(false);
  const chosen = choices.filter(usable).filter((c) => picked.has(c.key));

  const run = async (ack = false) => {
    setBusy(true);
    setError("");
    setNeedsAck(false);
    try {
      const blob = await api.exportCase(caseId, { snapshot_id: snapshotId ?? null, items: chosen.map((c) => c.item) }, ack);
      const sha = (JSON.parse(await blob.text()) as { document_sha256: string }).document_sha256;
      save(`ryuzaki-export-${caseId.slice(0, 8)}-${sha.slice(0, 12)}.json`, blob);
      setOpen(false);
      setPicked(new Set());
      onDone(`Exported ${chosen.length} result${chosen.length === 1 ? "" : "s"} (document ${sha.slice(0, 12)}). Recorded in the case history.`);
    } catch (err) {
      setError(errorText(err, "The export could not be made."));
      setNeedsAck(retentionWarns(err));
    } finally {
      setBusy(false);
    }
  };

  const close = () => {
    setOpen(false);
    toggle.current?.focus();
  };

  return (
    <div
      className={e.exportArea}
      onKeyDown={(k) => {
        if (k.key === "Escape" && open) {
          k.stopPropagation();
          close();
        }
      }}
    >
      {!controlled && (
      <div className={e.exportRow}>
        <button ref={toggle} type="button" className={buttonClass("secondary", { small: true })} aria-expanded={open} aria-controls="ev-export" onClick={() => setOpen(!open)}>
          Export selected
        </button>
        {children}
      </div>
      )}
      {open && (
        <fieldset id="ev-export" className={e.exportBox} aria-describedby="ev-export-note">
          <legend className={e.exportLegend}>Export</legend>
          {controlled && children && <div className={e.exportRow}>{children}</div>}
          {choices.map((c, i) => (
            <div key={c.key}>
              <label className={e.exportPick}>
                <input
                  type="checkbox"
                  checked={picked.has(c.key) && usable(c)}
                  disabled={!usable(c)}
                  aria-describedby={c.disabledReason ? `ev-export-why-${i}` : undefined}
                  onChange={(x) => {
                    const next = new Set(picked);
                    if (x.target.checked) next.add(c.key);
                    else next.delete(c.key);
                    setPicked(next);
                  }}
                />
                {c.label}
              </label>
              {c.disabledReason && (
                <p id={`ev-export-why-${i}`} className={e.exportReason}>
                  {c.disabledReason}
                </p>
              )}
            </div>
          ))}
          <p id="ev-export-note" className={e.utc}>
            No message text. Recorded in the case history.
          </p>
          {error && !needsAck && (
            <p className={e.warn} role="alert">
              {error}
            </p>
          )}
          {needsAck ? (
            <div className={f.ack} role="alert">
              <p>{error}</p>
              <div className={f.actions}>
                <Button variant="primary" onClick={() => void run(true)} disabled={busy || !chosen.length}>
                  Acknowledge and download (recorded)
                </Button>
                <Button variant="ghost" onClick={close}>
                  Cancel
                </Button>
              </div>
            </div>
          ) : (
            <div className={f.actions}>
              <Button variant="primary" onClick={() => void run()} disabled={busy || !chosen.length}>
                {busy ? "Exporting…" : "Download"}
              </Button>
              <Button variant="ghost" onClick={close}>
                Cancel
              </Button>
            </div>
          )}
        </fieldset>
      )}
    </div>
  );
}
